"""Regression checks for buffer recovery, config overrides, and stereo Opus encoding."""
import array
import gc
import math
import os
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discord
from bot.config import load_config
from bot.ffmpeg import get_ffmpeg_executable, require_ffmpeg_executable
from bot.audio.player import (
    AudioBufferRecoveryTimeout,
    BufferedAudioSource,
    YTDLPPipeAudio,
    music_encoder_options,
)

unraisable_errors = []
previous_unraisable_hook = sys.unraisablehook
sys.unraisablehook = unraisable_errors.append
try:
    with patch('bot.audio.player.require_ffmpeg_executable', side_effect=FileNotFoundError('missing')):
        try:
            YTDLPPipeAudio('https://example.invalid/audio')
        except FileNotFoundError:
            pass
        else:
            raise AssertionError('Missing FFmpeg was not reported during source setup')
    gc.collect()
finally:
    sys.unraisablehook = previous_unraisable_hook
assert not unraisable_errors, 'Failed FFmpeg initialization raised an error during cleanup'

with patch('bot.ffmpeg.shutil.which', return_value='/usr/bin/ffmpeg'):
    assert get_ffmpeg_executable() == '/usr/bin/ffmpeg'

bundled_ffmpeg = ModuleType('imageio_ffmpeg')
bundled_ffmpeg.get_ffmpeg_exe = lambda: '/venv/ffmpeg'
with patch('bot.ffmpeg.shutil.which', return_value=None), patch.dict(
    sys.modules, {'imageio_ffmpeg': bundled_ffmpeg}
):
    assert get_ffmpeg_executable() == '/venv/ffmpeg'

with patch('bot.ffmpeg.shutil.which', return_value=None), patch.dict(
    sys.modules, {'imageio_ffmpeg': None}
):
    try:
        require_ffmpeg_executable()
    except FileNotFoundError as error:
        assert 'requirements-ffmpeg.txt' in str(error)
    else:
        raise AssertionError('Missing FFmpeg was not reported')


class RecoveringSource(discord.AudioSource):
    def __init__(self):
        self.release = threading.Event()
        self.cleaned = False
        self.read_count = 0

    def read(self):
        self.read_count += 1
        if self.read_count <= 2:
            return bytes([1]) * 3840
        if self.read_count == 3:
            self.release.wait()
            return bytes([2]) * 3840
        if self.read_count == 4:
            return bytes([2]) * 3840
        return b''

    def cleanup(self):
        self.cleaned = True
        self.release.set()


source = RecoveringSource()
buffered = BufferedAudioSource(source, prebuffer_seconds=0.04, rebuffer_timeout_seconds=1)
try:
    assert buffered.ready.wait(1), 'Initial prebuffer did not fill'
    assert [buffered.read(), buffered.read()] == [bytes([1]) * 3840] * 2
    result = []
    reader = threading.Thread(target=lambda: result.append(buffered.read()))
    reader.start()
    time.sleep(0.05)
    assert reader.is_alive(), 'Playback did not wait for the configured refill'
    source.release.set()
    reader.join(timeout=1)
    assert result == [bytes([2]) * 3840], 'Refill did not resume with source audio'
finally:
    buffered.cleanup()
    buffered.reader_thread.join(timeout=1)
assert source.cleaned and not buffered.reader_thread.is_alive() and not reader.is_alive()


class StallingSource(discord.AudioSource):
    def __init__(self):
        self.release = threading.Event()

    def read(self):
        if not hasattr(self, 'sent_first'):
            self.sent_first = True
            return bytes([1]) * 3840
        self.release.wait()
        return b''

    def cleanup(self):
        self.release.set()


stalled = StallingSource()
timed_out = BufferedAudioSource(stalled, prebuffer_seconds=0.02, rebuffer_timeout_seconds=0.05)
try:
    assert timed_out.ready.wait(1), 'Initial audio frame did not become ready'
    assert timed_out.read() == bytes([1]) * 3840
    start = time.monotonic()
    try:
        timed_out.read()
    except AudioBufferRecoveryTimeout:
        assert time.monotonic() - start >= 0.04, 'Recovery timeout fired too early'
    else:
        raise AssertionError('Stalled stream did not fail after the recovery timeout')
finally:
    timed_out.cleanup()
    timed_out.reader_thread.join(timeout=1)


class FailedSource(discord.AudioSource):
    def read(self):
        raise RuntimeError('Sign in to confirm you are not a bot')


failed = BufferedAudioSource(FailedSource())
try:
    assert failed.ready.wait(1)
    try:
        failed.read()
    except RuntimeError as error:
        assert 'not a bot' in str(error)
    else:
        raise AssertionError('Downloader failure was converted into silence')
finally:
    failed.cleanup()


class ShortSource(discord.AudioSource):
    def __init__(self):
        self.frames = iter([bytes([1]) * 3840] * 3)

    def read(self):
        return next(self.frames, b'')


short = BufferedAudioSource(ShortSource())
try:
    assert short.ready.wait(1), 'Short tracks never became ready'
    assert [short.read() for _ in range(3)] == [bytes([1]) * 3840] * 3
    assert short.read() == b'', 'Short track did not finish'
finally:
    short.cleanup()

with TemporaryDirectory() as directory:
    config_path = Path(directory) / 'config.txt'
    config_path.write_text(
        'YOUTUBE_PREBUFFER_SECONDS=4\nYOUTUBE_REBUFFER_TIMEOUT_SECONDS=20\n',
        encoding='utf-8',
    )
    with patch.dict(os.environ, {
        'DISCORD_BOT_TOKEN': 'offline-test-token',
        'YOUTUBE_PREBUFFER_SECONDS': '5',
    }, clear=True):
        config = load_config(config_path)
    assert config.youtube_prebuffer_seconds == 5
    assert config.youtube_rebuffer_timeout_seconds == 20

    with patch.dict(os.environ, {
        'DISCORD_BOT_TOKEN': 'offline-test-token',
        'YOUTUBE_PREBUFFER_SECONDS': '10.1',
    }, clear=True):
        try:
            load_config(config_path)
        except ValueError as error:
            assert 'YOUTUBE_PREBUFFER_SECONDS' in str(error)
        else:
            raise AssertionError('Out-of-range prebuffer setting was accepted')

# A real Opus round trip verifies encoder settings against the installed library.
pcm = array.array('h')
for sample in range(960):
    pcm.extend((int(12000 * math.sin(2 * math.pi * 440 * sample / 48000)),
                int(12000 * math.sin(2 * math.pi * 880 * sample / 48000))))
for bitrate in (64000, 96000, 128000, 256000, 384000):
    options = music_encoder_options(SimpleNamespace(bitrate=bitrate))
    assert options['bitrate'] == bitrate // 1000
    encoder = discord.opus.Encoder(**options)
    decoder = discord.opus.Decoder()
    for _ in range(4):
        decoded = decoder.decode(encoder.encode(pcm.tobytes(), 960))
    assert len(decoded) == 3840
    samples = array.array('h', decoded)
    assert samples[0::2] != samples[1::2], 'Stereo channels were lost'
print('PASS: refill blocking and timeout, config validation/overrides, short-track startup, cleanup, stereo Opus encoding')
