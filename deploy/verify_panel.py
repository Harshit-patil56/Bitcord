"""Offline checks for the live panel, read permissions and reuse of a single message."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discord
from bot.audio.player import GuildPlayer, PlayerState
from bot.audio.source import AudioTrack
from bot.ui.player_panel import NowPlayingView, show_player_panel


async def verify():
    player = GuildPlayer(SimpleNamespace(config=SimpleNamespace(max_queue_size=20, autoplay=True),
        get_guild=lambda _: None), 1)
    seed = AudioTrack(title='A' * 500, artist='Artist', duration=200)
    await player.queue.add(seed)
    player.state = PlayerState.PAUSED
    player._current_track = seed
    player._position_base = 65
    view = NowPlayingView(player)
    player.panel = view
    embed = await view.build_embed()
    assert '1:05' in embed.description and view.toggle_playback.label == 'Resume'
    assert len(embed) < 6000 and len(view.children) == 12
    assert len({item.custom_id for item in view.children}) == 12
    assert all(sum(item.row == row for item in view.children) <= 5 for row in range(5))
    member = Mock(spec=discord.Member)
    member.guild_permissions = SimpleNamespace(administrator=False)
    member.roles = []
    member.voice = SimpleNamespace(channel=SimpleNamespace(id=10))
    interaction = SimpleNamespace(user=member, guild=SimpleNamespace(voice_client=SimpleNamespace(channel=SimpleNamespace(id=10))),
        client=SimpleNamespace(config=SimpleNamespace(dj_role_name='DJ')),
        data={'custom_id': 'bitcord:queue'}, response=SimpleNamespace(send_message=AsyncMock()))
    assert await view.interaction_check(interaction), 'Listeners could not browse the queue'
    interaction.data['custom_id'] = 'bitcord:autoplay'
    assert not await view.interaction_check(interaction), 'A listener changed autoplay without DJ permission'
    member.voice.channel.id = 11
    interaction.data['custom_id'] = 'bitcord:suggestions'
    assert not await view.interaction_check(interaction), 'An absent listener accessed voice controls'
    view.stop()

    player.panel = None
    channel = SimpleNamespace(id=42, send=AsyncMock())
    message = SimpleNamespace(channel=channel, edit=AsyncMock())
    channel.send.return_value = message
    first = await show_player_panel(player, channel)
    second = await show_player_panel(player, channel)
    assert first is second and channel.send.await_count == 1, 'Playing another song created duplicate panels'
    await player.panel.close()
    assert player.panel.is_finished() and all(item.disabled for item in player.panel.children)
    print('PASS: panel layout, progress, permissions, single-message reuse and task cleanup')


asyncio.run(verify())
