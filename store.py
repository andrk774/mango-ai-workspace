"""The trusted control plane keeps immutable copies. Runners never see this directory."""

from contextlib import contextmanager
from pathlib import Path
import os
import sqlite3
import hashlib
import hmac
import time
import secrets
import re
import zlib
import json
import logging
from collections import deque

HOME = Path(os.getenv("WORKSPACE_HOME", Path(__file__).parent / "var")).absolute()
SECURE = os.getenv("WORKSPACE_HTTPS", "0") == "1"
COOKIE = "__Host-maw" if SECURE else "maw_local"
SCHEMA = """
CREATE TABLE IF NOT EXISTS gateway_hold(profile TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS drain(id INTEGER PRIMARY KEY CHECK(id=1));
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,salt TEXT,secret TEXT);
CREATE TABLE IF NOT EXISTS links(name TEXT PRIMARY KEY REFERENCES users,issuer TEXT,subject TEXT,UNIQUE(issuer,subject));
CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,name TEXT REFERENCES users,expires INTEGER);
CREATE TABLE IF NOT EXISTS portal_sessions(
 hash TEXT PRIMARY KEY REFERENCES sessions ON DELETE CASCADE,issuer TEXT,subject TEXT,sid TEXT);
CREATE TABLE IF NOT EXISTS logout_events(jti TEXT PRIMARY KEY,ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS oidc(state TEXT PRIMARY KEY,browser TEXT,nonce TEXT,verifier TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS attempts(addr TEXT PRIMARY KEY,hits INTEGER,expires INTEGER);
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,title TEXT,owner TEXT REFERENCES users,rev INTEGER,source TEXT,updated INTEGER,tools TEXT);
CREATE TABLE IF NOT EXISTS members(project TEXT REFERENCES projects ON DELETE CASCADE,name TEXT REFERENCES users,role TEXT CHECK(role IN ('edit','read')),PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS versions(project TEXT REFERENCES projects ON DELETE CASCADE,rev INTEGER,body BLOB,author TEXT,ts INTEGER,note TEXT,PRIMARY KEY(project,rev));
CREATE TABLE IF NOT EXISTS proposals(project TEXT, rev INTEGER, author TEXT, task TEXT, ts INTEGER,
 PRIMARY KEY(project,author), FOREIGN KEY(project,rev) REFERENCES versions(project,rev) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS delegates(project TEXT, rev INTEGER, reviewer TEXT, replacement TEXT, PRIMARY KEY(project,rev,reviewer),
 FOREIGN KEY(project,rev,reviewer) REFERENCES reviews(project,rev,reviewer) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS reviews(project TEXT,rev INTEGER,reviewer TEXT,serial INTEGER,verdict TEXT,note TEXT,checked TEXT,ts INTEGER,
 PRIMARY KEY(project,rev,reviewer), FOREIGN KEY(project,rev) REFERENCES versions(project,rev) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS presentations(project TEXT PRIMARY KEY,rev INTEGER,speaker TEXT,path TEXT,line INTEGER,
 FOREIGN KEY(project,rev) REFERENCES versions(project,rev) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,project TEXT REFERENCES projects ON DELETE CASCADE,ts INTEGER,author TEXT,note TEXT);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,project TEXT REFERENCES projects ON DELETE CASCADE,rev INTEGER,author TEXT,kind TEXT,provider TEXT,path TEXT,prompt TEXT,status TEXT,answer TEXT DEFAULT '',created INTEGER,updated INTEGER,lease TEXT,model TEXT);
CREATE TABLE IF NOT EXISTS job_metrics(id TEXT PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_approvals(id TEXT PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_counter(id INTEGER PRIMARY KEY, value INTEGER);
INSERT OR IGNORE INTO task_counter SELECT 1,coalesce(max(rowid),0) FROM jobs;
CREATE TABLE IF NOT EXISTS usage(id TEXT PRIMARY KEY,owner TEXT,project TEXT,ts INTEGER,provider TEXT,model TEXT,input INTEGER,output INTEGER,cost REAL);
CREATE TABLE IF NOT EXISTS personal(project TEXT REFERENCES projects ON DELETE CASCADE,name TEXT REFERENCES users,
 note TEXT,pin INTEGER,PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS marks(project TEXT,rev INTEGER,label TEXT,PRIMARY KEY(project,rev),
 FOREIGN KEY(project,rev) REFERENCES versions(project,rev) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS policies(project TEXT PRIMARY KEY REFERENCES projects ON DELETE CASCADE, config TEXT);
CREATE TABLE IF NOT EXISTS permissions(project TEXT,name TEXT,config TEXT,PRIMARY KEY(project,name),
 FOREIGN KEY(project,name) REFERENCES members(project,name) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS extras(job TEXT PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,visibility TEXT,
 pending TEXT,details TEXT DEFAULT '{}');
CREATE TRIGGER IF NOT EXISTS forget_pending AFTER UPDATE OF status ON jobs
 WHEN NEW.status!='queued' BEGIN UPDATE extras SET pending=NULL WHERE job=NEW.id; END;
CREATE TABLE IF NOT EXISTS requests(project TEXT REFERENCES projects ON DELETE CASCADE,author TEXT,
 token TEXT,job TEXT,PRIMARY KEY(project,author,token));
CREATE TABLE IF NOT EXISTS authors(job TEXT PRIMARY KEY REFERENCES usage ON DELETE CASCADE,author TEXT);
CREATE INDEX IF NOT EXISTS limits ON usage(owner,ts);
CREATE INDEX IF NOT EXISTS work ON jobs(status,created);
CREATE INDEX IF NOT EXISTS timeline ON events(project,id);
CREATE TABLE IF NOT EXISTS former_members(
  project TEXT REFERENCES projects ON DELETE CASCADE,
  name TEXT REFERENCES users ON DELETE CASCADE,PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS absent(name TEXT PRIMARY KEY REFERENCES users ON DELETE CASCADE,until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(job TEXT PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transitions(seq INTEGER PRIMARY KEY,job TEXT REFERENCES jobs ON DELETE CASCADE,stage TEXT,ts INTEGER);
CREATE INDEX IF NOT EXISTS job_transitions ON transitions(job,seq);
CREATE TABLE IF NOT EXISTS incidents(seq INTEGER PRIMARY KEY AUTOINCREMENT,ts INTEGER,code TEXT,version TEXT,operation TEXT,status INTEGER,ms INTEGER);
CREATE TABLE IF NOT EXISTS advice(code TEXT PRIMARY KEY,text TEXT,until INTEGER);
CREATE TRIGGER IF NOT EXISTS forget_advice AFTER DELETE ON incidents WHEN OLD.code IS NOT NULL BEGIN
  DELETE FROM advice WHERE code=OLD.code;
END;
CREATE TABLE IF NOT EXISTS bulletin(id INTEGER PRIMARY KEY CHECK(id=1),text TEXT,until INTEGER);
CREATE TRIGGER IF NOT EXISTS accepted AFTER INSERT ON jobs BEGIN
  INSERT INTO transitions(job,stage,ts) VALUES(NEW.id,NEW.status,NEW.created);
END;
CREATE TRIGGER IF NOT EXISTS progressed AFTER UPDATE OF status ON jobs WHEN NEW.status<>OLD.status BEGIN
  INSERT INTO transitions(job,stage,ts) VALUES(NEW.id,NEW.status,NEW.updated);
END;
CREATE TABLE IF NOT EXISTS worker(id INTEGER PRIMARY KEY,seen INTEGER,providers TEXT);
"""


def now():
    return int(time.time())


def token():
    return secrets.token_urlsafe(32)


def digest(v):
    return hashlib.sha256(v.encode()).hexdigest()


def error(message, code=400):
    from fastapi import HTTPException

    raise HTTPException(code, message)


storage_fault=None


def read_only():
    return storage_fault==HOME


BUSY_SECONDS = 8
timings = deque(maxlen=128)


def busy(exc):
    return getattr(exc,"sqlite_errorcode",0) & 255 in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED)


@contextmanager
def db(write=False, *, operation=None):
    kind=operation if operation in {"export","history","backup","queue"} else "write" if write else "read"
    start=time.monotonic()
    global storage_fault
    readonly=read_only()
    if write and readonly:
        raise sqlite3.OperationalError("Том открыт только для чтения")
    path=HOME/"workspace.db"
    c=sqlite3.connect(path.as_uri()+"?mode=ro" if readonly else path, uri=readonly, timeout=BUSY_SECONDS)
    locked=None
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        if readonly and c.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise sqlite3.DatabaseError("Нужна проверка хранилища")
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        locked=time.monotonic()
        yield c
        c.commit()
    except sqlite3.OperationalError as exc:
        if write and (getattr(exc,"sqlite_errorcode",0)&255) in (sqlite3.SQLITE_READONLY,sqlite3.SQLITE_FULL,sqlite3.SQLITE_IOERR):
            storage_fault=HOME
            logging.error("Запись на том отключена до проверки и перезапуска, код %s",exc.sqlite_errorcode)
        raise
    finally:
        c.close()
        finish=time.monotonic()
        wait=1000*((locked or finish)-start)
        duration=1000*(finish-(locked or finish))
        timings.append(dict(operation=kind,lock_ms=round(wait,2),transaction_ms=round(duration,2)))
        if max(wait,duration)>1000:
            logging.warning("SQLite %s, lock %.0f ms, transaction %.0f ms",kind,wait,duration)


def require_volume():
    if os.getenv("WORKSPACE_EXPECT_VOLUME","0")=="1" and (
        HOME.is_symlink() or not (HOME/"workspace.db").is_file() or (HOME/"workspace.db").is_symlink()
    ):
        raise RuntimeError("Ожидаемый том рабочей области не подключён")


def sql_features():
    if sqlite3.sqlite_version_info < (3,35,0):
        raise RuntimeError("Для RETURNING нужна SQLite 3.35+")
    with sqlite3.connect(":memory:") as c:
        try:
            c.execute("CREATE TABLE test(id INTEGER)")
            c.execute("INSERT INTO test VALUES (1) RETURNING id").fetchone()
            c.execute("SELECT json_extract('{}', '$'), unixepoch()")
        except sqlite3.Error:
            raise RuntimeError("Проверьте поддержку RETURNING, JSON и unixepoch в SQLite") from None
    c.close()


def setup():
    import retention
    require_volume()
    sql_features()
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with db() as c:
        c.executescript(SCHEMA + retention.SCHEMA)
        c.execute("PRAGMA journal_mode=WAL")


def password(raw, salt):
    return hashlib.scrypt(raw.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()


def account(name, raw=None, reset=False, subject=None):
    if not re.fullmatch("[a-z][a-z0-9_.-]{1,39}", name):
        raise ValueError("Логин из 2–40 латинских букв, цифр, _ . -")
    if not raw and not subject or raw and not 12 <= len(raw) <= 128:
        raise ValueError("Пароль от 12 до 128 символов")
    salt = token()
    secret = password(raw, salt) if raw else None
    with db(True) as c:
        if reset:
            if not c.execute(
                "UPDATE users SET salt=?,secret=? WHERE name=?", (salt, secret, name)
            ).rowcount:
                raise ValueError("Нет пользователя")
            c.execute("DELETE FROM sessions WHERE name=?", (name,))
            c.execute(
                "UPDATE jobs SET status='cancelled',lease=NULL WHERE author=? AND status IN ('running','queued')",
                (name,),
            )
        else:
            c.execute("INSERT INTO users VALUES(?,?,?)", (name, salt, secret))
        if subject:
            issuer = os.getenv("MANGO_ISSUER", "")
            if not issuer.startswith("https://") or not subject.strip():
                raise ValueError("Настройте Mango ID")
            c.execute("INSERT INTO links VALUES(?,?,?)", (name, issuer, subject))


def login(name, raw, addr):
    key = digest(addr)
    with db(True) as c:
        c.execute("DELETE FROM attempts WHERE expires<=?", (now(),))
        c.execute(
            "INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(addr) DO UPDATE SET hits=hits+1",
            (key, now() + 300),
        )
        hits = c.execute("SELECT hits FROM attempts WHERE addr=?", (key,)).fetchone()[0]
        row = c.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
    if hits > 15:
        error("Слишком много попыток. Подождите пять минут.", 429)
    trial = password(raw, row["salt"] if row else "no-user")
    if not row or not row["secret"] or not hmac.compare_digest(trial, row["secret"]):
        error("Проверьте логин и пароль", 401)
    with db(True) as c:
        if not c.execute(
            "SELECT 1 FROM users WHERE name=? AND secret=?", (name, trial)
        ).fetchone():
            error("Повторите вход", 401)
        c.execute("DELETE FROM attempts WHERE addr=?", (key,))
        return session(c, name)


def absent_until(c,name):
    row=c.execute("SELECT until FROM absent WHERE name=? AND until>?",(name,now())).fetchone()
    return row[0] if row else None


def member_active(c,pid,name):
    rules=permissions(c,pid,name)
    return not absent_until(c,name) and (rules.get("until") or 2**63)>now()


def availability(name,until):
    with db(True) as c:
        if not c.execute("SELECT 1 FROM users WHERE name=?",(name,)).fetchone():
            raise ValueError("Неизвестный пользователь")
        if until is not None:
            c.execute("DELETE FROM absent WHERE name=?",(name,))
        if until is not None and until>now():
            c.execute("INSERT INTO absent VALUES(?,?)",(name,until))
            c.execute("DELETE FROM sessions WHERE name=?",(name,))
            c.execute("UPDATE jobs SET status='cancelled',lease=NULL,updated=? WHERE author=? AND status IN ('queued','running')",(now(),name))
        return dict(name=name,until=absent_until(c,name),
                    owned=[dict(id=p[0],title=p[1],sole_owner=True) for p in c.execute("SELECT id,title FROM projects WHERE owner=?",(name,))],
                    assignments=[dict(row) for row in c.execute("""SELECT r.project,r.rev,r.reviewer,d.replacement
                        FROM reviews r LEFT JOIN delegates d USING(project,rev,reviewer)
                        WHERE r.verdict='pending' AND (r.reviewer=? OR d.replacement=?)""",(name,name))])



def session(c, name):
    if absent_until(c,name):
        error("Вход временно недоступен",403)
    t = token()
    c.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(t), name, now() + 43200))
    return t


def cookie(resp, t):
    resp.set_cookie(
        COOKIE, t, max_age=43200, httponly=True, samesite="lax", secure=SECURE, path="/"
    )


def user(c, req):
    row = c.execute(
        "SELECT name FROM sessions WHERE hash=? AND expires>?",
        (digest(req.cookies.get(COOKIE, "")), now()),
    ).fetchone()
    if not row or absent_until(c,row[0]):
        error("Войдите в рабочую область", 401)
    return row[0]


def role(c, name, pid, level="read", rev=None):
    row = c.execute(
        """SELECT p.*,CASE WHEN p.owner=? THEN 'owner' ELSE m.role END role FROM projects p LEFT JOIN members m ON m.project=p.id AND m.name=? WHERE p.id=?""",
        (name, name, pid),
    ).fetchone()
    if not row or not row["role"] or not member_active(c,pid,name):
        error("Проект недоступен", 404)
    if (
        level == "owner"
        and row["role"] != "owner"
        or level == "edit"
        and row["role"] == "read"
    ):
        error("Недостаточно прав", 403)
    if level == "edit" and policy(c,pid).get("archived"):
        error("Проект в архиве",403)
    if level != "snapshot" and permissions(c,pid,name).get("snapshot"):
        error("Доступна только текущая копия",403)
    if rev is not None and rev != row["rev"]:
        error("Версия изменилась. Скопируйте правки и обновите проект.", 409)
    return row


def audit(c, pid, name, note):
    c.execute(
        "INSERT INTO events(project,ts,author,note) VALUES(?,?,?,?)",
        (pid, now(), name, note),
    )
    c.execute(
        "DELETE FROM events WHERE project=? AND id NOT IN (SELECT id FROM events WHERE project=? ORDER BY id DESC LIMIT 300)",
        (pid, pid),
    )


def read(c, pid, rev):
    row = c.execute(
        "SELECT body FROM versions WHERE project=? AND rev=?", (pid, rev)
    ).fetchone()
    if not row:
        error("Версия недоступна", 404)
    return json.loads(zlib.decompress(row[0]))


def save(c, pid, name, prev, data, note):
    import files

    files.validate(data)
    if policy(c,pid).get("archived"):
        error("Проект в архиве",403)
    rev = prev + 1
    if not c.execute(
        "UPDATE projects SET rev=?,updated=? WHERE id=? AND rev=?",
        (rev, now(), pid, prev),
    ).rowcount:
        error("Повторите загрузку", 409)
    raw = zlib.compress(
        json.dumps(data, ensure_ascii=False, sort_keys=True).encode(), 3
    )
    c.execute(
        "INSERT INTO versions VALUES(?,?,?,?,?,?)", (pid, rev, raw, name, now(), note)
    )
    c.execute(
        "DELETE FROM versions WHERE project=? AND rev>1 AND rev<=? AND NOT EXISTS (SELECT 1 FROM marks m WHERE m.project=versions.project AND m.rev=versions.rev)", (pid, rev - 30)
    )
    c.execute(
        "UPDATE jobs SET status='cancelled',answer=?,lease=NULL WHERE project=? AND status IN ('queued','running')",
        (f"Сохранена версия {rev}",pid),
    )
    audit(c, pid, name, note)
    return rev


def create(c, name, title, data, source):
    if not title.strip():
        error("Нужно название")
    if (
        c.execute("SELECT count(*) FROM projects WHERE owner=?", (name,)).fetchone()[0]
        >= 25
    ):
        error("Лимит в 25 проектов", 429)
    pid = secrets.token_hex(12)
    c.execute(
        "INSERT INTO projects VALUES(?,?,?,0,?,?,?)",
        (pid, title.strip(), name, source, now(), '["review","json"]'),
    )
    save(c, pid, name, 0, data, "Создана рабочая копия")
    return {"id": pid}


def policy(c, pid):
    row=c.execute("SELECT config FROM policies WHERE project=?",(pid,)).fetchone()
    return json.loads(row[0]) if row else {}


def permissions(c,pid,user):
    row=c.execute("SELECT config FROM permissions WHERE project=? AND name=?",(pid,user)).fetchone()
    return json.loads(row[0]) if row else {}


def editable(c,pid,user,paths):
    folder=permissions(c,pid,user).get("folder")
    if folder and any(not path.startswith(folder+"/") for path in paths):
        error("Изменения разрешены только в выбранной папке",403)
