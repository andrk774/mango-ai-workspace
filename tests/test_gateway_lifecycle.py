import asyncio
import socket
import unittest
from unittest.mock import AsyncMock, patch
import gateway as g


def reader(data=b""):
    r=asyncio.StreamReader()
    if data:
        r.feed_data(data)
        r.feed_eof()
    return r


class Sink:
    def __init__(self): self.data=bytearray()
    def write(self, chunk): self.data.extend(chunk)
    async def drain(self): await asyncio.sleep(0)
    def write_eof(self): pass
    def close(self): self.closed=True


class Gateway(unittest.IsolatedAsyncioTestCase):
    head=b"CONNECT api.openai.com:443 HTTP/1.1\r\n\r\n"

    async def test_relay(self):
        pool=g.Pool("codex",1)
        addresses=[(None,None,None,None,(addr,443)) for addr in ("127.0.0.1","1.1.1.1","8.8.8.8")]
        loop=asyncio.get_running_loop()
        with patch.object(loop,"getaddrinfo",AsyncMock(return_value=addresses)),patch.object(
                asyncio,"open_connection",AsyncMock(side_effect=[OSError(),(reader(b"x"*512),Sink())])) as connect:
            w=Sink()
            await pool.tunnel(reader(self.head+b"s"*512),w)
            self.assertEqual(connect.await_count,2)
            self.assertIn(b"200",w.data)
            self.assertEqual(pool.stats["out"]+pool.stats["in"],1024)
            self.assertEqual(pool.stats["active"],0)
            self.assertEqual(pool.stats["completed"],1)
        with patch.object(loop,"getaddrinfo",AsyncMock(side_effect=socket.gaierror())):
            await pool.tunnel(reader(self.head),Sink())
            self.assertEqual(pool.stats["lookup"],1)

    async def test_sibling_cancelled(self):
        pool=g.Pool("codex",1)
        w=Sink()
        w.drain=AsyncMock(side_effect=ConnectionResetError())
        before=asyncio.all_tasks()
        with self.assertRaises(ExceptionGroup):
            await pool.exchange(reader(b"data"),w,reader(),Sink())
        self.assertEqual(asyncio.all_tasks(),before)
        silent=asyncio.create_task(pool.tunnel(reader(),Sink()))
        await asyncio.sleep(0)
        rejected=Sink()
        await pool.tunnel(reader(),rejected)
        self.assertIn(b"503",rejected.data)
        silent.cancel()
        with self.assertRaises(asyncio.CancelledError): await silent
        self.assertEqual(pool.stats["active"],0)
        self.assertTrue(pool.empty.is_set())
        self.assertRaises(ValueError,g.network_plan,{"codex":"one","claude":"one"})

    async def test_backpressure(self):
        pool=g.Pool("codex",4)
        sent=asyncio.Event()
        w=Sink()
        w.drain=sent.wait
        task=asyncio.create_task(pool.relay(reader(b"x"*262144),w,"in"))
        for _ in range(5): await asyncio.sleep(0)
        self.assertLessEqual(len(w.data),32768)
        sent.set()
        await task
        self.assertEqual(len(w.data),262144)

    async def test_long_stream_memory(self):
        import tracemalloc
        class Source:
            remaining=16*1024**2
            async def read(self,size):
                n=min(self.remaining,size)
                self.remaining-=n
                return b"x"*n
        class SlowClient:
            pending=None
            def write(self,data):
                if self.pending is not None:
                    raise AssertionError("Unexpected second buffered block")
                self.pending=data
            async def drain(self):
                await asyncio.sleep(.001)
                self.pending=None
            def write_eof(self):
                pass
        pool=g.Pool("codex",1)
        tracemalloc.start()
        try:
            await pool.relay(Source(),SlowClient(),"in")
            _,peak=tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(pool.stats["in"],16*1024**2)
        self.assertLess(peak,2*1024**2)
