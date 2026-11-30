"""Verify YouTube API packages are unnecessary when API auth is disabled."""

import asyncio
import builtins
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

original_import = builtins.__import__


def block_google_imports(name, *args, **kwargs):
    if name == "google" or name.startswith(("google.", "googleapiclient", "google_auth_oauthlib")):
        raise AssertionError(f"Unexpected optional Google import during startup: {name}")
    return original_import(name, *args, **kwargs)


builtins.__import__ = block_google_imports
try:
    importlib.import_module("main")
    from bot.youtube.service import YouTubeService

    asyncio.run(YouTubeService({"auth_mode": "disabled"}).initialize())
finally:
    builtins.__import__ = original_import

print("PASS: bot startup and disabled YouTube API auth require no Google packages")
