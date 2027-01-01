from pathlib import Path
from contextlib import asynccontextmanager
import json
import asyncio
import logging
import time
import sqlite3
import manage
import operations
import os
from urllib.parse import urlsplit
from typing import Literal
from fastapi import FastAPI, Request, Response, Query
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ConfigDict
from starlette.concurrency import run_in_threadpool
import store as s
import files
import assist
import privacy
import guard as transfer_guard
import identity
import review_room

BASE = Path(__file__).parent


async def snapshots():
    while True:
        await asyncio.sleep(600)
        try:
            await run_in_threadpool(manage.maintenance)
            if (await run_in_threadpool(operations.report))["wal_warning"]:
                logging.warning("Журнал SQLite велик. Проверьте свободное место и длительные чтения.")
        except Exception:
            logging.error(
                "Ошибка резервного копирования. Проверьте свободное место и каталог backups."
            )


@asynccontextmanager
async def lifespan(app):
    with operations.lease():
        s.setup()
        operations.incident("startup",0,0)
        task = asyncio.create_task(snapshots())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(identity.router)
app.mount("/static", StaticFiles(directory=BASE / "public"), name="assets")


@app.middleware("http")
async def guard(req, call_next):
    if req.url.path=="/auth/logout" and req.method=="POST":
        if (not req.headers.get("content-length","").isdigit() or int(req.headers["content-length"])>16384
                or "transfer-encoding" in req.headers or req.headers.get("content-type","").split(";")[0]!="application/x-www-form-urlencoded"):
            return JSONResponse({"detail":"Неверный запрос выхода"},400)
        return await call_next(req)
    if req.method not in ("GET", "HEAD"):
        headers = req.headers
        try:
            origin = headers.get("origin")
            valid = not origin or (
                urlsplit(origin).netloc.lower() == headers["host"].lower()
                and urlsplit(origin).scheme == ("https" if s.SECURE else "http")
            )
            size = int(headers["content-length"])
        except (KeyError, ValueError):
            valid = False
        if (
            not valid
            or headers.get("x-mango") != "1"
            or "transfer-encoding" in headers
            or headers.get("sec-fetch-site") == "cross-site"
        ):
            return JSONResponse({"detail": "Запрос отклонён"}, 403)
        if not 0 <= size <= (4194304 if req.url.path == "/api/import" else 1048576):
            return JSONResponse({"detail": "Слишком большой запрос"}, 413)
    if req.method not in ("GET","HEAD") and req.headers.get("X-Mango-UI", "" if "sec-fetch-site" in req.headers else "2")!="2":
        return JSONResponse({"detail":"Обновите версию интерфейса перед отправкой."},409,
                            headers={"X-Mango-UI":"2","Cache-Control":"no-store"})
    started=time.monotonic()
    resp = await call_next(req)
    if resp.headers.get("X-Mango-Busy") is None and req.url.path.startswith("/api/") and (resp.status_code>=400 or req.method!="GET"):
        route=getattr(req.scope.get("route"),"path","unknown")
        try:
            code=await run_in_threadpool(operations.incident,req.method+" "+route,resp.status_code,(time.monotonic()-started)*1000)
            if code:
                resp.headers["X-Mango-Incident"]=code
        except sqlite3.Error:
            logging.warning("Недоступен журнал диагностики")
    return resp


@app.middleware("http")
async def security_headers(req, call_next):
    resp=await call_next(req)
    if resp.status_code==503:
        resp.headers.setdefault("Retry-After","30")
    resp.headers["X-Mango-UI"]="2"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; style-src 'self'; connect-src 'self'"
    )
    return resp


@app.exception_handler(sqlite3.OperationalError)
async def storage_problem(req, exc):
    if s.read_only():
        return JSONResponse({"detail":"Запись отключена. Проверьте том и свободное место."},503,
                            headers={"X-Mango-Busy":"1"})
    if s.busy(exc):
        return JSONResponse({"detail":"База занята. Сохраните правку в редакторе и повторите запрос."},503,
                            headers={"X-Mango-Busy":"1","Retry-After":"1"})
    raise exc


@app.exception_handler(ValueError)
async def rejected(req, exc):
    return JSONResponse(
        {"detail": str(exc) if type(exc) is ValueError else "Некорректные данные"}, 400
    )


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return JSONResponse({"detail": "Проверьте длину и формат полей"}, 422)


@app.get("/")
def index():
    return FileResponse(BASE / "index.html")


@app.get("/sw.js")
def sw():
    return FileResponse(BASE / "public/sw.js", media_type="application/javascript")


@app.get("/health")
def health():
    with s.db() as c:
        c.execute("SELECT 1 FROM projects LIMIT 1")
    return dict(status="ok", version="0.1.0")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    name: str = Field(max_length=40)
    password: str = Field(max_length=128)


@app.post("/api/login")
def login(req: Request, d: Login, res: Response):
    raw = s.login(d.name.lower().strip(), d.password, req.client.host)
    s.cookie(res, raw)
    return {"ok": True}


@app.post("/api/logout")
def logout(req: Request, res: Response):
    with s.db(True) as c:
        c.execute(
            "DELETE FROM sessions WHERE hash=?",
            (s.digest(req.cookies.get(s.COOKIE, "")),),
        )
    res.delete_cookie(s.COOKIE, secure=s.SECURE)
    return {"ok": True}


@app.get("/api/sessions")
def sessions(req: Request):
    with s.db() as c:
        user=s.user(c,req)
        current=s.digest(req.cookies.get(s.COOKIE,""))
        return [dict(ref=s.digest(token),until=expiry,current=token==current)
                for token,expiry in c.execute("SELECT hash,expires FROM sessions WHERE name=? AND expires>? ORDER BY expires DESC",(user,s.now()))]


@app.post("/api/sessions/{ref}/close")
def close_session(req:Request,ref:str):
    with s.db(True) as c:
        user=s.user(c,req)
        for (token,) in c.execute("SELECT hash FROM sessions WHERE name=?",(user,)):
            if s.digest(token)==ref:
                c.execute("DELETE FROM sessions WHERE hash=?",(token,))
                return {"ok":True}
    s.error("Сеанс уже закрыт",404)


@app.get("/api/availability")
def readiness(req:Request):
    with s.db() as c:
        name=s.user(c,req)
        _,online=assist.providers(c,name)
        message=c.execute("SELECT text,until FROM bulletin WHERE until>?",(s.now(),)).fetchone()
        tools=json.loads(c.execute("SELECT providers FROM worker WHERE id=1").fetchone()[0]).get("tools",{}) if online else {}
        return dict(editor=not s.read_only(),readOnly=s.read_only(),local=True,terminal=online,verified=tools.get("verified"),
                    site=os.getenv("WORKSPACE_LABEL","Mango Workspace")[:64],
                    bulletin=dict(message) if message else None)



def rows(c, sql, *args):
    return [dict(r) for r in c.execute(sql, args)]


@app.get("/api/me")
def me(req: Request):
    with s.db() as c:
        name = s.user(c, req)
        projects = rows(
            c,
            """SELECT p.*,CASE WHEN p.owner=? THEN 'owner' ELSE m.role END role FROM projects p LEFT JOIN members m ON p.id=m.project AND m.name=? WHERE p.owner=? OR m.name IS NOT NULL ORDER BY updated DESC,p.rowid DESC""",
            name,
            name,
            name,
        )
        projects=[item for item in projects if s.member_active(c,item["id"],name)]
        for item in projects:
            saved=c.execute("SELECT pin FROM personal WHERE project=? AND name=?",(item["id"],name)).fetchone()
            item["pin"]=bool(saved and saved[0])
            item["archived"]=bool(s.policy(c,item["id"]).get("archived"))
            item["snapshot"]=bool(s.permissions(c,item["id"],name).get("snapshot"))
        projects.sort(key=lambda item:(item["archived"],not item["pin"]))
        providers, online = assist.providers(c, name)
        return dict(
            uiVersion=2,
            runtimeTools=json.loads(c.execute("SELECT providers FROM worker WHERE id=1").fetchone()[0]).get("tools",{}) if online else {},
            cloudLimit=int(os.getenv("DAILY_CLOUD_TASKS", "10")),
            user=name,
            site=os.getenv("OLLAMA_LOCATION","Расположение не указано"),
            retention={k:os.getenv(k.upper()+"_RETENTION","Срок хранения неизвестен")+" · проверено "+os.getenv(k.upper()+"_REVIEWED","дата неизвестна") for k in providers},
            projects=projects,
            providers=providers,
            recipients={k: assist.recipient(k) for k in providers if k != "local"},
            online=online,
            names=assist.NAMES,
            plugins=assist.PLUGINS,
            limit=int(os.getenv("DAILY_TASKS", "100")),
        )


class New(Input):
    title: str = Field(min_length=1, max_length=64)
    template: Literal["python", "blank"] = "python"


class Github(New):
    repo: str = Field(max_length=150)
    branch: str = Field(default="main", max_length=65)


@app.post("/api/projects")
def new(req: Request, d: New):
    with s.db(True) as c:
        return s.create(
            c,
            s.user(c, req),
            d.title,
            files.SAMPLE
            if d.template == "python"
            else {"README.md": "# " + d.title + "\n"},
            "template",
        )


@app.post("/api/import")
async def upload(req: Request, title: str):
    with s.db() as c:
        s.user(c, req)
    if len(title) > 64:
        s.error("Слишком длинное название")
    data = await run_in_threadpool(files.unpack, await req.body())
    with s.db(True) as c:
        return s.create(c, s.user(c, req), title, data, "zip")


@app.post("/api/github")
def github(req: Request, d: Github):
    with s.db() as c:
        s.user(c, req)
    data = files.github(d.repo, d.branch)
    with s.db(True) as c:
        return s.create(
            c, s.user(c, req), d.title, data, "github:" + d.repo + "@" + d.branch
        )


P = "/api/projects/{pid}"
review_room.register(app, P)


@app.get(P)
def project(req: Request, pid: str):
    with s.db() as c:
        user = s.user(c, req)
        p = s.role(c,user,pid,"snapshot")
        rights=s.permissions(c,pid,user)
        if rights.get("snapshot"):
            return dict(**dict(p),files=s.read(c,pid,p["rev"]),rights=rights,versions=[],members=[],events=[],usage=[],policy={})
        start = s.now() // 86400 * 86400
        data = s.read(c, pid, p["rev"])
        config = s.policy(c,pid)
        return dict(
            **dict(p),rights=rights,policy=config,
            personal=dict(c.execute("SELECT note,pin FROM personal WHERE project=? AND name=?",(pid,user)).fetchone() or {}),
            byProject=rows(c, """SELECT u.project,p.title,count(*) requests FROM usage u LEFT JOIN projects p ON p.id=u.project AND p.owner=u.owner
                         WHERE u.owner=? AND u.ts>=? GROUP BY u.project""",user,start) if p["role"]=="owner" else [],
            files=data,
            local_only=[key for key in data if assist.restricted(key, config)],
            versions=rows(
                c,
                "SELECT v.rev,v.ts,v.author,v.note,m.label FROM versions v LEFT JOIN marks m ON m.project=v.project AND m.rev=v.rev WHERE v.project=? ORDER BY v.rev DESC",
                pid,
            ),
            members=[dict(m,absent=s.absent_until(c,m["name"]),rights=s.permissions(c,pid,m["name"]) if p["role"]=="owner" else {}) for m in rows(c,"SELECT name,role FROM members WHERE project=?",pid)],
            events=rows(
                c,
                "SELECT ts,author,note FROM events WHERE project=? ORDER BY id DESC LIMIT 60",
                pid,
            ),
            cloudToday=assist.cloud_usage(c, p["owner"], start)
            if p["role"] == "owner"
            else None,
            usage=rows(
                c,
                "SELECT provider,model,count(*) requests,sum(input) input,sum(output) output,sum(cost) cost,count(cost) priced FROM usage WHERE project=? AND ts>=? GROUP BY provider,model",
                pid,
                start,
            ),
            today=c.execute(
                "SELECT count(*) FROM usage WHERE owner=? AND ts>=?",
                (p["owner"], start),
            ).fetchone()[0]
            if p["role"] == "owner"
            else None,
        )


@app.get(P + "/export")
def export(req: Request, pid: str, rev:int | None=Query(None,gt=0,lt=2**31), paths:list[str] | None=Query(None)):
    with s.db(operation="export") as c:
        user=s.user(c,req)
        head=s.role(c,user,pid)["rev"]
        rev=rev or head
        if not s.permissions(c,pid,user).get("archive",True):
            s.error("Выгрузка архива отключена",403)
        data = s.read(c, pid, rev)
        if paths is not None:
            if not set(paths)<=data.keys():
                s.error("Нет выбранного файла",404)
            data={k:data[k] for k in paths}
    archive=files.pack(data)
    receipt=s.token()
    with s.db(True) as c:
        active=s.user(c,req)
        s.role(c,active,pid)
        if active!=user or not s.permissions(c,pid,user).get("archive",True):
            s.error("Выгрузка архива отключена",403)
        c.execute("INSERT INTO issued_exports VALUES(?,?,?,?)",(receipt,pid,rev,s.now()))
    return Response(
        archive,
        media_type="application/zip",
        headers={
            "X-Mango-Export": receipt,
            "Content-Disposition": f'attachment; filename="mango-{pid[:8]}-v{rev}.zip"'
        },
    )


@app.get(P + "/versions/{rev}")
def version(req: Request, pid: str, rev: int):
    with s.db() as c:
        s.role(c, s.user(c, req), pid)
        return dict(files=s.read(c, pid, rev))


class Edit(Input):
    rev: int = Field(gt=0, lt=2**31)


class Change(Edit):
    note:str=Field(default="",max_length=250)
    job:str|None=None
    createOnly:bool=False
    path: str = Field(min_length=1, max_length=240)
    text: str | None = None


@app.put(P + "/files")
def change(req: Request, pid: str, d: Change):
    with s.db(True) as c:
        user = s.user(c, req)
        s.role(c, user, pid, "edit", d.rev)
        data = s.read(c, pid, d.rev)
        files.path(d.path)
        s.editable(c,pid,user,[d.path])
        files.check_secrets(d.note)
        if d.createOnly and d.path in data:
            s.error("Файл уже существует",409)
        suffix = proposal_source(c,pid,user,d.job,d.rev) if d.job else ""
        if d.note:
            suffix+=" · "+d.note
        if d.text is None:
            if d.path not in data:
                s.error("Файл не найден", 404)
            del data[d.path]
        elif data.get(d.path) == d.text:
            return dict(rev=d.rev)
        else:
            data[d.path] = d.text
        return dict(
            rev=s.save(
                c,
                pid,
                user,
                d.rev,
                data,
                ("Удалён " if d.text is None else "Сохранён ") + d.path + suffix,
            )
        )


class Restore(Edit):
    path:str|None=None
    target: int = Field(gt=0, lt=2**31)


@app.post(P + "/restore")
def restore(req: Request, pid: str, d: Restore):
    with s.db(True) as c:
        user = s.user(c, req)
        s.role(c, user, pid, "owner", d.rev)
        source=s.read(c,pid,d.target)
        if d.path:
            if d.path not in source:
                s.error("Файл отсутствует",404)
            source={**s.read(c,pid,d.rev),d.path:source[d.path]}
        return dict(
            rev=s.save(
                c,
                pid,
                user,
                d.rev,
                source,
                f"Возврат к версии {d.target}" + (" · "+d.path if d.path else ""),
            )
        )


class Delete(Edit):
    title: str


@app.post(P + "/delete")
def delete(req: Request, pid: str, d: Delete):
    with s.db(True) as c:
        p = s.role(c, s.user(c, req), pid, "owner", d.rev)
        if d.title != p["title"]:
            s.error("Название не совпадает")
        c.execute("DELETE FROM projects WHERE id=?", (pid,))
        c.execute("UPDATE usage SET project=NULL WHERE project=?", (pid,))
    return {"ok": True}


class Member(Input):
    name: str = Field(min_length=2, max_length=40)
    role: Literal["read", "edit", "remove"]
    shell: bool = True
    ollama: bool = True
    folder: str = Field(default="", max_length=240)
    archive: bool = True
    snapshot: bool = False
    tools: bool = False
    future: bool = False
    until: int | None = Field(default=None,ge=1,le=2**40)
    reason: str = Field(default="",max_length=120)
    limit: int | None = Field(default=None,ge=0,le=1000000)


def revoke(c,pid,name):
    c.execute("DELETE FROM proposals WHERE project=? AND author=?",(pid,name))
    c.execute("DELETE FROM delegates WHERE project=? AND replacement=?",(pid,name))
    c.execute("DELETE FROM reviews WHERE project=? AND reviewer=?",(pid,name))
    c.execute("DELETE FROM presentations WHERE project=? AND speaker=?",(pid,name))
    c.execute("INSERT OR IGNORE INTO former_members SELECT project,name FROM members WHERE project=? AND name=?",(pid,name))
    c.execute("DELETE FROM members WHERE project=? AND name=?", (pid,name))
    c.execute(
        "UPDATE jobs SET status='cancelled',answer='',lease=NULL WHERE project=? AND author=? AND status IN ('running','queued')",
        (pid, name),
    )


@app.post(P + "/members")
def members(req: Request, pid: str, d: Member):
    with s.db(True) as c:
        user = s.user(c, req)
        s.role(c, user, pid, "owner")
        if user==d.name or not c.execute("SELECT 1 FROM users WHERE name=?", (d.name,)).fetchone():
            s.error("Укажите другого зарегистрированного участника")
        if d.snapshot and d.role!="read":
            s.error("Текущий снимок доступен только для чтения")
        if d.folder:
            files.path(d.folder)
            files.check_secrets(d.folder)
        if d.until is not None and d.until<=s.now() and d.role!="remove":
            s.error("Укажите будущий срок доступа")
        files.check_secrets(d.reason)
        current=c.execute("SELECT role FROM members WHERE project=? AND name=?",(pid,d.name)).fetchone()
        prior=s.permissions(c,pid,d.name)
        active=current and (prior.get("until") or 2**63)>s.now()
        rules=d.model_dump(exclude={"role","name"})
        returning=current or c.execute("SELECT 1 FROM former_members WHERE project=? AND name=?",(pid,d.name)).fetchone()
        if returning:
            for key in ("shell","ollama"):
                if key not in d.model_fields_set:
                    rules[key]=bool(active and prior.get(key,False))
        if d.future:
            series=c.execute("SELECT value FROM task_counter WHERE id=1").fetchone()[0]
            rules["since"]=prior.get("since",series) if active else series
        rules["reviewAfter"]=s.now()+90*86400
        # A routine confirmation must not discard active reviews or cancel jobs.
        renewal=(active and current["role"]==d.role and
                 all(prior.get(k)==v for k,v in rules.items() if k not in ("reviewAfter","reason","until")))
        if renewal:
            c.execute("UPDATE permissions SET config=? WHERE project=? AND name=?",(json.dumps(rules),pid,d.name))
        else:
            revoke(c,pid,d.name)
            if d.role != "remove":
                c.execute("INSERT INTO members VALUES(?,?,?)", (pid, d.name, d.role))
                c.execute("INSERT INTO permissions VALUES(?,?,?)",(pid,d.name,json.dumps(rules)))
        s.audit(c, pid, user, f"Доступ · {d.name} · {d.role}"+(" · "+d.reason if d.reason else ""))
    return {"ok": True}


@app.post(P + "/leave")
def leave(req: Request,pid:str):
    with s.db(True) as c:
        user=s.user(c,req)
        p=s.role(c,user,pid,"snapshot")
        if p["role"]=="owner":
            s.error("Владелец не может выйти из проекта",403)
        revoke(c,pid,user)
        s.audit(c,pid,user,"Выход из проекта")
    return {"ok":True}


class Policy(Input):
    previous_blocked: list[str] | None = Field(default=None, max_length=100)
    days:int = Field(default=0, ge=0, le=3650)
    blocked:list[str] = Field(default_factory=list,max_length=100)
    cloud:bool=True
    runtime:Literal["","runsc","kata","kata-runtime"]=""
    scripts:dict[str,str]=Field(default_factory=dict,max_length=20)
    reserve:int = Field(default=0,ge=0,le=1000000)


@app.post(P+"/policy")
def policy(req:Request,pid:str,d:Policy):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid,"owner")
        for name in d.blocked:
            files.path(name)
            files.check_secrets(name)
        for key,cmd in d.scripts.items():
            if not key.strip() or len(key)>60 or not cmd.strip() or len(cmd)>4000:
                s.error("Проверьте название и текст сценария")
            files.check_secrets(key)
            files.check_secrets(cmd)
        config=s.policy(c,pid)
        if ("blocked" in d.model_fields_set and config.get("blocked")
                and not set(config["blocked"]).issubset(d.blocked)
                and d.previous_blocked != config["blocked"]):
            s.error("Список закрытых путей изменился. Откройте настройки заново.",409)
        if {"scripts","runtime"} & d.model_fields_set:
            c.execute("""UPDATE jobs SET status='cancelled',answer='Изменены настройки терминала',lease=NULL
                WHERE project=? AND provider='shell' AND status IN ('queued','running')""",(pid,))
        config.update(d.model_dump(exclude_unset=True,exclude={"previous_blocked"}))
        c.execute("INSERT OR REPLACE INTO policies VALUES(?,?)",(pid,json.dumps(config)))
        c.execute("""UPDATE jobs SET status='cancelled',answer='Изменены правила обработки',lease=NULL
            WHERE project=? AND provider NOT IN ('local','shell') AND status IN ('queued','running')""",(pid,))
        assist.expire(c)
        s.audit(c,pid,user,"Правила обработки обновлены")
    return {"ok":True}


class Plugin(Input):
    key: str
    enabled: bool


@app.post(P + "/plugins")
def plugin(req: Request, pid: str, d: Plugin):
    with s.db(True) as c:
        user = s.user(c, req)
        p = s.role(c, user, pid, "edit")
        if p["role"]!="owner" and not s.permissions(c,pid,user).get("tools"):
            s.error("Нет прав на настройку",403)
        if d.key not in assist.PLUGINS:
            s.error("Нет расширения")
        keys = set(json.loads(p["tools"]))
        (keys.add if d.enabled else keys.discard)(d.key)
        c.execute(
            "UPDATE projects SET tools=? WHERE id=?", (json.dumps(sorted(keys)), pid)
        )
        s.audit(
            c,
            pid,
            user,
            ("Включено · " if d.enabled else "Выключено · ") + assist.PLUGINS[d.key],
        )
    return {"ok": True}


class Tool(Edit):
    key: str
    path: str


@app.post(P + "/tool")
def tool(req: Request, pid: str, d: Tool):
    with s.db() as c:
        p = s.role(c, s.user(c, req), pid, "read", d.rev)
        data = s.read(c, pid, d.rev)
        if d.key not in json.loads(p["tools"]) or d.path not in data:
            s.error("Недоступно", 403)
    a, b = assist.tool(d.key, d.path, data[d.path])
    # Work runs outside the transaction. Reopen the current access view before
    # returning derived text, which can include verbatim excerpts.
    with s.db() as c:
        p = s.role(c, s.user(c, req), pid, "read", d.rev)
        if d.key not in json.loads(p["tools"]):
            s.error("Недоступно", 403)
    return dict(answer=a, proposal=b)


@app.get(P + "/ai-activity")
def ai_activity(req: Request, pid: str):
    with s.db(True) as c:
        user = s.user(c, req)
        s.role(c, user, pid)
        assist.expire(c)
        since = s.permissions(c, pid, user).get("since", 0)
        return rows(
            c,
            """SELECT j.id,j.provider,j.model,j.status,j.created FROM jobs j
                LEFT JOIN extras e ON e.job=j.id WHERE j.project=? AND j.kind='chat'
                AND j.rowid>? AND (j.author=? OR coalesce(e.visibility,'team')='team')
                ORDER BY j.rowid DESC LIMIT 40""",pid,since,user
        )


@app.get(P + "/jobs")
def jobs(req: Request, pid: str, known: str = ""):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid)
        assist.expire(c)
        since=s.permissions(c,pid,user).get("since",0)
        query=""" FROM jobs j LEFT JOIN extras e ON e.job=j.id
                 WHERE j.project=? AND j.rowid>? AND (j.author=? OR coalesce(e.visibility,'team')='team')
                 ORDER BY j.rowid DESC LIMIT 40"""
        args=(pid,since,user)
        if known and not known.endswith(".queued"):
            head=c.execute("SELECT id,status"+query,args).fetchone()
            if known == (head["id"] + "." + head["status"] if head else "empty"):
                return None
        result=rows(c,"""SELECT j.id,j.rev,j.path,j.kind,j.prompt,j.provider,j.model,j.status,j.answer,j.author,
                j.created,j.updated,(SELECT value FROM job_metrics WHERE job_metrics.id=j.id) AS metrics,e.details,e.visibility,CASE WHEN j.status='queued' THEN
                (SELECT count(*) FROM jobs q WHERE q.status='queued' AND q.rowid<j.rowid) END ahead"""+query,*args)
        for job in result:
            job["details"]=json.loads(job["details"] or "{}")
            if any(files.SECRET.search(job[k]) for k in ("prompt","answer","path")):
                job.update(prompt="",answer="Содержимое скрыто. Обнаружен возможный ключ.",path="",details={})
        return result


@app.post(P + "/jobs/{jid}/erase")
def erase(req:Request,pid:str,jid:str):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid)
        if not c.execute("""DELETE FROM jobs WHERE project=? AND id=? AND author=? AND kind='chat'
            AND status NOT IN ('queued','running')""",(pid,jid,user)).rowcount:
            s.error("Доступно автору завершённого диалога",403)
        s.audit(c,pid,user,"Диалог удалён")
    return {"ok":True}


@app.post(P + "/jobs/{jid}/cancel")
def cancel(req: Request, pid: str, jid: str):
    with s.db(True) as c:
        user = s.user(c, req)
        p = s.role(c, user, pid, "edit")
        if not c.execute(
            "UPDATE jobs SET status='cancelled',answer=CASE WHEN status='queued' THEN 'Отменено до передачи исполнителю' ELSE 'Отменено участником' END,lease=NULL WHERE project=? AND id=? AND (author=? OR ?=1) AND status IN ('queued','running')",
            (pid, jid, user, int(p["role"] == "owner")),
        ).rowcount:
            s.error("Уже завершено или нет доступа", 409)
        s.audit(c, pid, user, "Задание отменено")
    return {"ok": True}


@app.get(P + "/model-status")
def model_status(req: Request, pid: str):
    with s.db() as c:
        s.role(c, s.user(c, req), pid)
    from model_status import status
    return status()


class Task(Edit):
    path: str = Field(max_length=240)
    question: str = Field(min_length=1, max_length=4000)
    provider: str = Field(default="local", max_length=20)
    confirm: bool = Field(default=False, strict=True)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    recipient: str | None = Field(default=None, min_length=1, max_length=512)
    mask_contacts: bool | None = Field(default=None, strict=True)
    preview_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    requestId: str | None = Field(default=None,pattern=r"^[a-zA-Z0-9_-]{16,80}$")
    visibility: Literal["team","private","once"]="team"
    paths: list[str] | None = Field(default=None,max_length=300)
    start:int | None = Field(default=None,gt=0,le=262145)
    end:int | None = Field(default=None,gt=0,le=262145)
    base:int | None = Field(default=None,gt=0,lt=2**31)
    context:int = Field(default=3,ge=0,le=10)
    signatures:bool=False
    alias:bool=False
    names:list[str]=Field(default_factory=list,max_length=20)
    mask:bool=False
    hints:bool=False
    language:Literal["ru","en"]="ru"
    output:int=Field(default=768,ge=1,le=4096)
    tz:Literal["UTC0","MSK-3","EST5"]="UTC0"
    stdin:str=Field(default="",max_length=8192)
    omit:list[list[int]]=Field(default_factory=list,max_length=80)
    reveal:list[list[int]]=Field(default_factory=list,max_length=80)
    previewHash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def network_request(c, user, p, d, model):
    if assist.restricted(d.path, s.policy(c, p["id"])):
        s.error("Конфиденциальный файл. Выберите локальный анализ.", 403)
    if not d.recipient or d.model != model or d.recipient != assist.recipient(d.provider):
        s.error("Проверьте получателя и модель. Подтвердите передачу заново.", 409)
    data = s.read(c, p["id"], d.rev)
    if assist.question_overlap(d.question, data, s.policy(c, p["id"])):
        s.error("Вопрос содержит фрагмент закрытого файла. Удалите его или выберите локальный анализ.", 403)
    body = data.get(d.path)
    if body is None:
        s.error("Файл отсутствует", 404)
    if len(body) > 30000:
        s.error("Выберите файл до 30 000 символов")
    for field in (d.path, body, d.question):
        files.check_secrets(field)
    return body, assist.transfer_preview(user, p["id"], d, body)


@app.post(P + "/ask-preview")
def ask_preview(req: Request, pid: str, d: Task):
    # Read-only. No job, reservation, worker call or model request on preview.
    with s.db() as c:
        user = s.user(c, req)
        p = s.role(c, user, pid, "edit", d.rev)
        if d.provider in assist.CLOUD and (p["role"] != "owner" or not s.policy(c, pid).get("cloud", True)):
            s.error("Облачные запросы доступны только владельцу", 403)
        if d.provider == "ollama" and not s.permissions(c, pid, user).get("ollama", True):
            s.error("Нет доступа к профилю", 403)
        providers, _ = assist.providers(c, user)
        if d.provider not in (*assist.CLOUD, "ollama") or d.provider not in providers:
            s.error("Провайдер не настроен", 503)
        _, preview = network_request(c, user, p, d, providers[d.provider])
        return preview


def prepare(c,p,user,d,preview=False):
    pid=p["id"]
    providers, online = assist.providers(c, user)
    rights=s.permissions(c,pid,user)
    config=s.policy(c,pid)
    if any(len(r)!=3 for r in d.omit) or any(len(r)!=2 for r in d.reveal):
        s.error("Ожидаются номер вложения и диапазон либо номер даты")
    if any(not n.strip() or len(n)>100 for n in d.names):
        s.error("Проверьте имена для замены")
    if d.visibility=="once" and d.provider!="ollama" or d.provider=="shell" and d.visibility!="team":
        s.error("Режим истории недоступен")
    if d.provider in assist.CLOUD and (p["role"] != "owner" or not config.get("cloud",True)):
        s.error("Облачные запросы отключены",403)
    if d.provider in ("shell","ollama") and not rights.get(d.provider,True):
        s.error("Нет доступа к профилю",403)
    if d.provider == "shell":
        if not online:
            s.error("Исполнитель отключён",503)
        if not d.confirm:
            s.error("Подтвердите запуск команды",403)
        scripts=config.get("scripts",{})
        if scripts and d.question not in scripts:
            s.error("Разрешены только утверждённые проверки",403)
        runtime=config.get("runtime")
        if runtime:
            worker=c.execute("SELECT providers FROM worker WHERE id=1").fetchone()
            if not worker or json.loads(worker[0]).get("runtime")!=runtime:
                s.error("Требуемая среда выполнения недоступна",503)
        model="sandbox"
    else:
        if d.provider not in providers:
            s.error("Провайдер не настроен",503)
        model=providers[d.provider]
        if d.provider!="local":
            if not d.confirm and not preview:
                s.error("Подтвердите передачу вложений",403)
            if assist.restricted(d.path, config):
                s.error("Для этого файла доступен только локальный анализ",403)
            if d.model != model or not d.recipient or d.recipient != assist.recipient(d.provider):
                s.error("Проверьте получателя и модель. Подтвердите передачу заново.",409)
    data=s.read(c,pid,d.rev)
    if d.path not in data:
        s.error("Файл отсутствует",404)
    files.check_secrets(d.path)
    files.check_secrets(d.question)
    files.check_secrets(d.stdin)
    result={"question":d.question,"payload":None}
    if d.provider=="shell":
        if d.paths is not None and any(k not in data for k in d.paths):
            s.error("Файл отсутствует",404)
        result["payload"]={"paths":d.paths,"stdin":d.stdin,"tz":d.tz}
    elif d.provider!="local":
        if assist.question_overlap(d.question, data, config):
            s.error("Вопрос содержит фрагмент закрытого файла. Удалите его или выберите локальный анализ.", 403)
        advanced = (preview or d.omit or d.reveal or d.previewHash is not None or d.paths is not None or
                    d.start or d.end or d.base or d.signatures or d.alias or d.names or
                    d.mask or d.hints or d.language != "ru")
        if advanced:
            if d.mask_contacts is not None or d.preview_digest is not None:
                s.error("Обновите состав запроса и подтвердите передачу заново.",409)
            previous=s.read(c,pid,d.base) if d.base else None
            result=assist.compose(d,data,previous,config)
            selected = [d.path] if d.paths is None else d.paths
            binding = d.model_dump(exclude={"confirm","requestId","previewHash"})
            sources = [[s.digest(data[path]), s.digest(previous.get(path, "")) if previous else None]
                       for path in selected]
            result["hash"]=s.digest(json.dumps([user, pid, binding, sources, result["payload"]], sort_keys=True))
            if not preview and result["hash"] != d.previewHash:
                s.error("Изменился запрос. Откройте просмотр заново",409)
        elif len(data[d.path]) > 30000:
            s.error("Выберите файл до 30 000 символов")
        else:
            files.check_secrets(data[d.path])
    return model,data[d.path],result


@app.post(P+"/preview")
def preview(req:Request,pid:str,d:Task):
    with s.db() as c:
        user=s.user(c,req)
        p=s.role(c,user,pid,"edit",d.rev)
        return prepare(c,p,user,d,True)[2]


@app.post(P + "/ask")
def ask(req: Request, pid: str, d: Task):
    with s.db(True) as c:
        user = s.user(c, req)
        p = s.role(c, user, pid, "edit", d.rev)
        if d.requestId:
            old=c.execute("""SELECT j.id,j.status FROM requests r LEFT JOIN jobs j ON j.id=r.job
                          WHERE r.project=? AND r.author=? AND r.token=?""",(pid,user,d.requestId)).fetchone()
            if old:
                if old["id"] is None:
                    s.error("Повторный запрос. Задание уже удалено",409)
                return dict(old)
        if d.requestId and d.requestId.startswith("handoff_"):
            s.role(c,user,pid,"owner",d.rev)
            entries=pending_handoffs(c,pid,d.rev)
            row=next((x for x in entries if "handoff_"+x["proof"]==d.requestId),None)
            if not row or Task.model_validate_json(row["task"]).model_copy(update={
                "previewHash":d.previewHash,"confirm":True,"requestId":d.requestId}) != d:
                s.error("Заявка отозвана, истекла или заменена",409)
            s.role(c,row["author"],pid,"edit",d.rev)
            c.execute("DELETE FROM proposals WHERE project=? AND author=?",(pid,row["author"]))
        model,body,prepared=prepare(c,p,user,d)
        outbound = None
        packet = None
        if d.provider not in ("local", "shell"):
            if prepared["payload"] is not None:
                packet = dict(paths=d.paths if d.paths is not None else [d.path],
                              payload=prepared["payload"], mask=d.mask)
                outbound = (d.path, body, prepared["question"])
            else:
                preview = assist.transfer_preview(user, pid, d, body)
                if d.mask_contacts is None:
                    if preview["changed"] or d.preview_digest is not None:
                        s.error("Обновите страницу и проверьте контактные данные.", 409)
                elif d.preview_digest != preview["masked_digest" if d.mask_contacts else "original_digest"]:
                    s.error("Предпросмотр устарел. Проверьте запрос заново.", 409)
                outbound = privacy.transmitted(d.path, body, d.question, d.mask_contacts)
                prepared["question"] = outbound[2]
                transfer_guard.limit(d.provider,assist.prompt(*outbound),d.output)
        job = assist.enqueue(c,p,user,"shell" if d.provider=="shell" else "chat",d.provider,d.path,
                             "" if d.visibility=="once" else prepared["question"],model)
        if d.provider in assist.CLOUD:
            digest = (assist.bundle_approval(job, packet, s.read(c, pid, d.rev))
                      if packet else assist.approval(job, body, d.mask_contacts))
            c.execute("INSERT INTO job_approvals(id,digest) VALUES(?,?)", (job["id"], digest))
        pending = prepared["payload"] if d.provider == "shell" else packet
        c.execute("INSERT INTO extras(job,visibility,pending) VALUES(?,?,?)",(
            job["id"],d.visibility,json.dumps(pending) if job["status"]=="queued" and pending else None))
        if d.requestId:
            c.execute("INSERT INTO requests VALUES(?,?,?,?)",(pid,user,d.requestId,job["id"]))
    if job["status"] == "queued":
        return {"id": job["id"], "status": "queued"}
    try:
        result = (
            (assist.local(d.path, body, d.question), None, None, 0)
            if d.provider == "local"
            else assist.ollama(model, *outbound, d.recipient, d.output, prepared["payload"])
        )
        with s.db(True) as c:
            s.role(c, s.user(c, req), pid, "edit", d.rev)
            assist.expire(c)
            direct=assist.record(c, job, result)
            r = c.execute(
                "SELECT id,status,answer FROM jobs WHERE id=? AND project=? AND author=? AND rev=?",
                (job["id"], pid, user, d.rev),
            ).fetchone()
            if not r:
                s.error("Задача закрыта", 409)
            return dict(r,answer=direct) if direct and d.visibility=="once" else dict(r)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        with s.db(True) as c:
            c.execute(
                "UPDATE jobs SET status='failed',answer='Модель недоступна или вернула некорректный ответ' WHERE id=? AND status='running'",
                (job["id"],),
            )
        s.error("Не удалось получить ответ модели", 502)


class Compare(Edit):
    base:int|None=Field(default=None,gt=0,lt=2**31)
    path: str | None = None
    text: str | None = None
    target: int | None = Field(default=None, gt=0, lt=2**31)


@app.post(P + "/compare")
def compare(req: Request, pid: str, d: Compare):
    import difflib

    with s.db() as c:
        s.role(c, s.user(c, req), pid, "read", d.rev)
        before = s.read(c, pid, d.base or d.rev)
        if d.target is not None:
            after = s.read(c, pid, d.target)
        else:
            if not d.path:
                s.error("Укажите файл")
            after = before.copy()
            if d.text is None:
                after.pop(d.path, None)
            else:
                after[d.path] = d.text
            files.validate(after)
    lines = []
    for k in sorted(set(before) | set(after)):
        if before.get(k) == after.get(k):
            continue
        a = before.get(k, "")
        b = after.get(k, "")
        if len(a) + len(b) > 80000 or a.count("\n") + b.count("\n") > 5000:
            lines.append(
                f"{k} · полный файл доступен в редакторе ({len(a)} → {len(b)} символов)"
            )
            continue
        delta = list(
            difflib.unified_diff(
                a.splitlines(keepends=True),
                b.splitlines(keepends=True),
                "a/" + k,
                "b/" + k,
                n=3,
            )
        )
        lines.extend([line.rstrip("\n") for line in delta] or [k + " · пустой файл"])
        if len(lines) > 800:
            break
    with s.db() as c:
        s.role(c, s.user(c, req), pid, "read", d.rev)
    return {
        "added": len(after.keys()-before.keys()),
        "removed": len(before.keys()-after.keys()),
        "changed": sum(before[key]!=after[key] for key in before.keys() & after.keys()),
        "diff": "\n".join(lines[:800])[:80000],
        "partial": len(lines) > 800
        or sum(map(len, lines)) > 79000
        or any("полный файл доступен" in line for line in lines),
    }


class InspectionData(Edit):
    mode: Literal["data","deps"]
    example: str = Field(default="",max_length=64000)


@app.post(P+"/validate-data")
def validate_data(req:Request,pid:str,d:InspectionData):
    with s.db() as c:
        p=s.role(c,s.user(c,req),pid,"read",d.rev)
        if "review" not in json.loads(p["tools"]):
            s.error("Включите проверку кода",403)
        payload=s.read(c,pid,d.rev) if d.mode=="deps" else d.example
    return dict(lines=assist.analyze(d.mode,payload))


class Checks(Edit):
    hints: bool = False
    target: int | None = Field(default=None, gt=0, lt=2**31)


@app.post(P + "/checks")
def checks(req: Request, pid: str, d: Checks):
    with s.db() as c:
        p = s.role(c, s.user(c, req), pid, "read", d.rev)
        if "review" not in json.loads(p["tools"]):
            s.error("Включите проверку кода", 403)
        data = s.read(c,pid,d.rev)
        previous = s.read(c,pid,d.target) if d.target else None
    return dict(issues=assist.analyze("check",data,previous,d.hints))


def proposal_source(c,pid,user,jid,rev):
    job=c.execute("""SELECT j.*,e.visibility,e.details FROM jobs j LEFT JOIN extras e ON j.id=e.job
        WHERE j.project=? AND j.rev=? AND j.id=? AND j.rowid>? AND j.status='done' AND kind='chat'""",
        (pid,rev,jid,s.permissions(c,pid,user).get("since",0))).fetchone()
    if not job or job["visibility"]=="once" or job["visibility"]=="private" and job["author"]!=user:
        s.error("Нет доступа к предложению",403)
    if json.loads(job["details"] or "{}").get("truncated"):
        s.error("Ответ прерван по лимиту",409)
    return " · "+job["model"]+(" · "+jid if job["visibility"] in (None,"team") else "")


class Inspect(Change):
    single:bool=False


@app.post(P+"/inspect")
def inspect_proposal(req:Request,pid:str,d:Inspect):
    with s.db() as c:
        s.role(c,s.user(c,req),pid,"edit",d.rev)
        data=s.read(c,pid,d.rev)
    return assist.analyze("inspect",data.get(d.path,""),d.text or "",d.single,list(data))


class Batch(Edit):
    edits:dict[str,str]=Field(min_length=1,max_length=300)
    createOnly:bool=False
    job:str|None=None


@app.post(P+"/batch")
def batch(req:Request,pid:str,d:Batch):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid,"edit",d.rev)
        data=s.read(c,pid,d.rev)
        s.editable(c,pid,user,d.edits)
        if d.createOnly and data.keys() & d.edits.keys():
            s.error("Файл уже существует",409)
        source=proposal_source(c,pid,user,d.job,d.rev) if d.job else ""
        if data | d.edits == data:
            return dict(rev=d.rev)
        return dict(rev=s.save(c,pid,user,d.rev,data|d.edits,f"Изменено файлов · {len(d.edits)}"+source))


class Move(Edit):
    path:str
    dest:str


@app.post(P+"/move")
def move(req:Request,pid:str,d:Move):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid,"edit",d.rev)
        s.editable(c,pid,user,[d.path,d.dest])
        data=s.read(c,pid,d.rev)
        if d.path not in data or d.dest in data:
            s.error("Исходный файл отсутствует или новый путь уже занят",409)
        data[d.dest]=data.pop(d.path)
        config=s.policy(c,pid)
        if assist.restricted(d.path, config) and not assist.restricted(d.dest, config):
            blocked = config.setdefault("blocked", [])
            if len(blocked) >= 100:
                s.error("Нет места для нового запрета. Объедините закрытые пути в папку.",409)
            blocked.append(d.dest)
        if config.get("start")==d.path:
            config["start"]=d.dest
        c.execute("INSERT OR REPLACE INTO policies VALUES(?,?)",(pid,json.dumps(config)))
        return dict(rev=s.save(c,pid,user,d.rev,data,d.path+" → "+d.dest))


class Settings(Input):
    title:str|None=Field(default=None,max_length=64)
    start:str|None=None
    archived:bool|None=None


@app.post(P+"/settings")
def settings(req:Request,pid:str,d:Settings):
    with s.db(True) as c:
        user=s.user(c,req)
        p=s.role(c,user,pid,"owner")
        config=s.policy(c,pid)
        if d.title is not None:
            if not d.title.strip():
                s.error("Нужно название")
            files.check_secrets(d.title)
            c.execute("UPDATE projects SET title=? WHERE id=?",(d.title.strip(),pid))
        if d.start is not None:
            if d.start not in s.read(c,pid,p["rev"]):
                s.error("Нет стартового файла",404)
            config["start"]=d.start
        if d.archived is not None:
            config["archived"]=d.archived
            if d.archived:
                c.execute("UPDATE jobs SET status='cancelled',lease=NULL,answer='Проект в архиве' WHERE project=? AND status IN ('running','queued')",(pid,))
        c.execute("INSERT OR REPLACE INTO policies VALUES(?,?)",(pid,json.dumps(config)))
        s.audit(c,pid,user,"Обновлены настройки проекта")
    return dict(ok=True)


class Personal(Input):
    pin:bool
    note:str=Field(max_length=500)


@app.post(P+"/personal")
def personal(req:Request,pid:str,d:Personal):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid)
        files.check_secrets(d.note)
        c.execute("INSERT OR REPLACE INTO personal VALUES(?,?,?,?)",(pid,user,d.note,d.pin))
    return dict(ok=True)


class Target(Input):
    target:int=Field(gt=0,lt=2**31)


class Fork(Target):
    title:str=Field(min_length=1,max_length=64)


@app.post(P+"/fork")
def fork(req:Request,pid:str,d:Fork):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid,"owner")
        return s.create(c,user,d.title,s.read(c,pid,d.target),"fork:v"+str(d.target))


class Mark(Target):
    label:str=Field(max_length=64)


@app.post(P+"/mark")
def mark(req:Request,pid:str,d:Mark):
    with s.db(True) as c:
        user=s.user(c,req)
        s.role(c,user,pid,"owner")
        s.read(c,pid,d.target)
        files.check_secrets(d.label)
        c.execute("DELETE FROM marks WHERE project=? AND rev=?",(pid,d.target))
        if d.label.strip():
            if c.execute("SELECT count(*) FROM marks WHERE project=?",(pid,)).fetchone()[0]>=5:
                s.error("Уже закреплены пять версий")
            c.execute("INSERT INTO marks VALUES(?,?,?)",(pid,d.target,d.label))
        s.audit(c,pid,user,f"Обновлена метка версии {d.target}")
    return dict(ok=True)


@app.get(P+"/history")
def history(req:Request,pid:str,path:str):
    with s.db() as c:
        s.role(c,s.user(c,req),pid)
        changed=[]
        last=None
        gaps=[]
        for row in c.execute("SELECT rev FROM versions WHERE project=? ORDER BY rev",(pid,)):
            rev=row[0]
            text=s.read(c,pid,rev).get(path)
            if rev>1 and prev!=rev-1:
                gaps.append(rev)
            elif text!=last:
                changed.append(rev)
            last,prev=text,rev
    return dict(revs=changed[::-1],gaps=gaps)

class Sample(Edit):
    text:str=Field(default="",max_length=65536)
    expected:list[str]=Field(default_factory=list,max_length=40)
    paths:list[str]=Field(default_factory=list,max_length=60)
    blocked:list[str]=Field(default_factory=list,max_length=100)

@app.post(P+"/filter-sample")
def filter_sample(req:Request,pid:str,d:Sample):
    with s.db() as c:
        user=s.user(c,req)
        s.role(c,user,pid,"read",d.rev)
        cfg=s.policy(c,pid)
        old=privacy._PHONE.sub("[телефон]",privacy._MAIL.sub("[email]",d.text))
        new=privacy.masked(d.text)
        decisions=[]
        for prefix in d.blocked:
            files.path(prefix)
        for path in d.paths:
            files.path(path)
            prefix=next((x for x in d.blocked if path==x or path.startswith(x+"/")),None)
            decisions.append(dict(path=path,current=assist.restricted(path,cfg),
                reason="Общее правило сервера" if privacy.local_only(path) else
                       "Правило проекта · "+prefix if prefix else "Путь разрешён"))
        return dict(baseline=old,current=new,paths=decisions,
            missed=[x for x in d.expected if x and x in new],
            previousMissed=[x for x in d.expected if x and x in old])

def pending_handoffs(c,pid,rev):
    items=rows(c,"""SELECT h.author,h.task,h.ts FROM proposals h JOIN members m
        ON h.project=m.project AND m.name=h.author AND m.role='edit'
        WHERE h.project=? AND h.rev=? AND h.ts>?""",pid,rev,s.now()-86400)
    return [dict(x,proof=s.digest(json.dumps([pid,x],sort_keys=True))) for x in items
            if not s.permissions(c,pid,x["author"]).get("snapshot")]


@app.get(P+"/handoffs")
def handoffs(req:Request,pid:str):
    with s.db() as c:
        user=s.user(c,req)
        p=s.role(c,user,pid,"edit")
        available,_=assist.providers(c,p["owner"])
        items=[]
        if p["role"]=="owner":
            items=pending_handoffs(c,pid,p["rev"])
        return dict(models={k:available[k] for k in assist.CLOUD if k in available and s.policy(c,pid).get("cloud",True)},items=items)

@app.post(P+"/handoffs")
def propose(req:Request,pid:str,d:Task):
    """No job and no delegation of cloud credentials. Owner must rebuild the preview."""
    with s.db(True) as c:
        user=s.user(c,req)
        p=s.role(c,user,pid,"edit",d.rev)
        if p["role"]=="owner" or d.provider not in assist.CLOUD:
            s.error("Нужны права редактора и облачная модель",403)
        if d.paths is None or d.visibility!="team" or d.stdin or d.confirm:
            s.error("Укажите вложения и общий режим")
        prepare(c,s.role(c,p["owner"],pid,"edit",d.rev),p["owner"],d,True)
        c.execute("INSERT OR REPLACE INTO proposals VALUES (?,?,?,?,?)",(pid,d.rev,user,d.model_dump_json(),s.now()))
        return {"ok":True}

class ClearProposal(Edit):
    proof:str=Field(pattern=r"^[a-f0-9]{64}$")

@app.post(P+"/resolve")
def resolve(req:Request,pid:str,d:ClearProposal):
    with s.db(True) as c:
        s.role(c,s.user(c,req),pid,"owner",d.rev)
        match=next((x for x in pending_handoffs(c,pid,d.rev) if x["proof"]==d.proof),None)
        if not match:s.error("Заявка уже изменилась",409)
        c.execute("DELETE FROM proposals WHERE project=? AND author=?",(pid,match["author"]))
        return {"ok":True}
review_room.queue_routes(app,P)
