"""Offline checks for recommendation filtering, priority and cancellation races."""
import asyncio
import queue as thread_queue
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.audio.player import GuildPlayer, PlayerState
from bot.audio.queue import PlaybackQueue, LoopMode
from bot.audio.recommendations import MusicRecommendations
from bot.audio.source import AudioTrack, SourceType
import discord


def track(title, identity, recommended=False, artist='Example Artist'):
    return AudioTrack(title=title, artist=artist, duration=180,
        source_type=SourceType.YOUTUBE, source_uri='https://www.youtube.com/watch?v=' + identity,
        metadata={'recommended': recommended})


async def verify():
    seed = track('Seed Song', 'aaaaaaaaaaa')
    related = track('Related Song', 'bbbbbbbbbbb', True)
    manual = track('My Request', 'ccccccccccc')
    queue = PlaybackQueue(max_size=3)
    await queue.add(seed)
    await queue.add_recommendations([related, related, track('Other Song', 'ddddddddddd', True)])
    assert len(await queue.upcoming()) == 2, 'Duplicate recommendation was added'
    assert await queue.add(manual), 'Autoplay blocked a real request when the queue was full'
    assert (await queue.upcoming())[0] is manual, 'Manual music did not take priority'
    await queue.clear_upcoming()
    assert await queue.current() is seed and not await queue.upcoming(), 'Clear removed the playing song'
    await queue.add_many([manual, related])
    await queue.remove_recommendations()
    assert await queue.upcoming() == [manual], 'Turning autoplay off removed a user request'
    await queue.add(related)
    await queue.shuffle()
    assert (await queue.upcoming())[0] is manual, 'Shuffle moved recommendations ahead of user requests'
    queue.loop_mode = LoopMode.TRACK
    assert await queue.advance() is seed
    assert await queue.advance(force_next=True) is manual, 'Next repeated the same track when single-track repeat was on'

    entries = [
        {'id': 'aaaaaaaaaaa', 'title': 'Seed Song'},
        {'id': 'eeeeeeeeeee', 'title': 'Seed Song (Official Audio)'},
        {'id': 'ffffffffff0', 'title': 'Live Stream', 'is_live': True},
        {'id': 'ffffffffff1', 'title': 'A Short', 'duration': 15},
        {'id': 'bbbbbbbbbbb', 'title': 'Related Song', 'duration': 180},
        {'url': 'https://youtu.be/bbbbbbbbbbb', 'title': 'Related Song again'},
        {'id': 'ddddddddddd', 'title': 'Other Song', 'duration': 210},
    ]
    with patch('bot.audio.recommendations.yt_dlp.YoutubeDL') as factory:
        factory.return_value.__enter__.return_value.extract_info.return_value = {'entries': entries}
        result = await MusicRecommendations(Path('/private/test-cookies.txt')).find(seed, [manual])
        assert [t.title for t in result] == ['Related Song', 'Other Song']
        assert all(t.metadata['recommended'] for t in result)
        assert factory.call_args.args[0]['cookiefile'] == str(Path('/private/test-cookies.txt'))
        assert factory.return_value.__enter__.return_value.extract_info.call_count == 2

    diversified_entries = [
        {'id': '11111111111', 'title': 'Seed Artist - First Related', 'artist': 'Seed Artist', 'duration': 180},
        {'id': '22222222222', 'title': 'Seed Artist - Second Related', 'artist': 'Seed Artist', 'duration': 180},
        {'id': '33333333333', 'title': 'Different Artist - Third Related', 'artist': 'Different Artist', 'duration': 180},
    ]
    with patch('bot.audio.recommendations.yt_dlp.YoutubeDL') as factory:
        factory.return_value.__enter__.return_value.extract_info.return_value = {'entries': diversified_entries}
        diversity_seed = track('Seed Song', 'aaaaaaaaaaa', artist='Seed Artist')
        result = MusicRecommendations()._find(diversity_seed, [], limit=3)
    assert [t.artist for t in result] == ['Different Artist', 'Seed Artist', 'Seed Artist'], (
        'Recommendations did not prioritize a less-repeated artist while retaining fallback candidates'
    )

    bot = SimpleNamespace(config=SimpleNamespace(max_queue_size=10, autoplay=True),
                          get_guild=lambda _: None, presence_manager=None)
    player = GuildPlayer(bot, 1)
    await player.queue.add(seed)
    player.state = PlayerState.PLAYING
    player.recommendations.find = AsyncMock(return_value=[related])
    player.schedule_recommendations(seed)
    await player._recommendation_task
    assert await player.queue.upcoming() == [related]
    await player.queue.add(manual)
    await player.set_autoplay(False)
    assert await player.queue.upcoming() == [manual]
    assert not player.autoplay_enabled

    async def stubborn_search(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            return [related]  # Simulate a thread-backed result arriving after Stop.
    player.autoplay_enabled = True
    player.recommendations.find = stubborn_search
    player.schedule_recommendations(seed)
    pending = player._recommendation_task
    await asyncio.sleep(0)
    await player.stop()
    await pending
    assert player.queue.is_empty, 'A late recommendation restarted a stopped queue'
    assert player.state == PlayerState.STOPPED

    player = GuildPlayer(bot, 2)
    await player.queue.add(seed)
    player.state = PlayerState.PLAYING
    player.recommendations.find = AsyncMock(side_effect=TimeoutError('provider unavailable'))
    player.schedule_recommendations(seed)
    await player._recommendation_task
    assert player.state == PlayerState.PLAYING and await player.queue.current() is seed
    assert 'temporarily unavailable' in player.recommendation_status
    await player.stop()

    class WaitingSource(discord.AudioSource):
        def __init__(self):
            self.ready = threading.Event()
            self.buffer = thread_queue.Queue()
            self.buffer.put(bytes(3840))
            self.reader_error = None
            self.cleaned = False
        def read(self):
            return bytes(3840)
        def cleanup(self):
            self.cleaned = True
    source = WaitingSource()
    voice = SimpleNamespace(is_connected=lambda: True, is_playing=lambda: False,
        is_paused=lambda: False, stop=Mock(), play=Mock(), channel=SimpleNamespace(bitrate=128000))
    guild = SimpleNamespace(voice_client=voice, name='test', id=3)
    player = GuildPlayer(SimpleNamespace(config=SimpleNamespace(max_queue_size=10, autoplay=True),
        get_guild=lambda _: guild, presence_manager=None), 3)
    await player.queue.add(seed)
    with patch('bot.audio.player.YTDLPPipeAudio'), patch('bot.audio.player.BufferedAudioSource', return_value=source):
        loading = asyncio.create_task(player.play_track(seed))
        await asyncio.sleep(0.01)
        await player.stop()
        source.ready.set()
        try:
            await loading
        except RuntimeError as error:
            assert 'interrupted' in str(error)
        else:
            raise AssertionError('Stopped startup was reported as successful playback')
    voice.play.assert_not_called()
    assert source.cleaned and player.state == PlayerState.STOPPED
    print('PASS: related-track filtering, deduplication, request priority, capacity, cancellation and provider failures')


asyncio.run(verify())
