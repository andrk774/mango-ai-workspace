"""Exercise two source trees against disposable, independent volumes."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CURRENT = Path(__file__).resolve().parents[1]
PREVIOUS = Path(sys.argv[1]).resolve(strict=True)
if CURRENT.samefile(PREVIOUS):
    raise ValueError("Нужна отдельная директория предыдущего выпуска")

SEED = """
import store as s
s.setup()
s.account("sample","synthetic-qa-password")
s.account("reviewer","synthetic-qa-password")
with s.db(True) as c:
    p=s.create(c,"sample","Учебная копия",{"main.py":"print(1)"},"training")["id"]
    s.save(c,p,"sample",1,{"main.py":"print(2)"},"Проверка обновления")
    c.execute("INSERT INTO members VALUES(?,?,?)",(p,"reviewer","read"))
    c.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)",(p,2,"reviewer",1,"change","Учебное замечание","[]",s.now()))
import manage
print(manage.backup())
"""
VERIFY = """
import store as s
s.setup()
with s.db() as c:
    (p,)=c.execute("SELECT id FROM projects").fetchone()
    assert s.role(c,"reviewer",p)["role"]=="read"
    assert s.read(c,p,1)["main.py"]=="print(1)"
    assert s.read(c,p,2)["main.py"]=="print(2)"
    assert c.execute("SELECT note FROM reviews WHERE project=?",(p,)).fetchone()[0]=="Учебное замечание"
"""


def run(root, storage, program):
    env = dict(
        WORKSPACE_HOME=str(storage),
        PATH=os.environ["PATH"],
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.check_output(
        [sys.executable, "-B", "-c", program], cwd=root, env=env, text=True, timeout=30
    ).strip()


with tempfile.TemporaryDirectory() as folder:
    active = Path(folder) / "before"
    rollback = Path(folder) / "rollback"
    saved = run(PREVIOUS, active, SEED)
    run(
        CURRENT,
        active,
        VERIFY
        + """
with s.db(True) as c:
    s.save(c,p,"sample",2,{"main.py":"print(3)"},"После обновления")
""",
    )
    run(
        PREVIOUS,
        rollback,
        "import manage\nmanage.restore("
        + repr(saved)
        + ")\n"
        + VERIFY
        + '\nwith s.db() as c: assert c.execute("SELECT rev FROM projects").fetchone()[0]==2',
    )
    for asset, name in (
        ("icons.js", "Lucide.txt"),
        ("cyrillic.woff2", "Manrope.txt"),
        ("latin.woff2", "Manrope.txt"),
    ):
        for item in [CURRENT / "public" / asset, CURRENT / "licenses" / name]:
            if not item.is_file() or item.stat().st_size==0:
                raise ValueError(f"Ресурс {asset} отсутствует или не найден файл лицензии {name}")
    print(
        json.dumps(
            dict(
                upgraded=True,
                rollback=True,
                licenses=True,
                python=sys.version.split()[0],
            )
        )
    )
