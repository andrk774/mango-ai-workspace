"""Reconcile a trusted deletion journal before publishing a stopped restore."""
import contextlib
import json
import os
from pathlib import Path
import re
import sqlite3
import store as s

SCHEMA = """
CREATE TABLE IF NOT EXISTS deletions(seq INTEGER PRIMARY KEY AUTOINCREMENT,
 project TEXT NOT NULL UNIQUE, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS issued_exports(ref TEXT PRIMARY KEY, project TEXT NOT NULL,
 rev INTEGER NOT NULL, issued INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS expiry(project TEXT PRIMARY KEY REFERENCES projects
 ON DELETE CASCADE, until INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS record_removal AFTER DELETE ON projects BEGIN
 INSERT INTO deletions(project,ts)
 SELECT OLD.id,unixepoch() WHERE NOT EXISTS (SELECT 1 FROM deletions WHERE project=OLD.id);
END;
"""


def validate(rows, last):
    seen = set()
    if type(last) is not int or last < 0:
        raise ValueError("Повреждён номер журнала удаления")
    for index, row in enumerate(rows, 1):
        n, pid, ts = row
        if type(n) is not int or n != index:
            raise ValueError(f"Пропуск или конфликт в журнале удаления, нужна запись {index}")
        if (not isinstance(pid, str) or not re.fullmatch("[0-9a-f]{24}", pid)
                or pid in seen or type(ts) is not int or ts < 0):
            raise ValueError(f"Ошибка записи удаления {index}")
        seen.add(pid)
    if last != len(rows):
        raise ValueError(f"Не подтверждён конец журнала, проверьте запись {len(rows)+1}")
    return rows


def ledger(c):
    if not c.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='deletions'").fetchone():
        return []
    rows = [tuple(r) for r in c.execute("SELECT seq,project,ts FROM deletions ORDER BY seq")]
    high = c.execute("SELECT seq FROM sqlite_sequence WHERE name='deletions'").fetchone()
    return validate(rows, high[0] if high else 0)


def read(path):
    data = json.loads(Path(path).read_text(encoding="utf8"))
    return validate([tuple(row) for row in data["entries"]], data["last"])


def export(path):
    with s.db() as c:
        entries = ledger(c)
    with open(os.open(path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600), "w") as out:
        json.dump(dict(last=len(entries), entries=entries), out)


def current(source, journal):
    # Managed backups can use a newer journal from a sibling volume.
    db = source.parent.parent / "workspace.db"
    if journal:
        return read(journal)
    if source.parent.name == "backups" and db.is_file() and not db.is_symlink():
        with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as c:
            c.execute("PRAGMA trusted_schema=OFF")
            c.execute("BEGIN")
            return ledger(c)
    raise ValueError("Нужен актуальный журнал удаления, укажите --journal")


def reconcile(c, rows):
    history = ledger(c)
    if history != rows[:len(history)]:
        raise ValueError("Истории удаления не совпадают или журнал устарел")
    return len(history)


def apply(c, rows):
    start = reconcile(c, rows)
    c.executemany("INSERT INTO deletions VALUES(?,?,?)", rows[start:])
    return c.execute("DELETE FROM projects WHERE id IN (SELECT project FROM deletions) "
                     "OR id IN (SELECT project FROM expiry WHERE until<=?)", (s.now(),)).rowcount


def policy(c, logs_days, jobs_days, confirm):
    if min(logs_days, jobs_days) < 1:
        raise ValueError("Минимальный срок — сутки")
    now = s.now()
    result = {"apply": confirm}
    for key, table, condition, cutoff in (
        ("logs","events","ts<=?",now-86400*logs_days),
        ("jobs","jobs","status NOT IN ('running','queued') AND updated<=?",now-86400*jobs_days),
        ("materials","projects","id IN (SELECT project FROM expiry WHERE until<=?)",now),
    ):
        clause = f" FROM {table} WHERE {condition}"
        result[key] = c.execute("SELECT count(*)"+clause, (cutoff,)).fetchone()[0]
        if confirm:
            c.execute("DELETE"+clause, (cutoff,))
    return result


def coverage(hours, downloads):
    import manage
    if hours < 0 or downloads < 0:
        raise ValueError("Значения должны быть неотрицательными")
    with s.db() as c:
        deleted = {pid for _,pid,_ in ledger(c)}
        issued=[dict(row) for row in c.execute(
            "SELECT ref,issued,rev FROM issued_exports JOIN deletions USING(project) ORDER BY issued")]
        remaining = sum(pid in deleted for pid, in c.execute("SELECT id FROM projects"))
    pending = []
    for i, snap in enumerate(sorted(manage.snapshots(manage.backup_directory()), reverse=True)):
        with contextlib.closing(sqlite3.connect(snap.path.as_uri()+"?mode=ro&immutable=1", uri=True)) as c:
            c.execute("PRAGMA trusted_schema=OFF")
            if any(pid in deleted for pid, in c.execute("SELECT id FROM projects")):
                pending.append(14-i)
    return dict(processed=len(deleted), remaining=remaining, pending_snapshots=len(pending),
                estimated_last_rotation=s.now()+max(pending)*3600*hours if pending and hours else None,
                manual=downloads+len(issued),issued=issued, external_expiry="неизвестно", provider="нет подтверждения")
