"""Check that playback buttons cannot bypass DJ and voice-channel permissions."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discord
from bot.commands.playback import NowPlayingView


async def verify():
    member = Mock(spec=discord.Member)
    member.guild_permissions = SimpleNamespace(administrator=False)
    member.roles = []
    member.voice = SimpleNamespace(channel=SimpleNamespace(id=123))
    interaction = SimpleNamespace(
        user=member,
        client=SimpleNamespace(config=SimpleNamespace(dj_role_name='DJ')),
        guild=SimpleNamespace(voice_client=SimpleNamespace(channel=SimpleNamespace(id=123))),
        response=SimpleNamespace(send_message=AsyncMock()),
    )
    view = NowPlayingView(None, interaction)
    try:
        assert not await view.interaction_check(interaction), 'A regular member bypassed DJ permissions'
        member.roles = [SimpleNamespace(name='dj')]
        assert await view.interaction_check(interaction), 'The configured DJ role was rejected'
        member.voice = SimpleNamespace(channel=SimpleNamespace(id=456))
        assert not await view.interaction_check(interaction), 'A DJ controlled another voice channel'
        member.guild_permissions.administrator = True
        assert not await view.interaction_check(interaction), 'An admin controlled another voice channel'
        member.voice.channel.id = 123
        member.roles = []
        assert await view.interaction_check(interaction), 'An administrator in voice was rejected'
        interaction.guild = None
        assert not await view.interaction_check(interaction), 'Controls accepted a direct message'
    finally:
        view.stop()
    print('PASS: DJ/admin playback controls, voice membership and direct-message rejection')


asyncio.run(verify())
