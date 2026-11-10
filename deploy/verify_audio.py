"""Regression checks for underruns, prebuffering, and real stereo Opus encoding."""
import array
import math
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discord
from bot.audio.player import BufferedAudioSource, music_encoder_options


class ControlledSource(discord.AudioSource):
    def __init__(self):
        self.release = threading.Event()
        self.cleaned = False

    def read(self):
        self.release.wait()
        return b''

    def cleanup(self):
        self.cleaned = True
        self.release.set()


source = ControlledSource()
buffered = BufferedAudioSource(source)
try:
    assert not buffered.ready.is_set(), 'Prebuffer was marked ready without data'
    start = time.monotonic()
    assert buffered.read() == bytes(3840)
    assert time.monotonic() - start < 0.02, 'Underrun blocked the 20 ms audio clock'
finally:
    buffered.cleanup()
    buffered.reader_thread.join(timeout=1)
assert source.cleaned and not buffered.reader_thread.is_alive()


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
print('PASS: nonblocking underruns, short-track startup, cleanup, real stereo Opus at 64/96/128/256/384 kbps')
