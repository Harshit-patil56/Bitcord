"""Apply Bitcord's profile once per branding revision."""
import hashlib
import logging
from pathlib import Path

import discord

logger = logging.getLogger(__name__)


async def apply_branding(bot):
    avatar = Path("assets/bitcord-logo.png")
    if not bot.user or not avatar.exists():
        return
    image = avatar.read_bytes()
    revision = hashlib.sha256(b"Bitcord-v2-pink" + image).hexdigest()
    marker = bot.config.data_directory / "branding.sha256"
    if marker.exists() and marker.read_text().strip() == revision and bot.user.name == "Bitcord":
        return
    try:
        await bot.user.edit(username="Bitcord", avatar=image)
    except discord.HTTPException:
        logger.warning("Bitcord profile could not be updated; check bot profile permissions or rate limits.")
        return
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(revision)
    logger.info("Bitcord name and avatar applied.")
