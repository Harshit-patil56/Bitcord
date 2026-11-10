"""Offline deployment smoke check: load every command without Discord login."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import discord
import davey
import nacl
from bot import create_bot
from bot.config import BotConfig


async def verify():
    bot = create_bot(BotConfig(discord_bot_token="offline-smoke-check"))
    bot.tree.sync = AsyncMock(return_value=[])
    try:
        await bot.setup_hook()
        expected = {
            "bot.commands.playback", "bot.commands.queue", "bot.commands.playlist",
            "bot.commands.youtube", "bot.commands.general", "bot.discord.events",
        }
        missing = expected - set(bot.extensions)
        if missing:
            raise RuntimeError(f"Extensions failed to load: {sorted(missing)}")
        if not bot.tree.get_commands():
            raise RuntimeError("No slash commands registered")
        print(f"PASS: discord.py {discord.__version__}, DAVE/NaCl imports, all six extensions and {len(bot.tree.get_commands())} top-level commands")
    finally:
        await bot.close()


asyncio.run(verify())
