"""Temporary synthetic multi-user lesson. The runner never executes a command."""
import argparse
import asyncio
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import resource
import sqlite3
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import assist
import manage
import operations
import store as s


def sample(function):
    clock=time.monotonic()
    try:
        function()
        return round((time.monotonic()-clock)*1000,3)
    except (sqlite3.Error,ValueError,RuntimeError):
        return None


def assignment(project,owner):
    with s.db(True) as c:
        row=c.execute("SELECT * FROM projects WHERE id=?",(project,)).fetchone()
        assist.enqueue(c,row,owner,"shell","shell","file.txt","synthetic",None)
    start=time.monotonic()
    job=manage.take({})
    duration=round((time.monotonic()-start)*1000,3)
    if not job:raise RuntimeError("Нет выдачи")
    manage.finish(dict(job,error="Учебная проверка. Не запускалось."))
    return duration


def queue_during_copy(project,owner):
    calls={"before":[assignment(project,owner)],"during":[]}
    def between(code,left,total):
        if not calls["during"] and 0<left<total:
            calls["during"].append(assignment(project,owner))
    with closing(sqlite3.connect(s.HOME/"workspace.db")) as source, closing(sqlite3.connect(":memory:")) as target:
        source.backup(target,pages=8,progress=between)
    calls["after"]=[assignment(project,owner)]
    assert calls["during"]
    return calls


def resident():
    return int(Path("/proc/self/statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")


def lesson(n,project_bytes,budget):
    s.setup()
    owner=[f"learner{i}" for i in range(n)]
    password=s.token()
    data={"file.txt":"a"*project_bytes}
    for student in owner:
        s.account(student,password)
    with s.db(True) as c:
        ids=[s.create(c,user,"exercise",data,"rehearsal")["id"] for user in owner]
    baseline=resident()
    cgroup=Path("/sys/fs/cgroup")
    if (cgroup/"memory.max").is_file():
        ceiling=(cgroup/"memory.max").read_text().strip()
        if ceiling!="max":
            available=int(ceiling)-int((cgroup/"memory.current").read_text())
            budget=min(budget,baseline+available)
    lanes=min(n,max(0,(budget-baseline)//(20*1024**2)))
    if not lanes:raise ValueError("Недостаточно памяти для входа")
    login=lambda i: sample(lambda:s.login(owner[i],password,owner[i]))
    def save(i):
        with s.db(True) as db:
            s.save(db,ids[i],owner[i],1,{"file.txt":"b"*project_bytes},"updated")
    def read(i):
        with s.db(operation="history") as db:
            if s.read(db,ids[(i+1)%n],1)!=data:raise ValueError("История изменилась")
    started=time.monotonic()
    with ThreadPoolExecutor(max_workers=lanes) as pool:
        login_ms=list(pool.map(login,range(n)))
    latest_login=round(1000*(time.monotonic()-started),2)
    barrier=threading.Barrier(n*2,timeout=15)
    def concurrent(func,i):
        barrier.wait()
        return sample(lambda:func(i))
    with ThreadPoolExecutor(max_workers=n*2) as pool:
        handles=[(name,pool.submit(concurrent,task,i)) for i in range(n) for name,task in [("save",save),("history",read)]]
    requests={op:[f.result() for name,f in handles if name==op] for op in ("save","history")}
    requests.update(login=login_ms,**queue_during_copy(ids[0],owner[0]))
    samples=[]
    for _ in range(6):
        with s.db() as c:
            queue=c.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]
        samples.append([resident(),queue])
        if len(samples)>=2 and all(m<=baseline and q==0 for m,q in samples[-2:]):break
        time.sleep(.05)
    return dict(users=n,bytes=project_bytes,budget=budget,base=baseline,memory=1024*resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                recovery=samples,requests=requests,last_login_ms=latest_login,login_lanes=lanes)


async def run(n,size,budget):
    with tempfile.TemporaryDirectory() as tmp,patch.object(s,"HOME",Path(tmp)),patch.dict(os.environ,WORKSPACE_EXPECT_VOLUME="0"):
        task=asyncio.create_task(asyncio.to_thread(lesson,n,size,budget))
        delay=[]
        while not task.done():
            start=time.monotonic()
            await asyncio.sleep(.02)
            delay.append(round(max(0,time.monotonic()-start-.02)*1000,3))
        stage=await task
        stage["requests"]["timer"]=delay
        result=operations.exercise([stage],size,stage["budget"])
        result.update(peak_bytes=stage["memory"],last_login_ms=stage["last_login_ms"],login_lanes=stage["login_lanes"])
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users",default=30,type=int,choices=range(1,61))
    parser.add_argument("--bytes",default=65536,type=int)
    parser.add_argument("--memory-mib",default=768,type=int)
    args=parser.parse_args()
    if not 0<args.bytes<=131072:parser.error("1..131072")
    print(json.dumps(asyncio.run(run(args.users,args.bytes,args.memory_mib*1024**2)),indent=2))
