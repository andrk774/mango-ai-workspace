"""Local operator only. Start a dedicated loopback Ollama on a free NVIDIA device."""

import contextlib
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path


def query(scope, columns):
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-" + scope + "=" + columns,
                "--format=csv,noheader,nounits",
            ],
            timeout=4,
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise ValueError(
            "Не найдена nvidia-smi. Нужен узел с драйвером NVIDIA"
        ) from None
    except subprocess.TimeoutExpired:
        raise ValueError("Истекло время ожидания nvidia-smi") from None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("Проверьте драйвер NVIDIA и доступ к nvidia-smi") from None
    rows = [
        [cell.strip() for cell in row.split(",")]
        for row in out.stdout.splitlines()
        if row.strip()
    ]
    if any(len(row) != len(columns.split(",")) or not row[0] for row in rows):
        raise ValueError("Неполный ответ nvidia-smi")
    return rows


def inventory():
    devices = query("gpu", "uuid,memory.free")
    busy = {r[0] for r in query("compute-apps", "gpu_uuid")}
    return [dict(uuid=uid, busy=uid in busy, free_mib=int(mib) if mib.isdigit() else None,
                 issue=None if mib.isdigit() else "Счётчик памяти недоступен") for uid,mib in devices]


def partitions():
    """Read-only display. The dedicated daemon only selects whole GPUs."""
    proc=subprocess.run(["nvidia-smi","-L"],timeout=4,capture_output=True,text=True,check=True)
    parent=None
    result=[]
    for row in proc.stdout.splitlines():
        item=re.search(r"\(UUID: ([^() ]+)\)", row)
        if not item:
            continue
        if row.startswith("GPU "):
            parent=item[1]
        elif parent and row.lstrip().startswith("MIG "):
            result.append(dict(gpu=parent,partition=item[1]))
    return result


def available():
    return {dev["uuid"]:dev["free_mib"] for dev in inventory() if not dev["busy"] and dev["free_mib"] is not None}


@contextlib.contextmanager
def slot(uid):
    """Serialize cooperating local CLI launches until their server stops."""
    if not sys.platform.startswith("linux"):
        raise ValueError("Для диагностики NVIDIA нужен Linux с procfs")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        try:
            # An abstract socket disappears on exit and needs no writable directory.
            lock.bind("\0mango-ai-workspace.gpu." + uid.lower())
        except OSError:
            raise ValueError(
                "Не удалось занять ускоритель для проверки Mango"
            ) from None
        yield


@contextlib.contextmanager
def dedicated(uid, minimum):
    if not re.fullmatch(
        r"GPU-[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", uid
    ):
        raise ValueError("Укажите полный UUID NVIDIA из nvidia-smi")
    if minimum < 1:
        raise ValueError("Укажите положительный порог памяти GPU")
    with slot(uid):
        if available().get(uid, -1) < minimum:
            raise ValueError("Ускоритель не найден, занят или недостаточно памяти")
        with _serve(uid) as pid:
            yield pid


@contextlib.contextmanager
def _serve(uid):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = "127.0.0.1:" + str(sock.getsockname()[1])
    old = os.environ.get("OLLAMA_URL")
    try:
        proc = subprocess.Popen(
            ["ollama", "serve"],
            env=dict(
                os.environ,
                CUDA_VISIBLE_DEVICES=uid,
                OLLAMA_HOST=address,
                OLLAMA_NO_CLOUD="1",
            ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise ValueError(
            "Не удалось запустить локальный процесс ollama serve"
        ) from None
    os.environ["OLLAMA_URL"] = "http://" + address
    try:
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                with socket.create_connection(
                    ("127.0.0.1", int(address.split(":")[-1])), 0.2
                ):
                    pass
                break
            except OSError:
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
        else:
            raise ValueError("Локальный профиль недоступен")
        if proc.poll() is not None:
            raise ValueError("Ollama завершилась до проверки")
        yield proc.pid
        if proc.poll() is not None:
            raise ValueError("Выделенный процесс Ollama завершился во время проверки")
    finally:
        if old is None:
            os.environ.pop("OLLAMA_URL", None)
        else:
            os.environ["OLLAMA_URL"] = old
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def start_ticks(pid):
    try:
        return int(Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ",1)[1].split()[19])
    except (OSError,IndexError,ValueError):
        raise ValueError("Не удалось подтвердить время запуска процесса") from None


class ProcessTree(set):
    truncated=False


def children(pid):
    # Some kernels omit /proc/<pid>/task/<tid>/children. PPid in /proc
    # refers to the process even when a Go worker thread forked the runner.
    native = Path("/proc/thread-self/children").is_file()
    descendants = {}
    if not native:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                # comm can contain spaces and parentheses.
                with open(f"/proc/{name}/stat", "rb") as stream:
                    parent = int(stream.read().rsplit(b") ", 1)[1].split()[1])
                descendants.setdefault(parent, []).append(int(name))
            except (OSError, IndexError, ValueError):
                continue  # exited or not visible
    queue = [pid]
    seen = ProcessTree()
    while queue and len(seen) < 256:
        child = queue.pop()
        if child not in seen:
            seen.add(child)
            if not native:
                queue.extend(descendants.get(child, ()))
                continue
            for path in Path(f"/proc/{child}/task").glob("*/children"):
                try:
                    queue.extend(map(int, path.read_bytes().split()))
                except (OSError, ValueError):
                    continue
    seen.truncated=bool(set(queue)-seen)
    return seen


def sample(pid, gpu):
    # Read device PIDs first. Ollama may fork its runner while nvidia-smi starts.
    apps = query("compute-apps", "gpu_uuid,pid,used_memory") if gpu else []
    tree = children(pid)
    out = {"rss_kib": 0, "devices": {}}
    if getattr(tree,"truncated",False):
        out.update(incomplete=True,process_limit=256)
    if gpu:
        try:
            rows=query("gpu","uuid,power.draw,clocks_event_reasons.hw_thermal_slowdown")
            for device,power,thermal in rows:
                if device==gpu:
                    out["thermal"]=thermal if thermal in ("Active","Not Active") else None
                    watts=float(power)
                    if math.isfinite(watts) and watts>=0:
                        out["watts"]=watts
        except ValueError:
            pass
    out["at"]=time.monotonic()
    for item in tree:
        try:
            status = Path(f"/proc/{item}/status").read_text()
            m = re.search(r"VmRSS:\s+(\d+)", status)
            if m:
                out["rss_kib"] += int(m[1])
        except OSError:
            pass
    for uid, process, memory in apps:
        if not process.isdigit():
            out["incomplete"] = True
        elif int(process) in tree:
            if not memory.isdigit():
                out["incomplete"] = True
            else:
                out["devices"][uid] = out["devices"].get(uid, 0) + int(memory)
        elif uid == gpu:
            out["shared"] = True
    return out


def measured(fn, pid, gpu):
    if pid is None:
        if gpu is not None:
            raise ValueError("Не задан PID выделенной службы Ollama")
        return fn()
    if pid <= 0:
        raise ValueError("Укажите положительный PID службы")
    identity=start_ticks(pid)
    samples = [sample(pid, gpu)]
    if start_ticks(pid)!=identity:
        raise ValueError("Изменился процесс службы Ollama")
    if gpu and (samples[0].get("shared") or samples[0].get("incomplete")):
        raise ValueError("Ускоритель занят или не удалось подтвердить доступ к нему")
    if gpu and set(samples[0]["devices"]) - {gpu}:
        raise ValueError("Выделенная служба Ollama уже использует другой GPU")
    if not samples[0]["rss_kib"]:
        raise ValueError("Недоступна память процесса. Проверьте PID и доступ к procfs")
    stop = threading.Event()
    interrupted = False
    reused=False

    def record():
        nonlocal interrupted,reused
        try:
            row=sample(pid,gpu)
            if start_ticks(pid)!=identity:
                interrupted=reused=True
                return
            samples.append(row)
        except (ValueError, OSError, subprocess.SubprocessError):
            interrupted = True

    def watch():
        while not interrupted and not stop.wait(0.2):
            record()

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        result = fn()
    finally:
        stop.set()
        t.join()
    record()
    if reused or start_ticks(pid)!=identity:
        raise ValueError("Изменился процесс службы Ollama")
    result.update(telemetry(samples))
    devices = {
        uid: max(s["devices"].get(uid, 0) for s in samples)
        for uid in set().union(*(s["devices"] for s in samples))
    }
    # Early CUDA initialization alone does not prove placement. The model
    # must still be resident on the requested GPU after this generation.
    placement = "not_requested"
    if gpu:
        if interrupted or any(x.get("incomplete") or not x["rss_kib"] for x in samples):
            placement = "incomplete"
        elif any(x.get("shared") for x in samples):
            placement = "shared"
        elif set(devices) - {gpu}:
            placement = "other_device"
        elif not samples[-1]["devices"].get(gpu):
            placement = "unconfirmed"
        elif type(result.get("vram_bytes")) is not int or result["vram_bytes"] <= 0:
            placement = "model_unconfirmed"
        else:
            placement = "confirmed"
    result.update(
        samples=len(samples),
        peak_rss_kib=max(x["rss_kib"] for x in samples),
        peak_vram_mib=devices,
        requested=gpu,
        placement=placement,
        observed=placement == "confirmed",
    )
    return result


def telemetry(samples):
    gaps=[b.get("at",0)-a.get("at",0) for a,b in zip(samples,samples[1:])]
    energy=None
    if gaps and min(gaps)>=0 and all("watts" in row and "at" in row and not row.get("shared") for row in samples):
        energy=round(sum((a["watts"]+b["watts"])*dt/2 for dt,a,b in zip(gaps,samples,samples[1:])),3)
    return dict(max_gap_s=round(max(gaps,default=0),3),energy_j=energy,
                thermal_samples=[i for i,r in enumerate(samples,1) if r.get("thermal")=="Active"],
                process_limit=next((r["process_limit"] for r in samples if "process_limit" in r),None),
                incomplete=any(r.get("incomplete") for r in samples))
