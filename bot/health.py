"""Minimal HTTP health endpoint for hosting platforms."""

import asyncio


async def _handle_request(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    status = "200 OK"
    body = b"ok\n"
    include_body = True

    try:
        request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
        request_line = request.split(b"\r\n", 1)[0].decode("ascii").split()
        if len(request_line) != 3:
            status = "400 Bad Request"
        else:
            method, path, _ = request_line
            include_body = method != "HEAD"
            if path != "/head":
                status = "404 Not Found"
            elif method not in ("GET", "HEAD"):
                status = "405 Method Not Allowed"
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, UnicodeDecodeError):
        status = "400 Bad Request"

    if status != "200 OK":
        body = b"error\n"
    allow_header = "Allow: GET, HEAD\r\n" if status == "405 Method Not Allowed" else ""
    headers = (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: text/plain\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"{allow_header}"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(headers)
    if include_body:
        writer.write(body)
    try:
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


async def start_health_server(port: int) -> asyncio.AbstractServer:
    """Bind the hosting health endpoint on all network interfaces."""
    if not 0 <= port <= 65535:
        raise ValueError("Health server port must be between 0 and 65535")
    return await asyncio.start_server(_handle_request, host="0.0.0.0", port=port)
