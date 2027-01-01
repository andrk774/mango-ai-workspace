"""Instance lease and operator-only reporting. Never list credentials or prompt text."""

from contextlib import contextmanager
import os
import shutil
import store as s


@contextmanager
def lease():
    s.require_volume()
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


def page_stats(total, transferred, free, size):
    return dict(pending=max(0,total-transferred),reclaimable=free*size)


def database_stats():
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(s.HOME/"workspace.db", timeout=.1)) as c:
        _,total,transferred=c.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        free=c.execute("PRAGMA freelist_count").fetchone()[0]
        size=c.execute("PRAGMA page_size").fetchone()[0]
        return page_stats(total,transferred,free,size)


def report():
    database=database_stats()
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
            sessions=dict(c.execute("""SELECT CASE WHEN p.hash IS NULL THEN 'local' ELSE 'portal' END kind,count(*)
                FROM sessions a LEFT JOIN portal_sessions p USING(hash) WHERE expires>? GROUP BY kind""",(s.now(),))),
            database=database,
            transactions=list(s.timings),
            draining=held,
            running=jobs.get("running", 0),
            queued=jobs.get("queued", 0),
            queue_idle=held and not jobs,
            projects=projects,
            wal_bytes=size,
            free_bytes=free,
            wal_warning=size >= 64 * 1024**2 or size > free // 4,
        )


def queue_view(c):
    from statistics import median

    summary = {}
    jobs = []
    for job in c.execute(
        "SELECT id,provider,created,updated,status FROM jobs ORDER BY rowid"
    ):
        provider = job["provider"]
        item = summary.setdefault(provider, dict(oldest_wait_s=0, active=0, history=[]))
        stages = [
            dict(r)
            for r in c.execute(
                "SELECT seq,stage,ts FROM transitions WHERE job=? ORDER BY seq",
                (job["id"],),
            )
        ]
        handed = next((s["ts"] for s in stages if s["stage"] == "running"), None)
        state = job["status"]
        if state == "done" and handed is not None:
            item["history"].append(max(0, job["updated"] - handed))
        delay = max(0, s.now() - job["updated"])
        if state in ("queued", "running"):
            item["active"] += 1
            if state == "queued":
                item["oldest_wait_s"] = max(
                    item["oldest_wait_s"], s.now() - job["created"]
                )
        jobs.append(
            dict(
                id=job["id"],
                provider=provider,
                status=state,
                stages=stages,
                stopped_before_dispatch=state == "cancelled"
                and handed is None
                and bool(stages),
                external_outcome_unknown=provider not in ("shell", "local")
                and handed is not None
                and state in ("failed", "expired", "cancelled"),
                stalled=state in ("queued", "running")
                and delay > ({"shell": 30, "local": 10}.get(provider, 120)),
            )
        )
    for item in summary.values():
        history = item.pop("history")
        item.update(
            samples=len(history),
            forecast_s=median(history) * item["active"] if len(history) >= 5 else None,
        )
    return dict(providers=summary, jobs=jobs, paused=paused_providers(c))


def incident(operation, status, delay):
    """No query strings, user paths or request bodies. Use FastAPI route patterns only."""
    import secrets

    code = secrets.token_hex(6) if status >= 400 else None
    with s.db(True) as c:
        cursor = c.execute(
            "INSERT INTO incidents(ts,code,version,operation,status,ms) VALUES(?,?,?,?,?,?)",
            (s.now(), code, "0.1.0", operation, status, max(0, int(delay))),
        )
        c.execute("DELETE FROM incidents WHERE seq<=?", (cursor.lastrowid - 2000,))
    return code


def diagnostics(period=3600):
    from collections import Counter

    if not 1 <= period <= 30 * 86400:
        raise ValueError("Интервал должен быть от 1 секунды до 30 дней")
    with s.db() as c:
        rows = [dict(e) for e in c.execute("SELECT * FROM incidents ORDER BY seq")]
        queue = queue_view(c)
    t = s.now()

    def ratio(end):
        items = [r for r in rows if end - period < r["ts"] <= end and r["status"] > 0]
        return sum(r["status"] >= 400 for r in items) / len(items) if items else None

    counts = Counter(
        (r["version"], r["operation"], r["status"]) for r in rows if r["status"] >= 400
    )
    for a, b in zip(rows, rows[1:]):
        if b["ts"] - a["ts"] > 60:
            b["gap_s"] = b["ts"] - a["ts"]
    first = rows[0] if rows else {}
    truncated = bool(first.get("seq", 0) > 1 and first["ts"] >= t - 2 * period)
    capacity = report()
    for index, project in enumerate(capacity["projects"], 1):
        del project["title"], project["id"]
        project["number"] = index
    return dict(
        queue=queue,
        events=rows,
        capacity=capacity,
        error_groups=[
            dict(version=v, operation=o, status=e, count=n)
            for (v, o, e), n in counts.items()
        ],
        available_from=first.get("ts"),
        truncated=truncated,
        error_ratio=None if truncated else [ratio(t - period), ratio(t)],
    )


def publish(text, until):
    if len(text) > 250:
        raise ValueError("Сообщение до 250 символов")
    with s.db(True) as c:
        c.execute("INSERT OR REPLACE INTO bulletin VALUES(1,?,?)", (text, until))


def recommendation(code, text, until):
    """Local operator attaches a time-limited note to a known incident."""
    with s.db(True) as c:
        if not c.execute("SELECT 1 FROM incidents WHERE code=?", (code,)).fetchone():
            raise ValueError("Код события не найден")
        if not text.strip() or len(text) > 240:
            raise ValueError("Укажите рекомендацию до 240 символов")
        c.execute("INSERT OR REPLACE INTO advice VALUES(?,?,?)", (code, text, until))


def render_timeline(period):
    from html import escape

    result = diagnostics(period)
    events = result["events"]
    page = [
        '<!doctype html><html lang="ru"><meta charset="utf-8"><title>Mango · события</title>',
        "<h1>Локальная диагностика</h1><p>Время UTC в секундах. Точки показывают длительность запросов. Разрывы означают отсутствие наблюдений. Связь событий не установлена.</p>",
    ]
    if not events:
        return "".join(page + ["<p>Данных нет.</p></html>"])
    if result["truncated"]:
        page.append(
            "<p>Начало журнала отсутствует. Первая запись "
            + str(events[0]["ts"])
            + "</p>"
        )
    peak = max(1, max(r["ms"] for r in events))
    last = events[-1]["ts"]
    start = events[0]["ts"]
    page.append('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 200">')
    previous = None
    for event in events:
        x = 10 + 800 * (event["ts"] - start) / max(1, last - start)
        y = 190 - 180 * event["ms"] / peak
        if event["status"] == 0:
            page.append(
                f'<line x1="{x:.1f}" x2="{x:.1f}" y1="0" y2="195" stroke="orange"/>'
            )
            previous = None
            continue
        if previous and not event.get("gap_s"):
            page.append(
                f'<line x1="{previous[0]:.1f}" y1="{previous[1]:.1f}" x2="{x:.1f}" y2="{y:.1f}" stroke="teal"/>'
            )
        previous = (x, y)
        page.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" fill="teal"/>')
    page.append("</svg><h2>События</h2><ol>")
    for item in events:
        if item.get("gap_s"):
            page.append(f"<li>Пробел {item['gap_s']} с</li>")
        page.append(
            "<li>"
            + escape(
                " · ".join(
                    map(
                        str,
                        [
                            item["ts"],
                            item["operation"],
                            item["ms"],
                            item["status"],
                            item["code"] or "",
                        ],
                    )
                )
            )
            + "</li>"
        )
    return "".join(page + ["</ol></html>"])


def hold_gateway(profile, pause):
    import assist
    if profile not in assist.CLOUD:
        raise ValueError("Неизвестный шлюз")
    with s.db(True) as c:
        if pause:
            c.execute("INSERT OR IGNORE INTO gateway_hold VALUES(?)",(profile,))
        else:
            c.execute("DELETE FROM gateway_hold WHERE profile=?",(profile,))
        active=c.execute("SELECT count(*) FROM jobs WHERE provider=? AND status='running'",(profile,)).fetchone()[0]
        return dict(profile=profile,paused=pause,running=active,can_stop=pause and not active)


def paused_providers(c):
    # A 60-second hold never automatically retries a request already dispatched.
    import assist

    result = []
    held={name for name, in c.execute("SELECT profile FROM gateway_hold")}
    for key in sorted(assist.CLOUD):
        if key in held:
            result.append(key)
            continue
        rows = c.execute(
            "SELECT status,answer,updated FROM jobs WHERE provider=? AND status IN ('failed','done','expired') ORDER BY updated DESC,rowid DESC LIMIT 3",
            (key,),
        ).fetchall()
        if (
            len(rows) == 3
            and rows[0]["updated"] > s.now() - 60
            and rows[-1]["updated"] > s.now() - 240
            and rows[0]["status"] != "done"
            and all(
                (r["status"], r["answer"]) == (rows[0]["status"], rows[0]["answer"])
                for r in rows
            )
            and (
                rows[0]["status"] == "expired"
                or rows[0]["answer"].startswith(
                    ("Ошибка исполнителя", "Время ожидания")
                )
            )
        ):
            result.append(key)
    return result


def help_for(code):
    with s.db() as c:
        item = c.execute(
            "SELECT text FROM advice WHERE code=? AND until>?", (code, s.now())
        ).fetchone()
        return item[0] if item else None


def duration(windows):
    """Union of over-threshold periods, in the input time units."""
    total=0
    last=None
    for start,end in sorted(windows):
        if end<start:
            raise ValueError("Проверьте границы интервалов")
        total+=max(0,end-max(start,last if last is not None else start))
        last=max(end,last if last is not None else end)
    return total


def exercise(stages, project_bytes, budget, p95_limit=2000):
    """Each request must have a duration in ms or null if it did not complete."""
    from statistics import median
    import math

    if not stages or min(project_bytes,budget,p95_limit)<=0:
        raise ValueError("Нужны размеры проекта, память и предел задержки")
    supported=0
    results=[]
    for stage in stages:
        total=stage["users"]
        if stage["bytes"]!=project_bytes or total<1:
            raise ValueError("Нужна одинаковая непустая работа во всех заездах")
        summary={}
        valid=True
        for operation,samples in stage["requests"].items():
            if operation not in ("login","save","read","history","import","before","during","after","timer"):
                raise ValueError("Неизвестный тип операции")
            completed=sorted(x for x in samples if isinstance(x,(int,float)) and not isinstance(x,bool)
                             and math.isfinite(x) and x>=0)
            if not samples:
                raise ValueError("Укажите null для оборванной операции")
            p95=completed[math.ceil(.95*len(completed))-1] if completed else None
            summary[operation]=dict(count=len(samples),success=len(completed)/len(samples),
                                    median=median(completed) if completed else None,p95=p95)
            valid=valid and len(completed)==len(samples) and p95<=p95_limit
        # A pair of consecutive samples is needed to admit another stage.
        recovery=stage.get("recovery",[])
        idle=len(recovery)>=2 and all(m<=stage["base"] and not q for m,q in recovery[-2:])
        headroom=budget-stage["memory"]
        valid=bool(valid and summary and idle and headroom>0)
        if valid:
            supported=max(supported,total)
        results.append(dict(summary,users=total,idle=idle,headroom=headroom,
                            proceed=valid,over_ms=duration(stage.get("over",[]))))
    return dict(supported=supported,stages=results)
