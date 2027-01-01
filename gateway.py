"""One fixed TLS CONNECT destination per isolated worker network. No secrets or logs."""
import asyncio
import ipaddress
import socket
import sys
import signal
import os
import json
from collections import Counter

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


def network_plan(profiles):
    if not profiles or any(key not in HOSTS or not name for key,name in profiles.items()):
        raise ValueError("Неизвестный профиль или пустая сеть")
    if len(set(profiles.values())) != len(profiles):
        raise ValueError("У профилей совпадают внутренние сети")
    return profiles


class Pool:
    def __init__(self, profile, limit, first=30, idle=45):
        if profile not in HOSTS or not 1<=limit<=256:
            raise ValueError("Проверьте профиль и допустимое число соединений")
        self.profile, self.limit = profile, limit
        self.first, self.idle = first, idle
        self.empty=asyncio.Event()
        self.empty.set()
        self.draining=False
        self.stats=Counter()

    async def relay(self, reader, writer, direction):
        while chunk := await reader.read(32768):
            writer.write(chunk)
            await writer.drain()
            self.stats[direction]+=len(chunk)
        if getattr(writer,"can_write_eof",lambda:True)():
            writer.write_eof()

    async def exchange(self, client, upstream, source, target):
        async with asyncio.TaskGroup() as group:
            group.create_task(self.relay(client,upstream,"out"))
            group.create_task(self.relay(source,target,"in"))

    async def tunnel(self, reader, writer):
        if self.stats["active"]>=self.limit or self.draining:
            self.stats["refused"]+=1
            writer.write(b"HTTP/1.1 503 Busy\r\nRetry-After: 5\r\n\r\n")
            writer.close()
            return
        self.stats["active"]+=1
        self.empty.clear()
        upstream=None
        phase="header"
        try:
            async with asyncio.timeout(5):
                head=await reader.readuntil(b"\r\n\r\n")
                if not allowed(self.profile,head.split(b"\r\n",1)[0].decode("ascii")):
                    writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                    await writer.drain()
                    return
                phase="lookup"
                addresses=await asyncio.get_running_loop().getaddrinfo(
                    HOSTS[self.profile],443,family=socket.AF_INET,type=socket.SOCK_STREAM)
                if not addresses:
                    raise socket.gaierror()
            phase="connect"
            async with asyncio.timeout(8):
                for address in dict.fromkeys(a[4][0] for a in addresses):
                    ip=ipaddress.IPv4Address(address)
                    if not ip.is_global or ip.is_multicast:
                        continue
                    try:
                        async with asyncio.timeout(2):
                            source,upstream=await asyncio.open_connection(address,443,limit=32768)
                        break
                    except OSError:
                        continue
                else:
                    raise ConnectionError()
            # No new connection may be attempted after acknowledging CONNECT.
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            phase="first"
            async with asyncio.timeout(self.first) as timer:
                class Reader:
                    def __init__(self,stream):self.stream=stream
                    async def read(inner,n):
                        nonlocal phase
                        chunk=await inner.stream.read(n)
                        if chunk and not timer.expired():
                            phase="idle"
                            timer.reschedule(asyncio.get_running_loop().time()+self.idle)
                        return chunk
                await self.exchange(Reader(reader),upstream,Reader(source),writer)
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ExceptionGroup) as exc:
            self.stats[phase if not isinstance(exc, ExceptionGroup) else "transfer"]+=1
            if not upstream and phase in ("lookup","connect"):
                writer.write(b"HTTP/1.1 502 Unavailable\r\n\r\n")
        finally:
            writer.close()
            if upstream:
                upstream.close()
            self.stats["active"]-=1
            self.stats["completed"]+=1
            if not self.stats["active"]:
                self.empty.set()


async def serve(profile, bind):
    if profile not in HOSTS or not ipaddress.ip_address(bind).is_private:
        raise ValueError("Проверьте профиль и внутренний адрес шлюза")
    pool=Pool(profile,int(os.getenv("GATEWAY_LIMIT","16")))
    stopping=asyncio.Event()
    loop=asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig,stopping.set)
    server=await asyncio.start_server(pool.tunnel,bind,8080,limit=8192)
    async with server:
        while not stopping.is_set():
            try:
                await asyncio.wait_for(stopping.wait(),30)
            except TimeoutError:
                print(json.dumps({"profile":profile,**pool.stats}),flush=True)
        pool.draining=True
        await asyncio.wait_for(pool.empty.wait(),125)
    print(json.dumps({"profile":profile,**pool.stats}),flush=True)


if __name__=="__main__":
    if sys.argv[1:2]==["plan"]:
        print(json.dumps(network_plan(json.load(sys.stdin))))
    else:
        asyncio.run(serve(*sys.argv[1:]))
