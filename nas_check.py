"""Operator utility. Only reads local image metadata unless --smoke is requested."""

import argparse, ast, json, re, subprocess
from pathlib import Path
import worker


def docker(*args, raw=None):
    return subprocess.run(
        ["docker", *args],
        input=raw,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout


def catalogue(folder):
    # No importing executable code from the second repository.
    tree = ast.parse((folder / "catalog.py").read_text())
    matches = [
        v
        for d in ast.walk(tree)
        if isinstance(d, ast.Dict)
        for k, v in zip(d.keys, d.values)
        if isinstance(k, ast.Constant) and k.value == "workspace"
    ]
    if len(matches)!=1:
        raise ValueError("В каталоге нужна ровно одна запись Workspace")
    item=matches[0]
    values = {k.arg: ast.literal_eval(k.value) for k in item.keywords}
    host = (folder / "hostctl.py").read_text()
    pids = re.search(r'"--pids-limit",\s*"(\d+)"', host)
    memory = re.search(r'"--memory=(\d+)m"', host)
    return dict(
        image=values["image"],
        port=values["port"],
        inside=values["inside"],
        volume=values["volume"],
        pids=int(pids[1]) if pids else None,
        memory=int(memory[1]) * 1048576 if memory else None,
    )


def inventory(opts, store):
    services = opts["services"]
    service = services["web"]
    port = service["ports"][0]
    target=store["volume"]
    volumes=[v for v in service["volumes"] if v["target"]==target]
    if len(volumes)!=1:
        raise ValueError("Не найдена единственная точка постоянного тома "+target)
    if volumes[0].get("read_only") or volumes[0].get("type")=="tmpfs":
        raise ValueError("Нужен постоянный том с правом записи")
    compose = dict(
        image=service["image"],
        port=int(port["published"]),
        inside=port["target"],
        volume=volumes[0]["target"],
        pids=service["pids_limit"],
        memory=int(service["mem_limit"]),
    )
    images = [s["image"] for s in services.values()]
    diff = {
        k: dict(store=value, compose=compose[k])
        for k, value in store.items()
        if value != compose[k]
    }
    return images, diff


PROBE = r"""
import secrets,subprocess,sys,urllib.request as client,urllib.error,json,http.cookiejar,time,os
assert os.getuid()==11055 and os.access("/state",os.W_OK), "Проверьте владельца /state и права пользователя 11055"
key=secrets.token_urlsafe(30)
subprocess.run([sys.executable,"manage.py","user","probe","--stdin"],text=True,input=key+"\n",check=True,stdout=subprocess.DEVNULL)
app=subprocess.Popen([sys.executable,"-m","uvicorn","main:app","--host","127.0.0.1","--port","8460","--no-access-log"],stderr=subprocess.DEVNULL)
opener=client.build_opener(client.ProxyHandler({}),client.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(url,d=None,method=None):
    data=None if d is None else json.dumps(d).encode()
    with opener.open(client.Request("http://127.0.0.1:8460"+url,data,{"X-Mango":"1","Content-Type":"application/json"},method=method),timeout=4) as r:
        return json.load(r)
try:
    for i in range(50):
        try:
            if call("/health")["status"]=="ok":break
        except OSError:time.sleep(.2)
    call("/api/login",dict(name="probe",password=key))
    u="/api/projects/"+call("/api/projects",dict(title="NAS probe"))["id"]
    filename="local-only/test.txt"
    call(u+"/files",dict(rev=1,path=filename,text="test"),"PUT")
    assert call(u)["files"][filename]=="test"
    try:
        call(u+"/ask-preview",dict(provider="ollama",model="test",recipient="http://localhost",path=filename,rev=2,question="test"))
        raise RuntimeError("Missing local-only guard")
    except urllib.error.HTTPError as e:
        if e.code!=403:raise
    print("PASS NAS temporary volume, sign-in, write, read and local-only refusal")
finally:
    app.terminate();app.wait(timeout=10)
"""


def storage(free,quota,inodes,required,filesystem):
    if min(free,quota,inodes,required)<0:
        raise ValueError("Недопустимое значение объёма")
    local=filesystem in {"ext4","xfs","btrfs","zfs"}
    return dict(pool=free,quota=quota,available=min(free,quota),inodes=inodes,
                ready=local and inodes>=required and min(free,quota)>0,
                wal="проверить блокировки" if not local else "локальный том, проверьте блокировки перед работой")


def shutdown(queued,running,mounted_by):
    return dict(steps=["Остановить приём через drain","Завершить задания","Остановить исполнитель",
                       "Снять и проверить копию","Остановить web","Сверить занятость пула"],
                complete=not (queued or running or mounted_by))


def smoke(image, idle_seconds=0):
    if not re.fullmatch(r"mango-ai-workspace:[0-9a-z._-]+", image):
        raise ValueError("Укажите локальный тег Mango AI Workspace")
    if type(idle_seconds) is not int or not 0 <= idle_seconds <= 86400:
        raise ValueError("Время простоя должно быть в пределах суток")
    import secrets,time
    volume="maw-check-"+secrets.token_hex(12)
    command=[
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--network=none",
        "--user=11055:11055",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--read-only",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m",
        "--mount",f"type=volume,src={volume},dst=/state",
        "-e",
        "OLLAMA_URL=http://localhost",
        "-e",
        "OLLAMA_MODEL=test",
        "--entrypoint=python",
        image,
        "-",
    ]
    # The local image must own /state as uid 11055. Never modify an existing volume.
    if docker("volume","create",volume).strip()!=volume:
        raise ValueError("Не удалось создать одноразовый том")
    try:
        results=[]
        for phase,script in (("prepare",PROBE),("first",RESTART),("repeat",RESTART)):
            if phase=="first" and idle_seconds:
                # Allow natural idle time on this disposable mount. No disk control commands.
                time.sleep(idle_seconds)
            started=time.monotonic()
            result=docker(*command,raw=script)
            row=dict(phase=phase,ms=round(1000*(time.monotonic()-started)))
            if phase=="prepare":
                row["status"]=result.strip()
            else:
                row.update(json.loads(result))
                row["idle_seconds"]=idle_seconds if phase=="first" else 0
            results.append(row)
        return results
    finally:
        docker("volume","rm",volume)


RESTART=r"""
import os,json,time
def timed_read():
    start=time.perf_counter_ns()
    with open("/state/workspace.db","rb",buffering=0) as db:
        assert db.read(4096).startswith(b"SQLite format 3\0")
    return round((time.perf_counter_ns()-start)/1e6,4)
first_ms=timed_read()
next_ms=timed_read()
import store as s
os.environ["WORKSPACE_EXPECT_VOLUME"]="1"
s.setup()
with s.db() as c:
    pid,rev=c.execute("SELECT id,rev FROM projects").fetchone()
    assert rev==2
    import files
    assert s.read(c,pid,rev)=={**files.SAMPLE,"local-only/test.txt":"test"}
print(json.dumps(dict(status="PASS restart",first_read_ms=first_ms,repeat_read_ms=next_ms)))
"""


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--store", type=Path, default=Path("../mango-nas"))
    p.add_argument("--shell", action="store_true")
    p.add_argument("--ollama", action="store_true")
    p.add_argument("--smoke", metavar="LOCAL_IMAGE")
    p.add_argument("--idle-seconds",type=int,default=0,help="Пауза перед первым чтением тестового тома")
    a = p.parse_args()
    cfg = json.loads(
        docker(
            "compose",
            "-f",
            "compose.yaml",
            *(["-f", "deploy/ollama.yaml"] if a.ollama else []),
            "config",
            "--format",
            "json",
        )
    )
    images, diff = inventory(cfg, catalogue(a.store))
    if a.shell:
        images.append(worker.PYTHON)
    missing = []
    for image in images:
        try:
            docker("image", "inspect", image, "--format", "{{.Id}}")
        except subprocess.CalledProcessError as exc:
            if "No such" not in exc.stderr:
                raise
            missing.append(image)
    print(json.dumps(dict(images=images, missing=missing, differences=diff), indent=2))
    if a.smoke:
        print(smoke(a.smoke,a.idle_seconds))
