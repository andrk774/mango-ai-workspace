"""Per-version collaboration within an existing project. No new access tokens."""

import json
import difflib
import re
import secrets
from collections import Counter
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

import files
import store as s


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rev: int = Field(gt=0, lt=2**31)
    action: Literal[
        "open",
        "progress",
        "conflict",
        "present",
        "read",
        "search",
        "timeline",
        "changes",
        "inverse",
    ]
    target: int = Field(default=0, ge=0, lt=2**31)
    verdict: Literal["pending", "approve", "change"] = "pending"
    # A restore can replace all files in a full snapshot.
    checked: list[str] = Field(default_factory=list, max_length=2 * files.COUNT)
    note: str = Field(default="", max_length=600)
    path: str = Field(default="", max_length=240)
    line: int = Field(default=1, ge=1, le=262145)
    serial: int = Field(default=0, ge=0, lt=2**31)


def register(app, prefix):
    @app.post(prefix + "/room")
    def room(req: Request, pid: str, d: Review):
        writing = d.action in {"progress", "conflict", "present"}
        with s.db(writing) as c:
            user = s.user(c, req)
            p = s.role(c, user, pid, "read", d.rev if writing else None)
            owner = p["role"] == "owner"
            archived = bool(s.policy(c, pid).get("archived"))
            if writing and archived:
                s.error("Проект в архиве. Доступен только просмотр.", 403)
            if d.action == "timeline":
                s.role(c, user, pid, "read", d.rev)
                return dict(rows=timeline(c, pid, d.rev, user, owner))
            if d.action in {"changes", "inverse"}:
                s.role(c, user, pid, "read", d.rev)
                if not 1 < d.target <= d.rev:
                    s.error("Выберите версию со смежным снимком")
                before = s.read(c, pid, d.target - 1)
                after = s.read(c, pid, d.target)
                if d.action == "changes":
                    delta = []
                    for path in sorted(before.keys() | after.keys()):
                        if before.get(path) == after.get(path):
                            continue
                        if path not in before or path not in after:
                            delta.append(
                                dict(
                                    path=path,
                                    kind="Добавлен" if path in after else "Удалён",
                                )
                            )
                        elif (
                            len(before[path]) + len(after[path]) > 100000
                            or before[path].count("\n") + after[path].count("\n") > 5900
                        ):
                            delta.append(dict(path=path, kind="Крупный файл"))
                        else:
                            delta.append(
                                dict(
                                    path=path,
                                    kind="Изменён",
                                    **compare_file(before[path], after[path]),
                                )
                            )
                    return dict(changes=delta)
                s.role(c, user, pid, "edit", d.rev)
                s.editable(c, pid, user, [d.path])
                now = s.read(c, pid, d.rev)
                if not all(d.path in data for data in (now, before, after)):
                    s.error("Для отмены нужен существующий файл во всех трёх снимках")
                return dict(
                    text=reverse_file(before[d.path], after[d.path], now[d.path])
                )
            if d.action == "read":
                result = c.execute(
                    "SELECT rev,path,line FROM presentations WHERE project=?", (pid,)
                ).fetchone()
                if not result:
                    return dict(active=False)
                text = s.read(c, pid, result["rev"])[result["path"]].split("\n")
                line = result["line"] - 1
                return dict(
                    active=True,
                    **dict(result),
                    excerpt=[
                        dict(line=i + 1, text=text[i][:500])
                        for i in range(max(0, line - 4), min(line + 5, len(text)))
                    ],
                )
            if d.action == "search":
                if not d.note:
                    s.error("Введите фрагмент")
                matches = []
                for (version,) in c.execute(
                    "SELECT rev FROM versions WHERE project=? ORDER BY rev DESC", (pid,)
                ):
                    for name, body in s.read(c, pid, version).items():
                        at = body.find(d.note)
                        if at >= 0:
                            matches.append(
                                dict(
                                    path=name,
                                    line=body.count("\n", 0, at) + 1,
                                    version=version,
                                )
                            )
                            break
                    if len(matches) >= 10:
                        break
                return dict(matches=matches)
            target = d.target or d.rev
            current = s.read(c, pid, target)
            if d.action == "present":
                if p["role"] == "read":
                    s.error("Показ доступен редактору", 403)
                if d.path not in current or d.line > current[d.path].count("\n") + 1:
                    s.error("Проверьте файл и номер строки")
                c.execute(
                    "INSERT OR REPLACE INTO presentations VALUES(?,?,?,?,?)",
                    (pid, target, user, d.path, d.line),
                )
                return {"ok": True}
            old = target - 1 if target > 1 else None
            gap = bool(
                old
                and not c.execute(
                    "SELECT 1 FROM versions WHERE project=? AND rev=?", (pid, old)
                ).fetchone()
            )
            if gap and writing:
                s.error(
                    "Предыдущий снимок удалён. Нельзя проверить состав изменений.", 409
                )
            # Never present accumulated changes across a retention gap as a
            # single author's work. Older reviews remain available for reading.
            prior = current if gap else s.read(c, pid, old) if old else {}
            author = c.execute(
                "SELECT author FROM versions WHERE project=? AND rev=?", (pid, target)
            ).fetchone()[0]
            counts = Counter()
            changes = []
            classes = {}
            limited = False
            for name in sorted(prior.keys() | current.keys()):
                if current.get(name) == prior.get(name):
                    continue
                kind = (
                    "документация"
                    if name.endswith((".md", ".rst", ".txt"))
                    else "тесты"
                    if re.search(r"(^|/)(tests?/|test_)|[.]test[.]", name)
                    else "генерация"
                    if name.endswith((".lock", "-lock.json", ".min.js"))
                    or name.startswith("dist/")
                    else "код"
                )
                counts[kind] += 1
                changes.append(
                    dict(path=name, category=kind, deleted=name not in current)
                )
                a, b = (
                    prior.get(name, "").splitlines(),
                    current.get(name, "").splitlines(),
                )
                if len(a)+len(b)<=6000:
                    pairs=[(i,j,u,v) for op,i,j,u,v in difflib.SequenceMatcher(None,a,b).get_opcodes() if op=="replace"]
                elif len(a)==len(b):
                    pairs=[(0,len(a),0,len(b))]
                else:
                    # Do not guess correspondence in a huge shifted file.
                    limited=True
                    pairs=[]
                for start,end,new,stop in pairs:
                    for i, (left, right) in enumerate(zip(a[start:end],b[new:stop]),new+1):
                        if (left,right) not in classes and len(classes)>=5000:
                            limited=True
                            continue
                        if left != right:
                            key = (left, right)
                            n, example = classes.get(key, (0, None))
                            classes[key] = (
                                n + 1,
                                example
                                if secrets.randbelow(n + 1)
                                else dict(path=name,line=i,before=left[:150],after=right[:150],shortened=max(len(left),len(right))>150),
                            )
            if writing:
                if d.action == "progress":
                    if author == user and d.verdict != "pending":
                        s.error("Автор не может дать независимое заключение", 403)
                    if set(d.checked) - {v["path"] for v in changes}:
                        s.error("Выберите изменённые файлы")
                    if d.verdict == "approve" and len(set(d.checked)) != len(changes):
                        s.error("Для одобрения просмотрите все изменённые файлы")
                    if d.verdict == "change" and not d.note:
                        s.error("Укажите, что нужно исправить")
                if d.action == "conflict" and not d.note:
                    s.error("Укажите причину для владельца")
                files.check_secrets(d.note)
                serial = c.execute(
                    "SELECT serial,verdict,note FROM reviews WHERE project=? AND rev=? AND reviewer=?",
                    (pid, target, user),
                ).fetchone()
                if (serial[0] if serial else 0) != d.serial:
                    s.error("Рецензия уже изменена. Откройте её заново.", 409)
                if (
                    serial
                    and serial["verdict"] == "conflict"
                    and d.action == "progress"
                    and serial["note"]
                    and serial["note"] in d.note
                ):
                    s.error(
                        "Для группы напишите отдельный комментарий без закрытой причины."
                    )
                c.execute(
                    "INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        target,
                        user,
                        d.serial + 1,
                        "conflict" if d.action == "conflict" else d.verdict,
                        d.note,
                        json.dumps(d.checked if d.action != "conflict" else []),
                        s.now(),
                    ),
                )
            reviews = []
            voted = set()
            for record in c.execute(
                "SELECT * FROM reviews WHERE project=? AND rev=? ORDER BY ts DESC",
                (pid, target),
            ):
                mine = record["reviewer"] == user
                conflict = record["verdict"] == "conflict"
                if conflict and not (mine or owner):
                    continue
                if record["reviewer"] != author and not conflict:
                    voted.add(record["verdict"])
                reviews.append(
                    dict(
                        mine=mine,
                        serial=record["serial"],
                        verdict=record["verdict"],
                        note=record["note"],
                        checked=json.loads(record["checked"]),
                        reviewer=record["reviewer"] if owner and conflict else None,
                    )
                )
            agenda = (
                [v["note"] for v in reviews if v["verdict"] == "change"]
                if {"approve", "change"} <= voted
                else []
            )
            return dict(
                rev=target,
                base=None if gap else old,
                baseMissing=gap,
                readOnly=archived or gap,
                canVote=author != user and not gap and not archived,
                canPresent=p["role"] != "read" and not archived,
                files=changes,
                limitedSamples=limited,
                samples=[dict(**loc, count=n) for n, loc in classes.values() if n > 1],
                delegates=[dict(x) for x in c.execute("SELECT reviewer,replacement FROM delegates WHERE project=? AND rev=?",(pid,target))] if owner else [],
                counts=counts,
                reviews=reviews,
                agenda=agenda,
                approvals=c.execute(
                    "SELECT count(*) FROM reviews WHERE project=? AND rev=? AND verdict='approve' AND reviewer<>?",
                    (pid, target, author),
                ).fetchone()[0],
            )


def timeline(c, pid, rev, user, owner):
    """Summaries only. Do not infer deltas when the predecessor expired."""
    rows = []
    previous = None
    for number, ts in c.execute(
        "SELECT rev,ts FROM versions WHERE project=? ORDER BY rev", (pid,)
    ):
        current = s.read(c, pid, number)
        previous = (
            previous
            if rows and rows[-1]["rev"] + 1 == number
            else {}
            if number == 1
            else None
        )
        folders = Counter()
        if previous is not None:
            for name in current.keys() | previous.keys():
                if current.get(name) != previous.get(name):
                    folders[name.split("/")[0] + "/" if "/" in name else "В корне"] += 1
        reviews = c.execute(
            """SELECT COUNT(*) FROM reviews WHERE project=? AND rev=?
             AND (verdict<>'conflict' OR reviewer=? OR ?)""",
            (pid, number, user, owner),
        ).fetchone()[0]
        speaker = c.execute(
            "SELECT 1 FROM presentations WHERE project=? AND rev=?", (pid, number)
        ).fetchone()
        marked = c.execute(
            "SELECT 1 FROM marks WHERE project=? AND rev=?", (pid, number)
        ).fetchone()
        rows.append(
            dict(
                rev=number,
                ts=ts,
                folders=folders if previous is not None else None,
                reviews=reviews,
                presentation=bool(speaker),
                expires=1 < number <= rev - 29 and not marked,
            )
        )
        previous = current
    return rows[::-1]


def reverse_file(original, edited, now):
    """Only reverse hunks still present in the working copy. Reject ambiguous matches."""
    import difflib

    if edited == original:
        s.error("В этой версии файл не менялся")
    if now == edited:
        return original
    if sum(map(len, (original, edited, now))) > 100000:
        s.error("Для большого файла сравните снимки вручную")
    a, b, z = [x.splitlines(keepends=True) for x in (original, edited, now)]
    if max(len(a), len(b), len(z)) > 1500:
        s.error("Слишком много строк для автоматической отмены")
    if len(a) == len(b) == len(z):
        changed = [i for i, line in enumerate(b) if a[i] != line]
        if any(z[i] != b[i] for i in changed):
            s.error("Обнаружено пересечение с более поздней правкой", 409)
        for i in changed:
            z[i] = a[i]
        return "".join(z)
    hunks = []
    for op, i, j, k, l in difflib.SequenceMatcher(
        None, a, b, autojunk=False
    ).get_opcodes():
        if op == "equal":
            continue
        start = max(0, k - 1)
        end = min(len(b), l + 1)
        needle = b[start:end]
        offsets = [
            idx
            for idx, line in enumerate(z)
            if needle and line == needle[0] and z[idx : idx + len(needle)] == needle
        ]
        if len(offsets) != 1:
            s.error("Фрагмент пересекается с другой правкой или повторяется", 409)
        at = offsets[0] + k - start
        if hunks and at < hunks[-1][1]:
            s.error("Порядок фрагментов изменился", 409)
        hunks.append((at, at + l - k, a[i:j]))
    for at, end, patch in reversed(hunks):
        z[at:end] = patch
    return "".join(z)


def compare_file(before, after):
    from collections import Counter

    left, right = before.splitlines(), after.splitlines()
    if len(left) + len(right) > 6000 or len(before) + len(after) > 100000:
        s.error("Для такого объёма используйте обычное сравнение")
    unique = Counter(left)
    freq = Counter(right)
    positions = {
        line: i
        for i, line in enumerate(right)
        if freq[line] == 1 and unique[line] == 1 and line.strip()
    }
    moves = []
    for i, line in enumerate(left[:-1]):
        j = positions.get(line)
        if j is None or i == j or (i and j and positions.get(left[i - 1]) == j - 1):
            continue
        length = 1
        while i + length < len(left) and positions.get(left[i + length]) == j + length:
            length += 1
        # A simple insertion shifts the offset without reversing any anchors.
        if length >= 2 and any((k < i and positions.get(v,-1)>=j+length) or
               (k>=i+length and 0<=positions.get(v,-1)<j) for k,v in enumerate(left)):
            moves.append([i + 1, j + 1, length])
    return dict(
        same=before == after,
        indent=[x.lstrip() for x in left] == [x.lstrip() for x in right],
        moves=moves[:50],
    )

class Assignment(BaseModel):
    rev:int=Field(gt=0,lt=2**31)
    reviewer:str
    replacement:str

def queue_routes(app,prefix):
    @app.post(prefix+"/assign")
    def assign(req:Request,pid:str,d:Assignment):
        with s.db(True) as c:
            s.role(c,s.user(c,req),pid,"owner",d.rev)
            s.role(c,d.replacement,pid,"read",d.rev)
            if not c.execute("SELECT 1 FROM reviews WHERE project=? AND rev=? AND reviewer=? AND verdict='conflict'",(pid,d.rev,d.reviewer)).fetchone():
                s.error("Отказ не найден",409)
            if c.execute("""SELECT 1 FROM versions WHERE project=? AND rev=? AND author=?
                  UNION SELECT 1 FROM reviews WHERE project=? AND rev=? AND reviewer=? AND verdict='conflict'""",(pid,d.rev,d.replacement)*2).fetchone():
                s.error("Участник не может проверить этот снимок",409)
            c.execute("INSERT OR REPLACE INTO delegates VALUES(?,?,?,?)",(pid,d.rev,d.reviewer,d.replacement))
            return {"ok":True}

    @app.get("/api/review-queue")
    def queue(req:Request):
        with s.db() as c:
            user=s.user(c,req)
            result=[]
            for p in c.execute("""SELECT p.* FROM projects p LEFT JOIN members m ON p.id=m.project AND m.name=?
               WHERE m.name IS NOT NULL OR p.owner=? ORDER BY updated DESC""",(user,user)):
                pid=p["id"]
                if not s.member_active(c,pid,user) or s.permissions(c,pid,user).get("snapshot") or s.policy(c,pid).get("archived"):
                    continue
                for row in c.execute("""SELECT v.rev,r.verdict,d.replacement FROM versions v
                    LEFT JOIN reviews r ON v.project=r.project AND v.rev=r.rev AND r.reviewer=?
                    LEFT JOIN (SELECT DISTINCT project,rev,replacement FROM delegates WHERE replacement=?) d
                      ON v.project=d.project AND v.rev=d.rev
                    WHERE v.project=? AND v.author<>? AND (r.verdict IS NULL OR r.verdict='pending')
                    AND (v.rev=? OR d.replacement IS NOT NULL)""",(user,user,pid,user,p["rev"])):
                    rev=row["rev"]
                    if rev>1 and not c.execute("SELECT 1 FROM versions WHERE project=? AND rev=?",(pid,rev-1)).fetchone():
                        continue
                    now=s.read(c,pid,rev)
                    old=s.read(c,pid,rev-1) if rev>1 else {}
                    result.append(dict(project=pid,title=p["title"],rev=rev,assigned=bool(row["replacement"]),
                        paths=sorted(k for k in now.keys()|old.keys() if now.get(k)!=old.get(k))))
            return result
