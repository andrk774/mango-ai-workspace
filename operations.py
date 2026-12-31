"""Instance lease and operator-only reporting. Never list credentials or prompt text."""

from contextlib import contextmanager
import os
import shutil
import store as s


@contextmanager
def lease():
    s.HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = s.HOME / ".workspace.lock"
    if target.is_symlink():
        raise ValueError("Нужен локальный том без ссылки вместо файла блокировки")
    with open(target, "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(
                "Том уже используется или файловая система не поддерживает блокировку"
            ) from exc
        yield


def pause(enabled):
    with s.db(True) as c:
        if enabled:
            c.execute("INSERT OR IGNORE INTO drain VALUES(1)")
            c.execute("DELETE FROM worker")
        else:
            c.execute("DELETE FROM drain")


def report():
    with s.db() as c:
        held = bool(c.execute("SELECT 1 FROM drain").fetchone())
        jobs = dict(
            c.execute(
                "SELECT status,count(*) FROM jobs WHERE status IN ('running','queued') GROUP BY status"
            )
        )
        projects = [
            dict(row)
            for row in c.execute("""
            SELECT p.id, p.title, coalesce(v.history,0) versions_bytes,
                   coalesce(j.chats,0) chat_bytes,coalesce(j.commands,0) shell_bytes
              FROM projects p
              LEFT JOIN (SELECT project,sum(length(body)) history FROM versions GROUP BY project) v
                ON v.project=p.id
              LEFT JOIN (SELECT project,
                sum(CASE WHEN kind='chat' THEN length(cast(prompt AS BLOB))+length(cast(answer AS BLOB)) ELSE 0 END) chats,
                sum(CASE WHEN provider='shell' THEN length(cast(answer AS BLOB)) ELSE 0 END) commands
                FROM jobs GROUP BY project) j ON j.project=p.id
              ORDER BY versions_bytes DESC""")
        ]
        wal = s.HOME / "workspace.db-wal"
        try:
            size = wal.stat().st_size
        except FileNotFoundError:
            size = 0
        free = shutil.disk_usage(s.HOME).free
        return dict(
            draining=held,
            running=jobs.get("running", 0),
            queued=jobs.get("queued", 0),
            queue_idle=held and not jobs,
            projects=projects,
            wal_bytes=size,
            free_bytes=free,
            wal_warning=size >= 64 * 1024**2 or size > free // 4,
        )
