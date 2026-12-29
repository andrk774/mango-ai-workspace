"""Local administration and a narrow, non-networked queue interface."""

import sys
import os
import json
import getpass
import secrets
import sqlite3
import tempfile
import time
import argparse
import contextlib
import shutil
from pathlib import Path
import store as s
import assist
import privacy
import files


@contextlib.contextmanager
def private_snapshot(directory):
    # SQLite must never create this file with the process's default permissions.
    fd, name = tempfile.mkstemp(dir=directory, suffix=".partial")
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


def backup():
    target = s.HOME / "backups"
    target.mkdir(exist_ok=True, mode=0o700)
    path = target / (
        time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        + "-"
        + secrets.token_hex(3)
        + ".sqlite"
    )
    with private_snapshot(target) as tmp:
        write_backup(tmp)
        os.link(tmp, path)
    for expired in sorted(target.glob("????????-??????-??????.sqlite"))[:-14]:
        expired.unlink()
    return path


def write_backup(tmp):
    with (
        contextlib.closing(sqlite3.connect(s.HOME / "workspace.db")) as src,
        contextlib.closing(sqlite3.connect(tmp)) as dst,
    ):
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        for name in ["sessions", "oidc", "worker", "attempts"]:
            dst.execute("DELETE FROM " + name)
        dst.execute(
            "UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN ('running','queued')"
        )
        dst.commit()
        dst.execute("VACUUM")
        if (
            dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or dst.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Ошибка проверки базы")


def restore(src):
    """Import only a trusted, verified snapshot into a fresh stopped instance."""
    source = Path(src).resolve(strict=True)
    s.HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    db = s.HOME / "workspace.db"
    if any(s.HOME.glob("workspace.db*")):
        raise ValueError("Восстановление возможно только в пустой том")
    with private_snapshot(s.HOME) as tmp:
        with (
            contextlib.closing(
                sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)
            ) as old,
            contextlib.closing(sqlite3.connect(tmp)) as target,
        ):
            old.execute("PRAGMA trusted_schema=OFF")
            if (
                old.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or old.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("Ошибка проверки копии")
            old.backup(target)
            target.execute("PRAGMA trusted_schema=OFF")
            target.execute("PRAGMA journal_mode=DELETE")
            target.execute("SELECT id,rev FROM projects LIMIT 1")
            for name in ["sessions", "oidc", "worker", "attempts"]:
                target.execute("DELETE FROM " + name)
            target.execute(
                "UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN ('queued','running')"
            )
            target.commit()
        os.link(tmp, db)


def auto_backup():
    hours = int(os.getenv("BACKUP_HOURS", "24"))
    latest = max(
        [p.stat().st_mtime for p in (s.HOME / "backups").glob("*.sqlite")], default=0
    )
    if (
        hours > 0
        and time.time() - latest > 3600 * hours
        and shutil.disk_usage(s.HOME).free
        > (s.HOME / "workspace.db").stat().st_size * 3 + 128 * 1024**2
    ):
        backup()


def take(providers):
    from fastapi import HTTPException

    with s.db(True) as c:
        assist.expire(c)
        c.execute(
            "INSERT OR REPLACE INTO worker VALUES(1,?,?)",
            (s.now(), json.dumps(providers)),
        )
        job = c.execute(
            "SELECT * FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if not job:
            return
        def reject(reason):
            c.execute(
                "UPDATE jobs SET status='failed',answer=?,updated=? WHERE id=?",
                (reason, s.now(), job["id"]),
            )

        try:
            p = s.role(c, job["author"], job["project"], "edit", job["rev"])
        except HTTPException:
            return reject("Доступ или версия изменились. Задание остановлено.")
        provider = job["provider"]
        # A job may have been queued by an older version before this upgrade.
        if files.SECRET.search(job["prompt"]) or files.SECRET.search(job["path"]):
            c.execute(
                "UPDATE jobs SET status='failed',prompt='',path='',answer=?,updated=? WHERE id=?",
                ("Обнаружен возможный ключ.", s.now(), job["id"]),
            )
            return
        if (provider == "shell") != (job["kind"] == "shell"):
            return reject("Тип задания изменился")
        if provider != "shell":
            # Recheck at handoff, before loading the project or sharing any file.
            if privacy.local_only(job["path"]):
                return reject("Для этого файла доступен только локальный анализ.")
            reason = None
            if (
                provider not in assist.CLOUD
                or p["role"] != "owner"
                or not assist.cloud_allowed(job["author"])
                or int(os.getenv("DAILY_CLOUD_TASKS", "10")) <= 0
                or int(os.getenv("DAILY_TASKS", "100")) <= 0
            ):
                reason = "Облачные запросы отключены"
            elif not job["model"] or providers.get(provider) != job["model"]:
                reason = "Настройки модели изменены"
            if reason:
                return reject(reason)
            approval = c.execute(
                "SELECT digest FROM job_approvals WHERE id=?", (job["id"],)
            ).fetchone()
            if not approval:
                return reject("Нужно заново подтвердить передачу файла.")
        data = s.read(c, p["id"], p["rev"])
        if provider != "shell":
            body = data.get(job["path"])
            digest = approval["digest"]
            mask = {"masked": True, "original": False}.get(digest.partition(":")[0])
            if (
                body is None or len(body) > 30000 or files.SECRET.search(body)
                or digest != assist.approval(job, body, mask)
            ):
                return reject("Файл или задание изменились. Подтвердите запрос заново.")
            fields = privacy.transmitted(job["path"], body, job["prompt"], mask)
            if privacy.local_only(fields[0]) or (
                mask is None and fields != privacy.transmitted(*fields, True)
            ):
                return reject("Проверьте конфиденциальность и подтвердите запрос заново.")
            c.execute("DELETE FROM job_approvals WHERE id=?", (job["id"],))
        lease = s.token()
        c.execute(
            "UPDATE jobs SET status='running',updated=?,lease=? WHERE id=?",
            (s.now(), lease, job["id"]),
        )
        dispatch = dict(
            id=job["id"],
            lease=lease,
            provider=job["provider"],
            model=job["model"],
            payload=dict(files=data, command=job["prompt"])
            if job["provider"] == "shell"
            else assist.prompt(*fields),
        )
        if provider != "shell":
            dispatch["mask_contacts"] = bool(mask)
            dispatch["delivery_digest"] = privacy.dispatch_digest(dispatch)
        return dispatch


def finish(report):
    from fastapi import HTTPException

    with s.db(True) as c:
        assist.expire(c)
        job = c.execute(
            "SELECT * FROM jobs WHERE id=? AND status='running' AND lease=?",
            (report["id"], report["lease"]),
        ).fetchone()
        if not job:
            return False
        # Keep the lease scoped to the original project, revision and author.
        # A delayed worker may have started before a role or policy change.
        try:
            s.role(
                c, job["author"], job["project"],
                "edit" if job["provider"] == "shell" else "owner", job["rev"],
            )
            allowed = job["provider"] == "shell" or (
                job["provider"] in assist.CLOUD and assist.cloud_allowed(job["author"])
            )
        except HTTPException:
            allowed = False
        if not allowed:
            c.execute(
                "UPDATE jobs SET status='cancelled',lease=NULL,updated=? WHERE id=?",
                (s.now(), job["id"]),
            )
            return False
        if report.get("error"):
            # Do not copy worker exception details, prompts or provider output
            # into project history. The official worker only emits these cases.
            timeout = "Время ожидания истекло. Повтор не выполнялся."
            error = timeout if report["error"] == timeout else (
                "Ошибка исполнителя. Проверьте локальный образ и конфигурацию."
            )
            c.execute(
                "UPDATE jobs SET status='failed',answer=?,updated=?,lease=NULL WHERE id=?",
                (error, s.now(), job["id"]),
            )
        else:
            assist.record(c, job, report["result"])
        return True


def cli():
    parser = argparse.ArgumentParser()
    cmds = parser.add_subparsers(dest="op", required=True)
    add = cmds.add_parser("user")
    add.add_argument("name")
    group = add.add_mutually_exclusive_group()
    group.add_argument("--subject")
    group.add_argument("--reset", action="store_true")
    add.add_argument("--stdin", action="store_true")
    for cmd in ("backup", "take", "finish", "auto-backup", "offline"):
        cmds.add_parser(cmd)
    recovery = cmds.add_parser("restore")
    recovery.add_argument("snapshot")
    a = parser.parse_args()
    if a.op == "restore":
        restore(a.snapshot)
        print("Копия восстановлена. Войдите заново.")
        return
    if a.op in ("take", "finish"):
        print(json.dumps((take if a.op == "take" else finish)(json.load(sys.stdin))))
        return
    s.setup()
    if a.op == "user":
        raw = None
        if not a.subject:
            raw = (
                sys.stdin.readline().rstrip("\r\n")
                if a.stdin
                else getpass.getpass("Пароль (12–128 символов): ")
            )
            if not a.stdin and raw != getpass.getpass("Повторите: "):
                raise ValueError("Пароли не совпадают")
        s.account(a.name, raw, a.reset, a.subject)
        print("Учётная запись сохранена")
    elif a.op == "offline":
        with s.db(True) as c:
            c.execute("DELETE FROM worker")
    elif a.op == "auto-backup":
        auto_backup()
    elif a.op == "backup":
        print(backup())


if __name__ == "__main__":
    try:
        cli()
    except sqlite3.IntegrityError:
        sys.exit("Пользователь или Mango ID уже зарегистрирован")
    except ValueError as e:
        sys.exit(str(e))
