"""Check authenticated extraction never silently falls back to anonymous access."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.audio.player import GuildPlayer
from bot.utils.playback_errors import playback_error_message


async def verify():
    bot = SimpleNamespace(get_guild=lambda _: None, youtube_service=None,
                          config=SimpleNamespace(log_ytdlp_verbose=False))
    player = GuildPlayer(bot, 1)
    for cookie in (None, Path('/private/test-cookies.txt')):
        for playlist in (False, True):
            with patch('bot.audio.player.find_cookie_file', return_value=cookie), \
                 patch('bot.audio.player.yt_dlp.YoutubeDL') as factory:
                factory.return_value.__enter__.return_value.extract_info.side_effect = RuntimeError(
                    'Sign in to confirm your age')
                try:
                    if playlist:
                        await player.play_youtube_playlist('https://www.youtube.com/playlist?list=test', 1, 'test')
                    else:
                        await player._extract_youtube_url('https://www.youtube.com/watch?v=1e9OahQtawM')
                except RuntimeError as error:
                    assert 'eligible signed-in account' in playback_error_message(error)
                else:
                    raise AssertionError('Authentication error was swallowed')
                assert factory.call_count == 1, 'Extraction retried without authentication'
                options = factory.call_args.args[0]
                assert options.get('cookiefile') == (str(cookie) if cookie else None)
                assert 'extractor_args' not in options, 'Obsolete clients still forced'
    message = playback_error_message(RuntimeError('Sign in to confirm your age. https://example.com/long-help'))
    assert 'https://' not in message
    assert len(playback_error_message(RuntimeError('a' * 3000))) < 1500
    print('PASS: authenticated/anonymous track and playlist failures, cookie preservation, concise Discord errors')


asyncio.run(verify())
