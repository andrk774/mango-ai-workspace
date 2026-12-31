"""Local operator only. Start a dedicated loopback Ollama on a free NVIDIA device."""

import contextlib, os, socket, subprocess, time, threading, re
from pathlib import Path


def query(scope, columns):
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
    return [
        [cell.strip() for cell in row.split(",")]
        for row in out.stdout.splitlines()
        if row.strip()
    ]


def available():
    devices = query("gpu", "uuid,memory.free")
    busy = {r[0] for r in query("compute-apps", "gpu_uuid")}
    return {uid: int(mib) for uid, mib in devices if uid not in busy and mib.isdigit()}


@contextlib.contextmanager
def dedicated(uid, minimum):
    if (
        not re.fullmatch(r"GPU-[a-fA-F0-9-]{16,60}", uid)
        or uid not in available()
        or available().get(uid, -1) < minimum
    ):
        raise ValueError("Ускоритель занят или недостаточно памяти")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = "127.0.0.1:" + str(sock.getsockname()[1])
    old = os.environ.get("OLLAMA_URL")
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
    seen = set()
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
    return seen


def sample(pid, gpu):
    tree = children(pid)
    out = {"rss_kib": 0, "devices": {}}
    for item in tree:
        try:
            status = Path(f"/proc/{item}/status").read_text()
            m = re.search(r"VmRSS:\s+(\d+)", status)
            if m:
                out["rss_kib"] += int(m[1])
        except OSError:
            pass
    if gpu:
        for uid, process, memory in query("compute-apps", "gpu_uuid,pid,used_memory"):
            if process.isdigit() and int(process) in tree and memory.isdigit():
                out["devices"][uid] = out["devices"].get(uid, 0) + int(memory)
    return out


def measured(fn, pid, gpu):
    if pid is None:
        return fn()
    if pid <= 0:
        raise ValueError("Укажите положительный PID службы")
    samples = [sample(pid, gpu)]
    if not samples[0]["rss_kib"]:
        raise ValueError("Недоступна память процесса. Проверьте PID и доступ к procfs")
    stop = threading.Event()

    def watch():
        while not stop.wait(0.2):
            try:
                samples.append(sample(pid, gpu))
            except (OSError, subprocess.SubprocessError):
                break

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        result = fn()
    finally:
        stop.set()
        t.join()
    samples.append(sample(pid, gpu))
    devices = {
        uid: max(s["devices"].get(uid, 0) for s in samples)
        for uid in set().union(*(s["devices"] for s in samples))
    }
    result.update(
        samples=len(samples),
        peak_rss_kib=max(x["rss_kib"] for x in samples),
        peak_vram_mib=devices,
        requested=gpu,
        observed=bool(gpu and set(devices) == {gpu} and devices[gpu] > 0),
    )
    return result
