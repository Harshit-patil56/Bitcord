"""Offline checks for the Render health endpoint."""

import asyncio
import contextlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discord
import main
from bot.health import start_health_server
from bot.config import BotConfig


async def request(port: int, method: str, path: str) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode("ascii")
    )
    await writer.drain()
    response = await reader.read()
    writer.close()
    await writer.wait_closed()
    return response


async def verify() -> None:
    server = await start_health_server(0)
    port = server.sockets[0].getsockname()[1]
    try:
        get_response = await request(port, "GET", "/head")
        assert get_response.startswith(b"HTTP/1.1 200 OK\r\n")
        assert get_response.endswith(b"\r\n\r\nok\n")

        head_response = await request(port, "HEAD", "/head")
        assert head_response.startswith(b"HTTP/1.1 200 OK\r\n")
        assert head_response.endswith(b"\r\n\r\n")

        missing_response = await request(port, "GET", "/missing")
        assert missing_response.startswith(b"HTTP/1.1 404 Not Found\r\n")
    finally:
        server.close()
        await server.wait_closed()

    response = SimpleNamespace(
        status=429,
        reason="Too Many Requests",
        headers={"Retry-After": "2.5"},
    )
    error = discord.HTTPException(response, "rate limited")
    assert main._retry_after_seconds(error) == 2.5

    calls = []
    delays = []
    events = []

    class RetryBot:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def start(self, token):
            calls.append(token)
            events.append("bot-start")
            if len(calls) == 1:
                raise error

    class HealthServer:
        def close(self):
            events.append("health-close")

        async def wait_closed(self):
            events.append("health-closed")

    def create_bot(_):
        events.append("bot-create")
        return RetryBot()

    async def fake_start_health_server(port):
        events.append(("health-start", port))
        return HealthServer()

    async def no_wait(delay):
        delays.append(delay)

    original_getenv = os.getenv
    with patch("main.create_bot", side_effect=create_bot), \
            patch("main.start_health_server", new=fake_start_health_server), \
            patch("main.asyncio.sleep", new=no_wait), \
            patch("main.os.getenv", side_effect=lambda key: "12345" if key == "PORT" else original_getenv(key)):
        await main.run_bot(BotConfig(discord_bot_token="offline-check"))
    assert calls == ["offline-check", "offline-check"]
    assert delays == [2.5]
    assert events[0] == ("health-start", 12345)
    assert events[1:3] == ["bot-create", "bot-start"]
    assert events[-2:] == ["health-close", "health-closed"]


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(verify())
    print("Render health endpoint checks passed.")
