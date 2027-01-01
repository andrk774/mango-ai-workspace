"""Offline test of a single trusted Docker archive on an isolated CI runner.

This is not a verifier for untrusted image content. Do not run it as a daemon.
"""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tarfile
import time

WEB = "mango-ai-workspace:0.1.0"


def docker(*args, stdin=None):
    return subprocess.run(
        ["docker", *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
        timeout=300 if args[:2] == ("image", "load") else 120,
    ).stdout.strip()


def manifest(kit):
    with tarfile.open(kit, "r:") as bundle:
        entries = [e for e in bundle if e.name == "manifest.json"]
        if len(entries) != 1 or not entries[0].isfile() or entries[0].size > 65536:
            raise ValueError("Проверьте manifest.json")
        with bundle.extractfile(entries[0]) as stream:
            data = json.load(stream)
        if len(data) != 1 or data[0]["RepoTags"] != [WEB]:
            raise ValueError("Нужен один образ рабочей области")
        digest = Path(data[0]["Config"]).name.removesuffix(".json")
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Проверьте идентификатор образа")
        return "sha256:" + digest


def install(kit, *, require_import=False):
    expected = manifest(kit)
    existing = docker("image", "ls", "--no-trunc", "--format", "{{.ID}}", WEB)
    if existing and existing != expected:
        raise ValueError(
            "Под локальным тегом уже есть другая сборка. Сохраните её отдельно до установки."
        )
    if existing and require_import:
        raise ValueError("Образ уже установлен. Нужен чистый импорт.")
    if not existing:
        docker("image", "load", "--input", str(kit))
    if docker("image", "inspect", "--format", "{{.Id}}", WEB) != expected:
        raise ValueError("Загружен другой образ")
    return expected


def breakdown(entries):
    totals = {"base": 0, "dependencies": 0, "application": 0}
    for entry in entries:
        command = entry["CreatedBy"]
        size = re.fullmatch(r"(\d+(?:\.\d+)?)([kMGT]?B)", entry["Size"])
        if not size:
            raise ValueError("Неизвестная единица размера")
        amount = round(
            float(size[1]) * 1000 ** ["B", "kB", "MB", "GB", "TB"].index(size[2])
        )
        group = (
            "dependencies"
            if "pip install" in command
            else "application"
            if "/src/index.html" in command
            else "base"
        )
        totals[group] += amount
    return totals


SMOKE = """
import json, http.client, secrets, store, platform
password=secrets.token_urlsafe(18)
store.account('offline',password)
def send(path,payload,cookie=''):
    conn=http.client.HTTPConnection("127.0.0.1",8460,timeout=20)
    conn.request('POST',path,body=json.dumps(payload),headers={'Content-Type':'application/json','X-Mango':'1','Cookie':cookie})
    response=conn.getresponse()
    assert response.status==200,response.status
    return response.getheader("Set-Cookie"),json.loads(response.read())
cookie,_=send('/api/login',dict(name="offline",password=password))
_,project=send('/api/projects',dict(title="Synthetic"),cookie.split(';',1)[0])
assert project["id"]
print(platform.machine())
"""


def smoke(image):
    container = "maw-release-" + secrets.token_hex(10)
    docker(
        "run",
        "-d",
        "--name",
        container,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        "--tmpfs",
        "/state:uid=11055,gid=11055,mode=700,size=32m",
        "--tmpfs",
        "/tmp:size=16m",
        image,
    )
    try:
        for _ in range(20):
            try:
                docker(
                    "exec",
                    container,
                    "python",
                    "-c",
                    "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8460/health', timeout=2)",
                )
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise RuntimeError("Контейнер не готов")
        return docker("exec", "-i", container, "python", "-", stdin=SMOKE)
    finally:
        docker("rm", "-f", container)


def build_report(kit, previous=None, *, platform=None, clean=False, require_import=False):
    if clean and docker("image", "ls", "-aq"):
        raise ValueError("Хранилище Docker должно быть пустым. Используйте отдельную машину.")
    image = install(kit, require_import=clean or require_import)
    arch = docker("image", "inspect", "--format", "{{.Architecture}}", image)
    if platform and arch != platform:
        raise ValueError(f"У образа архитектура {arch}, ожидалась {platform}")
    machine = smoke(image)
    if {"x86_64": "amd64", "aarch64": "arm64"}.get(machine, machine) != arch:
        raise ValueError(f"Процесс сообщил {machine}, образ собран для {arch}")
    layers = docker("image", "history", "--no-trunc", "--format", "{{json .}}", image)
    result = dict(
        image=image,
        platform=arch,
        machine=machine,
        clean_store_verified=clean,
        import_required=clean or require_import,
        engine=docker("version", "--format", "{{.Server.Version}}"),
        browser=os.getenv("TEST_BROWSER") or None,
        passed=["offline", "login", "create"],
        skipped=["NVIDIA", "physical-device"],
        estimated_bytes=breakdown(map(json.loads, layers.splitlines())),
    )
    if not result["browser"]:
        result["skipped"].append("browser")
    if previous:
        base = json.loads(previous.read_text())["estimated_bytes"]
        result["delta_bytes"] = {
            k: n - base[k] for k, n in result["estimated_bytes"].items()
        }
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trusted_image", type=Path)
    cli.add_argument("--previous", type=Path)
    cli.add_argument("--platform", choices=("amd64", "arm64"))
    cli.add_argument("--clean", action="store_true", help="Требовать пустое хранилище Docker")
    cli.add_argument("--require-import", action="store_true", help="Запретить ранее установленный тег")
    args = cli.parse_args()
    report = build_report(
        args.trusted_image, args.previous, platform=args.platform, clean=args.clean,
        require_import=args.require_import,
    )
    print(json.dumps(report, indent=2))
