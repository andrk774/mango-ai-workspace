"""One fixed TLS CONNECT destination per isolated worker network. No secrets or logs."""
import asyncio
import ipaddress
import socket
import sys

HOSTS = {
    "codex": "api.openai.com",
    "claude": "api.anthropic.com",
    "gemini": "generativelanguage.googleapis.com",
}


def allowed(profile, line):
    return line in {
        f"CONNECT {HOSTS[profile]}:443 HTTP/1.0",
        f"CONNECT {HOSTS[profile]}:443 HTTP/1.1",
    }


async def relay(reader, writer):
    while chunk := await reader.read(32768):
        writer.write(chunk)
        await writer.drain()
    writer.write_eof()


async def tunnel(reader, writer, profile):
    upstream = None
    try:
        async with asyncio.timeout(5):
            head = await reader.readuntil(b"\r\n\r\n")
            if not allowed(profile, head.split(b"\r\n", 1)[0].decode("ascii")):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                await writer.drain()
                return
            # Resolve only the compiled-in hostname. Pin a public address for this connection.
            addresses = await asyncio.get_running_loop().getaddrinfo(
                HOSTS[profile], 443, family=socket.AF_INET, type=socket.SOCK_STREAM
            )
            address = addresses[0][4][0]
            if not ipaddress.ip_address(address).is_global:
                return
            source, upstream = await asyncio.open_connection(address, 443)
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        async with asyncio.timeout(125):
            await asyncio.gather(relay(reader, upstream), relay(source, writer))
    except (OSError, ValueError, IndexError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def serve(profile, bind):
    if profile not in HOSTS or not ipaddress.ip_address(bind).is_private:
        raise ValueError("Проверьте профиль и внутренний адрес шлюза")
    server = await asyncio.start_server(
        lambda r, w: tunnel(r, w, profile), bind, 8080, limit=8192
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve(*sys.argv[1:]))
