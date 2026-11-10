"""Verify authenticated extraction and audio decoding without joining Discord."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.audio.player import GuildPlayer, YTDLPPipeAudio, BufferedAudioSource
from bot.audio.diagnostics import MeteredVolumeTransformer
from bot.utils.playback_errors import playback_error_message


async def verify():
    url = sys.argv[1]
    bot = SimpleNamespace(get_guild=lambda _: None, youtube_service=None,
                          config=SimpleNamespace(log_ytdlp_verbose=False))
    player = GuildPlayer(bot, 0)
    info = await asyncio.wait_for(player._extract_youtube_url(url), 40)
    if not info:
        raise RuntimeError('No video metadata returned')
    raw = YTDLPPipeAudio(url, before_options='-probesize 32k -analyzeduration 0', options='-vn -loglevel error')
    buffered = BufferedAudioSource(raw)
    source = MeteredVolumeTransformer(buffered, volume=0.75)
    try:
        if not await asyncio.to_thread(buffered.ready.wait, 40):
            raise RuntimeError('Audio prebuffer did not become ready')
        frames = await asyncio.wait_for(
            asyncio.to_thread(lambda: [source.read() for _ in range(50)]), 40)
        if any(len(frame) != 3840 for frame in frames):
            raise RuntimeError('Audio source ended before one second could be decoded')
        if not source.non_silent_frames or not source.peak:
            raise RuntimeError('Decoded PCM contains only silence')
        print(f'PASS: full playback pipeline decoded non-silent PCM; frames={source.frames_read}, non_silent={source.non_silent_frames}, rms={source.rms}, peak={source.peak}')
    finally:
        source.cleanup()


try:
    asyncio.run(verify())
except Exception as error:
    print('FAIL: ' + playback_error_message(error))
    raise SystemExit(1)
