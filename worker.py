"""Standalone host process. No web access to Docker, tested with rootless Engine."""

import argparse
import inspect
import os
import subprocess
import sys
import threading
import json
import time
import secrets
import math
import privacy
from pathlib import Path

PYTHON = (
    "python@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2"
)
CLI = {
    "claude": ("ANTHROPIC_API_KEY", "claude-sonnet-4-6"),
    "codex": ("OPENAI_API_KEY", "gpt-5.4"),
    "gemini": ("GEMINI_API_KEY", "gemini-2.5-flash"),
}
# Executed exclusively by a fixed Python image. No host or application directories mounted.

def actual_limits(root):
    values={}
    for name in ("memory.max", "pids.max", "cpu.max"):
        try:
            values[name]=(root / name).read_text().strip()
        except OSError:
            values[name]="missing"
    return values


def limits(root):
    """Embedded in both the readiness probe and every actual sandbox."""
    fields=actual_limits(root)
    try:
        quota,period=map(int,fields["cpu.max"].split())
        return (0 < int(fields["memory.max"]) <= 192 * 1024**2
                and 0 < int(fields["pids.max"]) <= 12 and 0 < 2*quota <= period)
    except ValueError:
        return False


CHECK = "from pathlib import Path\n" + inspect.getsource(actual_limits) + inspect.getsource(limits) + """
if not limits(Path('/sys/fs/cgroup')):
 raise SystemExit(78)
"""
PROBE = "from pathlib import Path\nimport json,sys,os\n" + inspect.getsource(actual_limits)+inspect.getsource(limits)+"""
root=Path('/sys/fs/cgroup')
fs=os.statvfs('/job')
print(json.dumps(dict(python=sys.version.split()[0],actual=actual_limits(root),free=fs.f_bavail*fs.f_frsize)))
if not limits(root):
 raise SystemExit(78)
"""

BOOT = CHECK + r"""
import json,sys,os,subprocess,tempfile,resource,threading,time
entered=time.monotonic()
os.chdir('/job')
job=json.load(sys.stdin)
fs=os.statvfs('/job')
need=sum(((len(v.encode())+fs.f_frsize-1)//fs.f_frsize)*fs.f_frsize for v in job['files'].values())+len(job.get('stdin','').encode())
if need>fs.f_bavail*fs.f_frsize:
 print(json.dumps([73,"","Недостаточно места для снимка",False,sys.version.split()[0],dict(missing=need-fs.f_bavail*fs.f_frsize)]))
 sys.exit(0)
for k,v in job['files'].items():
 p=Path(k)
 if not k or p.is_absolute() or '..' in p.parts or '\\' in k:sys.exit(2)
 p.parent.mkdir(parents=True,exist_ok=True)
 with p.open('x') as f:f.write(v)
for key,value in [('CPU',8),('AS',128*1024**2),('FSIZE',65536),('NOFILE',64),('CORE',0)]:
 resource.setrlimit(getattr(resource,'RLIMIT_'+key),(value,value))
import time,stat,hashlib
root=Path('/sys/fs/cgroup')
def snapshot():
 files={}
 # Do not follow symlinks or open special files, even after the command.
 try:
  for top,dirs,names in os.walk('/job',followlinks=False):
   for leaf in names:
    path=Path(top)/leaf
    name=str(path.relative_to('/job'))
    if len(files)>=700 or len(name)>256: return files,True
    if not stat.S_ISREG(path.lstat().st_mode):
     files[name]='special'
     continue
    fd=os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY)
    with os.fdopen(fd,'rb') as f:
     if stat.S_ISREG(os.fstat(fd).st_mode):
      files[name]=hashlib.sha256(f.read(1048576)).digest()
  return files,False
 except (OSError,ValueError):
  return files,True
def sample():
 try:
  stat=dict(x.split() for x in (root/'cpu.stat').read_text().splitlines())
  series.append([int((time.monotonic()-now)*1000),int((root/'memory.current').read_text()),int(stat['throttled_usec'])])
 except (OSError,ValueError,KeyError):pass
def watch():
 while not done.wait(.15) and len(series)<150:sample()
before,_=snapshot()
now=time.monotonic()
series=[]
done=threading.Event()
timer=threading.Thread(target=watch,daemon=True)
sample()
timer.start()
disk=os.statvfs('/job')
zone=job.get('tz','UTC0')
if zone not in ('UTC0','MSK-3','EST5'):sys.exit(2)
output = ['','']
streams = [{},{}]
def collect(pipe,i):
 import codecs,time
 start=globals().get("started",time.monotonic())
 first_ms=None
 peak=rate=second=invalid=0
 decoder=codecs.getincrementaldecoder("utf8")("surrogateescape")
 def errors(data,final=False):
  text=decoder.decode(data,final)
  return 0 if text.isascii() else sum(0xdc80<=ord(ch)<=0xdcff for ch in text)
 first,tail=b'',b''
 count=0
 read=getattr(pipe,"read1",pipe.read)
 while chunk:=read(8192):
  elapsed=time.monotonic()-start
  if first_ms is None:first_ms=round(1000*elapsed,3)
  if int(elapsed)!=second:second,rate=int(elapsed),0
  rate+=len(chunk)
  peak=max(peak,rate)
  invalid+=errors(chunk)
  count+=len(chunk)
  take=12000-len(first)
  first+=chunk[:take]
  tail=(tail+chunk[take:])[-12000:]
 invalid+=errors(b"",True)
 if count>24000:
  # Don't assemble a new Unicode scalar across an omitted byte range.
  head=codecs.getincrementaldecoder("utf8")("replace")
  left=head.decode(first,False)
  while tail and tail[0]&0xc0==0x80 and len(tail)>11997:tail=tail[1:]
  omitted=count-len(first)+len(head.getstate()[0])-len(tail)
  text=left+tail.decode("utf8","replace")
 else:
  left=text=(first+tail).decode("utf8","replace")
  omitted=0
 output[i]=(text,omitted>0)
 if "streams" in globals():
  streams[i]=dict(bytes=count,invalid=invalid,invalid_fraction=invalid/count if count else 0,
    first_ms=first_ms,peak=peak,omitted=omitted,split=len(left),truncated=bool(omitted))
with tempfile.TemporaryFile(dir='/job') as src:
 src.write(job.get('stdin','').encode())
 src.seek(0)
 started=time.monotonic()
 r=subprocess.Popen(['/bin/sh','-c',job['command']],stdin=src,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env={'TZ':zone,'HOME':'/job','TMPDIR':'/job','PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1'})
 t=threading.Thread(target=collect,args=(r.stderr,1))
 t.start()
 collect(r.stdout,0)
 t.join()
 code=r.wait()
 finished=time.monotonic()
 done.set()
 timer.join()
 sample()
 after,partial=snapshot()
 changed={k:'удалён' if k not in after else 'создан' if k not in before else 'изменён' for k in sorted(before.keys() | after.keys()) if before.get(k)!=after.get(k)}
 details=dict(streams=streams,limits=actual_limits(root),cpus=len(os.sched_getaffinity(0)),elapsed_ms=round(1000*(finished-started),3),prepare_ms=round(1000*(started-entered),3),tz=zone,series=series,diskFree=disk.f_bavail*disk.f_frsize,partial=partial,changed=changed)
 print(json.dumps([code,output[0][0],output[1][0],any(x[1] for x in output),sys.version.split()[0],details]))
"""


def preflight():
    name = "maw-probe-" + secrets.token_hex(12)
    args = build(name, "shell", {})
    try:
        result=subprocess.run(args[:-1]+[PROBE],stdin=subprocess.DEVNULL,capture_output=True,timeout=20)
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["docker","rm","-f",name],timeout=5,capture_output=True)
        except (OSError,subprocess.SubprocessError):
            pass
        raise RuntimeError("Истекло время пробы контейнера. Терминал заблокирован.") from None
    except OSError:
        raise RuntimeError("Нет доступа к Docker CLI.") from None
    if result.returncode==78:
        raise RuntimeError("Терминал заблокирован. Нужен cgroup v2 с memory.max ≤ 192 МиБ, pids.max ≤ 12 и cpu.max ≤ 0,5 CPU. Измерено "+getattr(result,'stdout',b'').decode(errors='replace')[:350])
    if result.returncode:
        detail=result.stderr.lower()
        if b"no such image" in detail or b"unable to find image" in detail:
            raise RuntimeError("Не установлен закреплённый образ Python.")
        if b"cgroup" in detail or b"cpu quota" in detail:
            raise RuntimeError("Docker не может применить контроллеры cgroup.")
        raise RuntimeError("Проверьте связь с Docker и настройки runtime.")
    report=json.loads(result.stdout)
    report.update(image=PYTHON,verified=int(time.time()),
                  requested={"memory.max":192*1024**2,"pids.max":12,"cpus":0.5})
    return report


def engine_id():
    try:
        identity=subprocess.run(["docker","info","--format","{{.ID}}"],timeout=5,capture_output=True,check=True,text=True).stdout.strip()
        if identity:
            return identity
    except (OSError,subprocess.SubprocessError):
        pass
    raise RuntimeError("Потеряна связь с Docker. Требуется повторная проверка.")



def isolated(key, network):
    peers = [entry.get("Name") for entry in network.get("Containers", {}).values()]
    return (
        network.get("Internal") is True and network.get("Driver") == "bridge"
        and not network.get("EnableIPv6")
        and network.get("Options", {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated"
        and peers == ["maw-egress-" + key]
    )


def gateway_ready(key):
    try:
        result = subprocess.run(
            ["docker", "network", "inspect", "maw-" + key],
            capture_output=True, timeout=5, check=True,
        )
        return isolated(key, json.loads(result.stdout)[0])
    except (ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return False


def available():
    cfg = {}
    if os.getenv("WORKSPACE_CLOUD") != "1":
        return cfg
    for key, (secret, model) in CLI.items():
        if (
            os.environ.get(secret)
            and gateway_ready(key)
            and subprocess.run(
                ["docker", "image", "inspect", "mango-assist-" + key + ":0.1.0"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        ):
            cfg[key] = os.getenv(key.upper() + "_MODEL", model)
    return cfg


def stopped(value):
    if isinstance(value, list):
        return any(map(stopped, value))
    if not isinstance(value, dict):
        return False
    return any(
        (key in ("stop_reason", "finish_reason", "finishReason", "done_reason", "reason", "subtype")
         and str(v).lower() in ("length", "max_tokens", "max_output_tokens", "error_max_turns"))
        or stopped(v) for key, v in value.items()
    )


def parse(key, output):
    result = parse_output(key, output)
    if key == "shell":
        return result
    data = [json.loads(line) for line in output.splitlines() if line.strip()] if key == "codex" else json.loads(output)
    if stopped(data):
        return (*result, {"truncated": True})
    return result


def render_stream(text, info):
    def progress(part):
        return "\n".join(line.rstrip("\r").rsplit("\r",1)[-1]
                         for line in part.replace("\r\n","\n").split("\n"))
    if not info.get("omitted"):
        return progress(text)
    cut = info["split"]
    return (progress(text[:cut]) + f"\n[… пропущено {info['omitted']} байт …]\n"
            + progress(text[cut:]))


def parse_output(key, output):
    if key == "shell":
        code, out, err, truncated, version,*stats = json.loads(output)
        streams = stats[0].get("streams", []) if stats else []
        if streams or not truncated:
            out, err = [render_stream(value, info) for value, info in zip((out, err), streams or [{},{}])]
        warning = "Есть байты вне UTF-8." if any(info["invalid"] for info in streams) else ""
        text = "\n".join(filter(None, (out, err, "Вывод сокращён, показаны начало и конец." if truncated else "", warning, f"Код выхода: {code}")))
        return (text, None, None, 0, dict(stdout=out, stderr=err, truncated=truncated,
                telemetry=stats[0] if stats else {},python=version, image=PYTHON, exit=code, memoryMiB=192, pids=12, cpus=0.5))
    if key == "codex":
        events = [json.loads(line) for line in output.splitlines() if line.strip()]
        text = "\n".join(
            e["item"]["text"]
            for e in events
            if e.get("type") == "item.completed"
            and e["item"].get("type") == "agent_message"
        )
        usage = next((e.get("usage", {}) for e in events if e["type"] == "turn.completed"), {})
        return text, usage.get("input_tokens"), usage.get("output_tokens"), None
    data = json.loads(output)
    if key == "claude":
        if data.get("is_error"):
            raise ValueError()
        usage = data.get("usage", {})
        return (
            data["result"],
            usage.get("input_tokens"),
            usage.get("output_tokens"),
            data.get("total_cost_usd"),
        )
    usage = [
        m.get("tokens", {}) for m in data.get("stats", {}).get("models", {}).values()
    ]
    return (
        data["response"],
        sum(e.get("prompt", 0) for e in usage) if usage else None,
        sum(e.get("candidates", 0) for e in usage) if usage else None,
        None,
    )


def build(name, key, cfg):
    args = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "-i",
        "--name",
        name,
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--ipc=none",
        "--user",
        "65499:65499",
        "--ulimit",
        "nofile=256:256",
        "--ulimit",
        "core=0:0",
        "--log-driver=none",
    ]
    runtime = os.getenv("WORKSPACE_RUNTIME", "")
    if runtime:
        if runtime not in ("runsc", "kata", "kata-runtime"):
            raise ValueError("Неизвестный runtime")
        args.append("--runtime=" + runtime)
    if key == "shell":
        return args + [
            "--network=none",
            "--memory=192m",
            "--cpus=0.5",
            "--pids-limit=12",
            "--ulimit",
            "nproc=12:12",
            "--tmpfs",
            "/job:rw,noexec,nosuid,nodev,size=16m,mode=1777",
            PYTHON,
            "python",
            "-I",
            "-B",
            "-c",
            BOOT,
        ]
    secret, _ = CLI[key]
    model = cfg[key]
    commands = {
        "claude": [
            "claude",
            "-p",
            "--model",
            model,
            "--tools",
            "",
            "--no-session-persistence",
            "--max-budget-usd",
            os.getenv("CLAUDE_REQUEST_USD", "0.50"),
            "--output-format",
            "json",
        ],
        "gemini": [
            "gemini",
            "-m",
            model,
            "--approval-mode",
            "plan",
            "--output-format",
            "json",
            "-p",
            "Ответь по тексту со стандартного ввода. Без вызовов инструментов.",
        ],
        "codex": [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            "-m",
            model,
            "-",
        ],
    }
    return (
        args
        + [
            "--network=maw-" + key,
            "--dns=127.0.0.1",
            "-e", f"HTTPS_PROXY=http://maw-egress-{key}:8080",
            "-e", f"https_proxy=http://maw-egress-{key}:8080",
            "--memory=768m",
            "--cpus=1",
            "--pids-limit=64",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=96m,mode=1777",
            "--workdir",
            "/tmp",
            "-e",
            "HOME=/tmp",
            "-e",
            secret,
            "mango-assist-" + key + ":0.1.0",
        ]
        + commands[key]
    )


def pipe_exchange(pipe, exited, grace=2):
    """Bound both the buffered output and the lifetime of an inherited pipe."""
    import selectors
    data=bytearray()
    deadline=None
    with selectors.DefaultSelector() as monitor:
        monitor.register(pipe,selectors.EVENT_READ)
        while True:
            if exited() and deadline is None:
                deadline=time.monotonic()+grace
            if deadline is not None and time.monotonic()>=deadline:
                raise TimeoutError("Дочерний процесс не закрыл канал")
            if not monitor.select(.05):
                continue
            part=os.read(pipe.fileno(),32768)
            if not part:
                return data
            if len(data)<1048576:
                data.extend(part)


def execute(job, cfg):
    key = job["provider"]
    # No implicit default or fallback if the selected model changed after handoff.
    if key != "shell" and (
        key not in CLI or not job.get("model") or job["model"] != cfg.get(key)
    ):
        raise ValueError("Требуется повторное подтверждение модели")
    if key != "shell":
        privacy.check_dispatch(job)
    cfg = {} if key == "shell" else {key: job["model"]}
    if job.get("runtime") and job["runtime"]!=os.getenv("WORKSPACE_RUNTIME"):
        raise ValueError("Требуемый runtime недоступен")
    name = "maw-" + secrets.token_hex(12)
    payload = job["payload"]
    raw = (
        json.dumps(payload, ensure_ascii=False) if key == "shell" else payload
    ).encode()
    if key != "shell" and not gateway_ready(key):
        raise ValueError("Шлюз недоступен")
    args = build(name, key, cfg)
    proc = subprocess.Popen(
        args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0
    )
    buf = bytearray()

    def exchange():
        try:
            rest=memoryview(raw)
            while rest:
                rest=rest[proc.stdin.write(rest):]
            proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            if os.name=="posix":
                buf.extend(pipe_exchange(proc.stdout,lambda:proc.poll() is not None))
            else:
                while part:=proc.stdout.read(32768):
                    if len(buf)<1048576:
                        buf.extend(part)
        except OSError:
            buf.clear()

    thread = threading.Thread(target=exchange, daemon=True)
    thread.start()
    try:
        proc.wait(timeout=20 if key == "shell" else 120)
        thread.join(3)
        if proc.returncode or thread.is_alive() or len(buf) > 1048576:
            raise ValueError()
        result = parse(key, buf.decode())
        if not result[0].strip() or len(result[0]) > 65536:
            raise ValueError()
        if key != "shell" and os.environ[CLI[key][0]] in result[0]:
            raise ValueError()
        if result[3] is not None and (not math.isfinite(result[3]) or result[3] < 0):
            raise ValueError()
        return result
    finally:
        if proc.poll() is None:
            proc.kill()
            subprocess.run(
                ["docker", "rm", "-f", name],
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proc.wait()
        thread.join(1)
        proc.stdout.close()
        if not proc.stdin.closed:
            proc.stdin.close()


def run(container=None, once=False):
    """The host chooses its own destination, image and credentials."""
    if container:
        if container not in ("mango-ai-workspace-web-1", "mango-store-workspace"):
            raise ValueError("Проверьте имя контейнера")
        base = ["docker", "exec", "-i", container, "python", "manage.py"]
    else:
        base = [sys.executable, str(Path(__file__).resolve().with_name("manage.py"))]

    def invoke(op, d=None):
        r = subprocess.run(
            base + [op],
            input=json.dumps(d).encode(),
            capture_output=True,
            timeout=30,
            check=True,
        )
        if r.stdout.strip():
            return json.loads(r.stdout)

    engine=None
    tools={}
    while True:
        try:
            current=engine_id()
            if current!=engine or time.time()-tools["verified"]>=60:
                tools=preflight()
                engine=current
        except RuntimeError as error:
            engine=None
            try:
                invoke("offline")
            except (OSError,subprocess.SubprocessError):
                pass
            if once:
                raise
            print(str(error),file=sys.stderr,flush=True)
            time.sleep(5)
            continue
        cfg = available()
        cfg["tools"]=tools
        cfg["runtime"]=os.getenv("WORKSPACE_RUNTIME","")
        try:
            job = invoke("take", privacy.announce(cfg))
            if job:
                report = {"id": job["id"], "lease": job["lease"]}
                try:
                    report["result"] = execute(job, cfg)
                except subprocess.TimeoutExpired:
                    report["error"] = "Время ожидания истекло. Повтор не выполнялся."
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    OSError,
                    subprocess.SubprocessError,
                ):
                    report["error"] = (
                        "Ошибка исполнителя. Проверьте локальный образ и конфигурацию."
                    )
                invoke("finish", report)
        except (OSError, ValueError, subprocess.SubprocessError):
            engine=None
            if once:
                raise
            print("Очередь временно недоступна", file=sys.stderr, flush=True)
        if once:
            return
        time.sleep(3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--container")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--probe", action="store_true",help="Проверить ограничения без доступа к проектам")
    options = parser.parse_args()
    try:
        if options.probe:
            print(json.dumps(preflight(),ensure_ascii=False,indent=2))
        else:
            run(options.container, options.once)
    except RuntimeError as exc:
        sys.exit(str(exc))
