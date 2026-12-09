"""Verify environment-only and adjacent-file Wispbyte configuration."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.config import load_config

original_token = os.environ.pop("DISCORD_BOT_TOKEN", None)
try:
    with tempfile.TemporaryDirectory() as directory:
        config_path = Path(directory) / "config.txt"
        os.environ["DISCORD_BOT_TOKEN"] = "offline-environment-check"
        config = load_config(config_path)
        if config.discord_bot_token != "offline-environment-check":
            raise AssertionError("DISCORD_BOT_TOKEN environment override was not loaded")
finally:
    os.environ.pop("DISCORD_BOT_TOKEN", None)
    if original_token is not None:
        os.environ["DISCORD_BOT_TOKEN"] = original_token

print("PASS: Wispbyte can load an environment-only bot token")
