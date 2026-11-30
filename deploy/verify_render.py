"""Offline checks for the Render health endpoint."""

import asyncio
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.health import start_health_server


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


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(verify())
    print("Render health endpoint checks passed.")
