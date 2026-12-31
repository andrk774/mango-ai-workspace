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
    item = next(
        v
        for d in ast.walk(tree)
        if isinstance(d, ast.Dict)
        for k, v in zip(d.keys, d.values)
        if isinstance(k, ast.Constant) and k.value == "workspace"
    )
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
    compose = dict(
        image=service["image"],
        port=int(port["published"]),
        inside=port["target"],
        volume=service["volumes"][0]["target"],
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


def smoke(image):
    if not re.fullmatch(r"mango-ai-workspace:[0-9a-z._-]+", image):
        raise ValueError("Укажите локальный тег Mango AI Workspace")
    return docker(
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
        "--tmpfs=/state:rw,noexec,nosuid,nodev,size=64m,uid=11055,gid=11055,mode=700",
        "-e",
        "OLLAMA_URL=http://localhost",
        "-e",
        "OLLAMA_MODEL=test",
        "--entrypoint=python",
        image,
        "-",
        raw=PROBE,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--store", type=Path, default=Path("../mango-nas"))
    p.add_argument("--shell", action="store_true")
    p.add_argument("--ollama", action="store_true")
    p.add_argument("--smoke", metavar="LOCAL_IMAGE")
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
        print(smoke(a.smoke))
