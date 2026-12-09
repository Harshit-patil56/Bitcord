"""
Entry point for running the Bitcord.
"""

import argparse
import asyncio
import logging
import math
import os
import shutil
import signal
import sys
from pathlib import Path
from typing import Optional

import discord
from bot import create_bot
from bot.ffmpeg import get_ffmpeg_executable
from bot.config import ConfigLoader, load_config, BotConfig
from bot.health import start_health_server
from bot.logging_config import setup_logging
__version__ = "1.0.0"
from bot.setup_wizard import SetupWizard

logger = logging.getLogger("music_bot.main")


def print_diagnostics(config: BotConfig, config_ok: bool) -> None:
    """Print startup diagnostics for the bot."""
    print("============================================")
    print(f"Bitcord v{__version__}")
    print("============================================")
    print(f"Configuration:  {'OK' if config_ok else 'FAILED'}")

    ffmpeg_path = get_ffmpeg_executable()
    ffmpeg_source = "system" if shutil.which("ffmpeg") else "imageio-ffmpeg"
    ffmpeg_status = f"OK ({ffmpeg_source})" if ffmpeg_path else "NOT FOUND"
    print(f"FFmpeg:         {ffmpeg_status}")

    playlists_dir = Path(config.playlists_directory)
    if playlists_dir.exists() and playlists_dir.is_dir():
        count = sum(1 for p in playlists_dir.iterdir() if p.is_dir())
        print(f"Playlists Dir:  OK ({count} playlists found in {playlists_dir})")
    else:
        print(f"Playlists Dir:  NOT FOUND (no local playlists; YouTube playback is unaffected)")

    deno_path = shutil.which('deno')
    print(f"Deno (JS Solver):{'OK' if deno_path else 'NOT FOUND (optional YouTube challenge solver)'}")

    cookie_found = False
    for cp in [Path("cookies.txt"), Path("data/cookies.txt"), Path(config.data_directory) / "cookies.txt"]:
        if cp.exists():
            cookie_found = True
            print(f"Cookies:        OK ({cp} found)")
            break
    if not cookie_found:
        print("Cookies:        NOT FOUND (optional; some YouTube requests may require cookies)")

    yt_mode = config.youtube_auth_mode
    youtube_status = f"API ({yt_mode})" if yt_mode != "disabled" else "yt-dlp stream only"
    print(f"YouTube:        {youtube_status}")
    raw_lvl = getattr(config, 'raw_log_level', config.log_level).upper()
    level_display = f"{config.log_level} ({raw_lvl})" if raw_lvl != config.log_level else config.log_level
    print(f"Log Level:      {level_display}")
    log_dest = str(config.log_file) if config.log_to_file else "Disabled"
    print(f"Log File:       {log_dest}")
    print(f"Log Console:    {'Enabled' if config.log_to_console else 'Disabled'}")
    print(f"Data Dir:       {config.data_directory}")
    print(f"Cmd Prefix:     {config.command_prefix}")
    print("============================================")


def handle_shutdown(signum, frame):
    """Handle graceful shutdown signals."""
    logger.info("Received shutdown signal. Exiting...")
    sys.exit(0)


def _retry_after_seconds(error: discord.HTTPException) -> Optional[float]:
    raw_value = error.response.headers.get("Retry-After")
    if raw_value is None:
        return None
    try:
        value = float(raw_value)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return max(value, 1.0)


async def run_bot(config: BotConfig) -> None:
    health_server = None
    raw_port = os.getenv("PORT")
    if raw_port is not None:
        try:
            port = int(raw_port)
        except ValueError as error:
            raise ValueError("PORT must be a valid TCP port") from error
        if not 1 <= port <= 65535:
            raise ValueError("PORT must be between 1 and 65535")
        health_server = await start_health_server(port)
        logger.info("Health endpoint listening on port %s", port)

    fallback_delay = 60.0
    try:
        while True:
            bot = create_bot(config)
            try:
                async with bot:
                    await bot.start(config.discord_bot_token)
                return
            except discord.HTTPException as error:
                if error.status != 429:
                    raise
                delay = _retry_after_seconds(error)
                if delay is None:
                    delay = fallback_delay
                    fallback_delay = min(fallback_delay * 2, 900.0)
                else:
                    fallback_delay = 60.0
                logger.warning(
                    "Discord returned HTTP 429 during startup; retrying in %.1f seconds.",
                    delay,
                )
                await asyncio.sleep(delay)
    finally:
        if health_server is not None:
            health_server.close()
            await health_server.wait_closed()


def resolve_config_path(config_path: Path) -> Path:
    if config_path.is_absolute() or config_path.exists():
        return config_path
    return Path(__file__).resolve().parent / config_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Bitcord")
    parser.add_argument("--setup", action="store_true", help="Run the interactive setup wizard")
    parser.add_argument("--check-config", action="store_true", help="Check configuration and print diagnostics")
    parser.add_argument("--config", type=str, default="config.txt", help="Path to configuration file")
    args = parser.parse_args()

    # Register signal handlers for clean shutdown (Windows compatible)
    try:
        signal.signal(signal.SIGINT, handle_shutdown)
        signal.signal(signal.SIGTERM, handle_shutdown)
    except Exception as e:
        logger.debug(f"Failed to setup signal handlers: {e}")

    config_path = resolve_config_path(Path(args.config))

    if args.setup:
        wizard = SetupWizard()
        wizard.run(config_path)
        sys.exit(0)

    # Initial setup logging with defaults
    setup_logging()

    if not config_path.exists() and not os.getenv('DISCORD_BOT_TOKEN'):
        print("Configuration Error: neither DISCORD_BOT_TOKEN nor config.txt is usable.")
        print(f"Checked config.txt at: {config_path}")
        print("Set the DISCORD_BOT_TOKEN environment variable, or create config.txt beside main.py.")
        print("No Discord token is included in the deployment package.")
        sys.exit(1)

    config: Optional[BotConfig] = None
    config_ok = False
    try:
        config = load_config(config_path)
        config_ok = True
    except Exception as e:
        print(f"Configuration Error: {e}")
        if "DISCORD_BOT_TOKEN" in str(e):
            print(f"Set DISCORD_BOT_TOKEN in {config_path} or in the server environment.")
        if args.check_config:
            sys.exit(1)

    if args.check_config:
        if config:
            print_diagnostics(config, config_ok)
        else:
            print("Failed to load configuration.")
        sys.exit(0 if config_ok else 1)

    if not config_ok or not config:
        print("Failed to start due to configuration errors.")
        sys.exit(1)

    # Re-initialize logging with configured options
    setup_logging(
        log_level=config.log_level,
        log_file=config.log_file,
        log_to_file=config.log_to_file,
        log_to_console=config.log_to_console,
        log_discord_internals=config.log_discord_internals,
        max_bytes=config.log_rotation_mb * 1024 * 1024,
        backup_count=config.log_backup_count,
        secrets=[config.discord_bot_token, config.youtube_client_secret]
    )

    if not shutil.which('ffmpeg'):
        print("Warning: FFmpeg was not found in PATH. Audio playback will fail if FFmpeg is not installed.")

    print_diagnostics(config, config_ok)
    logger.info("Starting Bitcord...")

    try:
        asyncio.run(run_bot(config))
    except discord.HTTPException as e:
        logger.error(
            "Discord startup failed with HTTP %s (error code %s).",
            e.status,
            e.code,
        )
        sys.exit(1)
    except Exception as e:
        logger.error("Failed to run bot: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
