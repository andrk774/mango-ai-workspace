"""Isolated HTTPS fixture. Requires a local Caddy binary. No external destinations."""
import contextlib
import http.client
import os
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import gzip
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import store as s

DATA=(ROOT/"public"/"style.css").read_bytes()
started=threading.Event()
resume=threading.Event()


class TemporaryService(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        with s.db(True) as c:
            s.create(c,"tester","synthetic",{"a.txt":"test"},"test")
        # Simulate loss after commit, before returning the status line.
        self.connection.shutdown(socket.SHUT_RDWR)
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length",str(len(DATA)))
        self.send_header("Content-Type","text/css")
        self.end_headers()
        self.wfile.write(DATA[:100])
        if self.path.startswith("/long"):
            started.set()
            resume.wait(timeout=15)
        self.wfile.write(DATA[100:])


def run(binary):
    with tempfile.TemporaryDirectory() as d,contextlib.ExitStack() as stack:
        root=Path(d)
        s.HOME=root/"data"
        s.setup()
        s.account("tester","not-a-real-password")
        for n in (1,2):
            subprocess.run(["openssl","req","-new","-newkey","rsa:2048","-nodes","-x509","-days","1",
                            "-subj",f"/CN=fixture{n}","-addext","subjectAltName=IP:127.0.0.1",
                            "-keyout",root/f"key{n}","-out",root/f"cert{n}"],stderr=subprocess.PIPE,check=True)
        trust=ssl.create_default_context(cafile=str(root/"cert1"))
        trust.load_verify_locations(str(root/"cert2"))
        server=ThreadingHTTPServer(("127.0.0.1",0),TemporaryService)
        stack.callback(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.shutdown)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        addr="unix/"+str(root/"admin.sock")
        settings=root/"Caddyfile"
        def write(n):
            body=(ROOT/"deploy/Caddyfile").read_text()
            body=body.replace("workspace.example.org {",f"https://127.0.0.1:{port} {{\n bind 127.0.0.1\n tls {root}/cert{n} {root}/key{n}\n")
            body=body.replace("127.0.0.1:18455",f"127.0.0.1:{server.server_port}")
            settings.write_text(body.replace("{","{\n admin "+addr+"\n auto_https disable_redirects\n",1))
        write(1)
        env=dict(os.environ,HOME=d,XDG_CONFIG_HOME=d,XDG_DATA_HOME=d)
        log=stack.enter_context(open(root/"log","w+"))
        process=subprocess.Popen([binary,"run","--config",settings],cwd=d,env=env,stdout=log,stderr=log)
        def stop():
            resume.set()
            process.terminate()
            process.wait(timeout=10)
        stack.callback(stop)
        def connect():
            c=http.client.HTTPSConnection("127.0.0.1",port,context=trust,timeout=8)
            c.connect()
            return c
        for _ in range(150):
            try:
                first=connect()
                break
            except OSError:
                if process.poll() is not None:raise RuntimeError((root/"log").read_text())
                time.sleep(.04)
        else:
            raise RuntimeError("Caddy failed to start")
        cert=first.sock.getpeercert(binary_form=True)
        first.request("GET","/long?private-marker")
        assert started.wait(timeout=5)
        write(2)
        subprocess.run([binary,"reload","--address",addr,"--config",settings],
                       env=env,cwd=d,stderr=log,check=True,timeout=10)
        resume.set()
        assert first.getresponse().read()==DATA
        first.close()
        second=connect()
        assert cert!=second.sock.getpeercert(binary_form=True)
        second.request("POST","/private-marker?private-marker",body=b"{}")
        error=second.getresponse()
        assert error.status==503 and error.getheader("Retry-After")=="30",error.status
        assert error.getheader("Cache-Control")=="no-store"
        error.read()
        second.close()
        with s.db() as c:assert c.execute("SELECT count(*) FROM projects").fetchone()[0]==1
        print("PASS certificate rotation, single commit after lost reply and maintenance headers")
        def cpu():
            user,system=Path(f"/proc/{process.pid}/stat").read_text().split()[13:15]
            return (int(user)+int(system))/os.sysconf("SC_CLK_TCK")
        for method in ("identity","gzip"):
            start=cpu()
            with contextlib.closing(connect()) as client:
                for _ in range(16):
                    client.request("GET","/style.css",headers={"Accept-Encoding":method})
                    reply=client.getresponse()
                    data=reply.read()
                    assert (gzip.decompress(data) if method=="gzip" else data)==DATA
            print(json.dumps(dict(method=method,bytes=len(data),cpu=round(cpu()-start,4))))
        assert "private-marker" not in (root/"log").read_text()


if __name__=="__main__":run(sys.argv[1])
