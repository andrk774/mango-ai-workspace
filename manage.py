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
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
import store as s
import assist
import privacy
import operations
import files
import retention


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


@dataclass(order=True)
class Snapshot:
    number: int
    timestamp: str
    modified_ns: int
    inode: int
    path: Path = field(compare=False)


def backup_directory():
    target = s.HOME / "backups"
    if target.is_symlink():
        raise ValueError("Каталог backups не должен быть символической ссылкой")
    return target


def snapshots(directory):
    for path in directory.glob("*.sqlite"):
        match = re.fullmatch(
            r"([0-9]{8}-[0-9]{6})-(?:n([1-9][0-9]*)-)?[0-9a-f]{6}\.sqlite",
            path.name,
        )
        if not match:
            continue
        try:
            time.strptime(match[1], "%Y%m%d-%H%M%S")
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            # A matching name alone does not identify a Workspace database.
            uri = path.as_uri() + "?mode=ro&immutable=1"
            with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                tables = db.execute(
                    "SELECT count(*) FROM sqlite_schema WHERE type='table' "
                    "AND name IN ('projects','versions','jobs','usage','worker')"
                ).fetchone()[0]
        except (ValueError, FileNotFoundError, sqlite3.DatabaseError):
            continue
        if tables == 5:
            # Legacy names lack a sequence. Never use the random suffix to break ties.
            yield Snapshot(
                int(match[2] or 0), match[1], info.st_mtime_ns, info.st_ino, path
            )


SCHEMA_VERSION=1


def inspect_snapshot(conn):
    """Read every version without extracting project files or trusting DB paths."""
    import zlib
    start=time.monotonic()
    schema=conn.execute("PRAGMA user_version").fetchone()[0]
    if schema>SCHEMA_VERSION:
        raise ValueError(f"Для снимка нужен выпуск с поддержкой схемы {schema} или новее.")
    if conn.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Ошибка целостности копии")
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if not {"sessions","projects","versions","jobs","worker","oidc","attempts"}<=tables:
        raise ValueError("Несовместимая схема копии")
    if conn.execute("SELECT 1 FROM projects p LEFT JOIN versions v ON p.id=v.project AND p.rev=v.rev WHERE v.project IS NULL").fetchone():
        raise ValueError("Не найдена текущая версия проекта")
    count=0
    for pid,rev,body in conn.execute("SELECT project,rev,body FROM versions ORDER BY project,rev"):
        try:
            decomp=zlib.decompressobj()
            raw=decomp.decompress(body,files.MAX*7)
            if not decomp.eof or decomp.unused_data:
                raise ValueError()
            data=json.loads(raw)
            if not isinstance(data,dict) or not all(isinstance(v,str) for v in data.values()):
                raise ValueError()
            files.validate(data)
        except (TypeError,ValueError,zlib.error,RecursionError):
            raise ValueError(f"Повреждён проект {pid}, версия {rev}") from None
        count+=1
    last = len(retention.ledger(conn))
    expired = conn.execute("SELECT count(*) FROM expiry WHERE until<=?", (s.now(),)).fetchone()[0] if "expiry" in tables else 0
    return dict(deletion_seq=last,expired=expired,schema=schema,versions=count,projects=conn.execute("SELECT count(*) FROM projects").fetchone()[0],
                draining="drain" in tables and bool(conn.execute("SELECT 1 FROM drain").fetchone()),
                verify_ms=round(1000*(time.monotonic()-start),2))


def verify(src):
    path=Path(src).resolve(strict=True)
    with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        return inspect_snapshot(conn)


def recover_project(src,pid,owner):
    """Operator request. Only the selected current file tree enters a new project."""
    path=Path(src).resolve(strict=True)
    with contextlib.closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as backup_db:
        backup_db.execute("PRAGMA trusted_schema=OFF")
        inspect_snapshot(backup_db)
        row=backup_db.execute("SELECT title,rev FROM projects WHERE id=?",(pid,)).fetchone()
        if not row:
            raise ValueError("Проект не найден")
        tree=s.read(backup_db,pid,row[1])
        journal=retention.ledger(backup_db)
        if backup_db.execute("SELECT 1 FROM sqlite_schema WHERE name='expiry'").fetchone() and backup_db.execute(
            "SELECT 1 FROM expiry WHERE project=? AND until<=?", (pid,s.now())).fetchone():
            raise ValueError("Срок проекта истёк")
    with s.db(True) as c:
        live=retention.ledger(c)
        if live[:len(journal)]!=journal or any(pid==p for _,p,_ in live) or c.execute(
                "SELECT 1 FROM expiry WHERE project=? AND until<=?", (pid,s.now())).fetchone():
            raise ValueError("Проект удалён, истёк или журнал не сверен")
        if not c.execute("SELECT 1 FROM users WHERE name=?",(owner,)).fetchone():
            raise ValueError("Неизвестный владелец")
        return s.create(c,owner,("Копия · "+row[0])[:64],tree,"recovery")


def backup_plan():
    result=[]
    weeks=set()
    for snap in sorted(snapshots(backup_directory()),reverse=True):
        try:
            checked=verify(snap.path)
        except (sqlite3.Error,ValueError,OSError):
            continue
        week=time.strftime("%G-%V", time.strptime(snap.timestamp,"%Y%m%d-%H%M%S"))
        entry=dict(file=snap.path.name,week=week,weekly=week not in weeks,**checked)
        stats=snap.path.with_suffix(".json")
        if stats.is_file() and not stats.is_symlink():
            details=json.loads(stats.read_text())
            entry.update(duration_ms=details.get("duration_ms"),bytes=details.get("bytes"))
        result.append(entry)
        weeks.add(week)
    prior={}
    for snap in reversed(result):
        if "bytes" in snap and isinstance(snap.get("duration_ms"),(int,float)):
            if snap["bytes"] in prior:
                snap["delta_ms"]=round(snap["duration_ms"]-prior[snap["bytes"]],2)
            prior[snap["bytes"]]=snap["duration_ms"]
    return result



def backup():
    start=time.monotonic()
    free=shutil.disk_usage(s.HOME).free
    needed=3*sum(p.stat().st_size for p in s.HOME.glob("workspace.db*"))
    if free<needed:
        raise ValueError(f"Для копии и временной базы освободите ещё {needed-free} Б.")
    target = backup_directory()
    target.mkdir(exist_ok=True, mode=0o700)
    with private_snapshot(target) as tmp:
        write_backup(tmp)
        meta=verify(tmp)
        meta.update(source="maw",bytes=tmp.stat().st_size,duration_ms=round(1000*(time.monotonic()-start),2))
        # Serialize publication and rotation across CLI and web processes.
        with s.db(True):
            previous = sorted(snapshots(target))
            number = previous[-1].number + 1 if previous else 1
            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            path = target / f"{stamp}-n{number}-{secrets.token_hex(3)}.sqlite"
            with private_snapshot(target) as summary:
                summary.write_text(json.dumps(meta))
                os.link(tmp,path)
                try:
                    os.link(summary,path.with_suffix(".json"))
                except OSError:
                    path.unlink(missing_ok=True)
                    raise
            for expired in previous[:-13]:
                expired.path.unlink(missing_ok=True)
                if expired.number:
                    side=expired.path.with_suffix(".json")
                    if side.is_file() and not side.is_symlink() and side.stat().st_size<1024:
                        try:
                            if json.loads(side.read_text()).get("source")=="maw":
                                side.unlink(missing_ok=True)
                        except (AttributeError,ValueError,OSError):
                            pass
    return path


def write_backup(tmp):
    with (
        contextlib.closing(sqlite3.connect(s.HOME / "workspace.db")) as src,
        contextlib.closing(sqlite3.connect(tmp)) as dst,
    ):
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.execute("PRAGMA foreign_keys=ON")
        for name in ["sessions", "oidc", "worker", "attempts"]:
            dst.execute("DELETE FROM " + name)
        dst.execute(
            "UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN ('running','queued')"
        )
        dst.commit()
        dst.execute("VACUUM")
        dst.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        if (
            dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or dst.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Ошибка проверки базы")


def restore(src, journal=None):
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
            started=time.monotonic()
            old.backup(target)
            copied=time.monotonic()
            verified=inspect_snapshot(target)
            prepared=time.monotonic()
            target.execute("PRAGMA trusted_schema=OFF")
            target.execute("PRAGMA journal_mode=DELETE")
            target.execute("PRAGMA foreign_keys=ON")
            target.executescript(retention.SCHEMA)
            removed=retention.apply(target,retention.current(source, journal))
            verified=inspect_snapshot(target)
            target.execute("SELECT id,rev FROM projects LIMIT 1")
            for name in ["sessions", "oidc", "worker", "attempts"]:
                target.execute("DELETE FROM " + name)
            target.execute(
                "UPDATE jobs SET status='cancelled',lease=NULL WHERE status IN ('queued','running')"
            )
            target.commit()
        os.link(tmp, db)
        return dict(**verified,removed=removed,copy_ms=round(1000*(copied-started),2),prepare_ms=round(1000*(time.monotonic()-prepared),2))


def maintenance():
    with s.db(True) as c:
        assist.expire(c)
    auto_backup()


def auto_backup():
    hours = int(os.getenv("BACKUP_HOURS", "24"))
    if hours <= 0:
        return
    latest = max((snap.modified_ns for snap in snapshots(backup_directory())), default=0)
    if (
        time.time() - latest / 1e9 > 3600 * hours
        and shutil.disk_usage(s.HOME).free
        > (s.HOME / "workspace.db").stat().st_size * 3 + 128 * 1024**2
    ):
        backup()


def take(providers):
    from fastapi import HTTPException

    with s.db(True) as c:
        assist.expire(c)
        if c.execute("SELECT 1 FROM drain").fetchone():
            return
        compatible = providers.get("privacy_policy") == privacy.policy_id()
        if not compatible:
            providers = {k: v for k, v in providers.items() if k not in assist.CLOUD}
        c.execute(
            "INSERT OR REPLACE INTO worker VALUES(1,?,?)",
            (s.now(), json.dumps(providers)),
        )
        paused=operations.paused_providers(c)
        job=next((row for row in c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY rowid")
                  if row["provider"] not in paused),None)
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
        config = s.policy(c, p["id"])
        if provider != "shell":
            if not compatible:
                return reject("Версии правил приватности сервера и исполнителя различаются.")
            # Recheck at handoff, before loading the project or sharing any file.
            if assist.restricted(job["path"], config):
                return reject("Для этого файла доступен только локальный анализ.")
            reason = None
            if (
                provider not in assist.CLOUD
                or not config.get("cloud", True)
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
        extra = c.execute("SELECT pending FROM extras WHERE job=?", (job["id"],)).fetchone()
        prepared = json.loads(extra["pending"]) if extra and extra["pending"] else {}
        if not isinstance(prepared, dict):
            return reject("Повторите подтверждение запроса")
        data = s.read(c, p["id"], p["rev"])
        runtime = ""
        if provider == "shell":
            runtime = config.get("runtime", "")
            scripts = config.get("scripts", {})
            if (not s.permissions(c, p["id"], job["author"]).get("shell", True)
                or (runtime and providers.get("runtime") != runtime)
                or (scripts and job["prompt"] not in scripts)):
                return reject("Среда или сценарий недоступны")
            subset = prepared.get("paths")
            if subset is not None and any(path not in data for path in subset):
                return reject("Состав файлов изменился")
            payload = dict(files=data if subset is None else {k:data[k] for k in subset},
                           command=scripts.get(job["prompt"],job["prompt"]),stdin=prepared.get("stdin",""))
            if prepared.get("tz"):payload["tz"]=prepared["tz"]
        else:
            digest = approval["digest"]
            if digest.startswith("bundle:"):
                paths = prepared.get("paths")
                if (not isinstance(paths, list) or type(prepared.get("mask")) is not bool
                    or not isinstance(prepared.get("payload"), str)
                    or any(not isinstance(path, str) or path not in data or assist.restricted(path, config)
                           or files.SECRET.search(data[path]) for path in paths)
                    or files.SECRET.search(prepared["payload"])
                    or digest != assist.bundle_approval(job, prepared, data)):
                    return reject("Состав или доступ изменились. Нужен новый просмотр.")
                mask = prepared["mask"]
                payload = prepared["payload"]
            else:
                body = data.get(job["path"])
                mask = {"masked": True, "original": False}.get(digest.partition(":")[0])
                if (body is None or len(body) > 30000 or files.SECRET.search(body)
                    or digest != assist.approval(job, body, mask)):
                    return reject("Файл или задание изменились. Подтвердите запрос заново.")
                fields = privacy.transmitted(job["path"], body, job["prompt"], mask)
                if privacy.local_only(fields[0]) or (
                    mask is None and fields != privacy.transmitted(*fields, True)
                ):
                    return reject("Проверьте конфиденциальность и подтвердите запрос заново.")
                payload = assist.prompt(*fields)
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
            payload=payload,
            runtime=runtime,
        )
        if provider != "shell":
            if digest.startswith("bundle:"):
                dispatch["source_paths"] = paths
            dispatch["privacy_policy"] = privacy.policy_id()
            dispatch["mask_contacts"] = bool(mask)
            dispatch["delivery_digest"] = privacy.dispatch_digest(dispatch)
        return dispatch


def finish(report):
    from fastapi import HTTPException

    received=s.digest(json.dumps({k:report.get(k) for k in ("id","lease","result","error")},sort_keys=True))
    with s.db(True) as c:
        assist.expire(c)
        if c.execute("SELECT 1 FROM receipts WHERE job=? AND digest=?",(report["id"],received)).fetchone():
            return True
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
        c.execute("INSERT INTO receipts VALUES(?,?)",(job["id"],received))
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
    for cmd in ("backup", "take", "finish", "auto-backup", "offline", "drain", "resume", "capacity"):
        cmds.add_parser(cmd)
    gateway=cmds.add_parser("gateway")
    gateway.add_argument("profile",choices=sorted(assist.CLOUD))
    gateway.add_argument("state",choices=["drain","resume"])
    cmds.add_parser("backup-plan")
    cmds.add_parser("verify").add_argument("snapshot")
    project=cmds.add_parser("recover-project")
    for name in ["snapshot","project","owner"]:
        project.add_argument(name)
    guidance=cmds.add_parser("guidance")
    guidance.add_argument("code")
    guidance.add_argument("text")
    guidance.add_argument("--until",type=int,required=True)
    user=cmds.add_parser("availability")
    user.add_argument("name")
    user.add_argument("--until",type=int,default=None)
    diagnostic=cmds.add_parser("diagnostics")
    diagnostic.add_argument("--period",type=int,default=3600)
    diagnostic.add_argument("--html",type=Path)
    diagnostic.add_argument("--code",help="Локальный поиск инструкции для кода")
    message=cmds.add_parser("notice")
    message.add_argument("text")
    message.add_argument("--until",type=int,required=True)
    recovery = cmds.add_parser("restore")
    recovery.add_argument("snapshot")
    recovery.add_argument("--journal", type=Path)
    cmds.add_parser("export-deletions").add_argument("target",type=Path)
    report=cmds.add_parser("retention")
    report.add_argument("--downloads",type=int,required=True)
    plan=cmds.add_parser("expire")
    plan.add_argument("--logs",type=int,required=True)
    plan.add_argument("--jobs",type=int,required=True)
    plan.add_argument("--apply",action="store_true")
    expiry=cmds.add_parser("lifetime")
    expiry.add_argument("project")
    expiry.add_argument("until",type=int)
    a = parser.parse_args()
    if a.op == "export-deletions":
        retention.export(a.target)
        return
    if a.op == "retention":
        print(json.dumps(retention.coverage(int(os.getenv("BACKUP_HOURS","24")),a.downloads),ensure_ascii=False))
        return
    if a.op == "expire":
        with s.db(a.apply) as c:
            result=retention.policy(c,a.logs,a.jobs,a.apply)
        print(json.dumps(result))
        return
    if a.op == "lifetime":
        with s.db(True) as c:
            c.execute("INSERT OR REPLACE INTO expiry VALUES(?,?)",(a.project,a.until))
        return
    if a.op == "restore":
        print(json.dumps(restore(a.snapshot,a.journal)))
        print("Копия восстановлена. Войдите заново.")
        return
    if a.op == "verify":
        print(json.dumps(verify(a.snapshot)))
        return
    if a.op == "backup-plan":
        print(json.dumps(backup_plan()))
        return
    if a.op == "recover-project":
        print(json.dumps(recover_project(a.snapshot,a.project,a.owner)))
        return
    if a.op in ("take", "finish"):
        print(json.dumps((take if a.op == "take" else finish)(json.load(sys.stdin))))
        return
    s.setup()
    if a.op=="gateway":
        print(json.dumps(operations.hold_gateway(a.profile,a.state=="drain")))
        return
    if a.op=="guidance":
        operations.recommendation(a.code,a.text,a.until)
        return
    if a.op == "diagnostics":
        if a.code:
            print(operations.help_for(a.code) or "Нет актуальной инструкции")
            return
        if a.html:
            with a.html.open("x",encoding="utf-8") as f:
                f.write(operations.render_timeline(a.period))
            return
        print(json.dumps(operations.diagnostics(a.period),ensure_ascii=False,indent=2))
        return
    if a.op == "notice":
        operations.publish(a.text,a.until)
        return
    if a.op == "availability":
        print(json.dumps(s.availability(a.name,a.until),ensure_ascii=False,indent=2))
        return
    if a.op in ("drain", "resume", "capacity"):
        if a.op != "capacity":
            operations.pause(a.op == "drain")
        print(json.dumps(operations.report(),ensure_ascii=False,indent=2))
        return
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
