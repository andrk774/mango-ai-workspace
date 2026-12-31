"""Offline checks on a bounded JSON document. No project code is imported or run."""

import argparse, ast, collections, decimal, difflib, hashlib, json, math, posixpath, re
import sqlite3, sys, subprocess
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit
import bridge


def foreign_keys(sql):
    db = sqlite3.connect(":memory:")
    # Only table definitions, no SQL that can access databases on disk.
    try:
        db.enable_load_extension(False) if hasattr(
            db, "enable_load_extension"
        ) else None
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 256)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 120000)

        def allow(code, a, b, *_):
            return (
                sqlite3.SQLITE_OK
                if code
                in (
                    sqlite3.SQLITE_CREATE_TABLE,
                    sqlite3.SQLITE_CREATE_INDEX,
                    sqlite3.SQLITE_READ,
                    sqlite3.SQLITE_INSERT,
                    sqlite3.SQLITE_UPDATE,
                    sqlite3.SQLITE_REINDEX,
                )
                else sqlite3.SQLITE_DENY
            )

        db.set_authorizer(allow)
        segment = []
        for ch in sql + ";":
            segment.append(ch)
            if ch == ";" and sqlite3.complete_statement("".join(segment)):
                statement = "".join(segment).strip()
                segment = []
                if statement == ";":
                    continue
                if not re.match(r"(?is)^CREATE\s+TABLE\s+", statement):
                    raise ValueError("Разрешены только CREATE TABLE")
                db.execute(statement)
        if "".join(segment).strip():
            raise ValueError("Незавершённый SQL")
        db.set_authorizer(None)
        result = []
        for (name,) in db.execute("select name from sqlite_schema where type='table'"):
            required = dict(
                db.execute('select name,"notnull" from pragma_table_info(?)', (name,))
            )
            for key, dest, column, ref in db.execute(
                'select id,"table","from","to" from pragma_foreign_key_list(?)', (name,)
            ):
                result.append(
                    f"{name}.{column} {'обязательно' if required.get(column) else 'допускает NULL'} → {dest}.{ref or 'PK'} (FK {key})"
                )
        return result
    finally:
        db.close()


def precision(rows):
    if not all(
        isinstance(s, str) and re.fullmatch(r"[+-]?\d{1,80}(?:\.\d{1,80})?", s)
        for s in rows
    ):
        raise ValueError("Укажите числа строками")
    with sqlite3.connect(":memory:") as db:
        db.execute("create table trial(v REAL)")
        db.executemany("insert into trial values(?)", [(s,) for s in rows])
        return [
            {
                "input": a,
                "actual": str(decimal.Decimal.from_float(b)),
                "loss": decimal.Decimal.from_float(b) != decimal.Decimal(a),
            }
            for a, (b,) in zip(rows, db.execute("select v from trial order by rowid"))
        ]


def python_parameters(text, exclude=()):
    result = []
    for fn in ast.walk(ast.parse(text)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        used = {
            n.id
            for node in fn.body
            for n in ast.walk(node)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        }
        a = fn.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg]:
            if (
                arg
                and arg.arg not in used
                and arg.arg not in exclude
                and arg.arg not in ("self", "cls")
            ):
                result.append([fn.name, arg.arg, arg.lineno, arg.col_offset + 1])
    return result


def numeric(value, spec):
    if not re.fullmatch(r"[<>=^]?[+ -]?0?\d{0,3}(?:\.\d{1,2})?[fFeEgG%]?", spec):
        raise ValueError("Неверный формат")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Нужно конечное число")
    return "|" + format(number, spec) + "|"


def contracts(spec, method, path, status="200", example=None):
    for route, verbs in spec["paths"].items():
        if len(route) > 512:
            raise ValueError("Длинный маршрут")
        if len(route.split("/")) != len(path.split("/")):
            continue
        if any(
            not (p == v or (re.fullmatch(r"\{[\w-]+\}", p) and v))
            for p, v in zip(route.split("/"), path.split("/"))
        ):
            continue
        media = verbs[method.lower()]["responses"][str(status)]["content"][
            "application/json"
        ]
        return {
            "status": int(status),
            "body": media["example"]
            if not example
            else media["examples"][example]["value"],
        }
    raise ValueError("Нет маршрута в контракте")


def routes(text):
    calls = []
    for m in re.finditer(
        r"\b(fetch|(?:axios|requests|client)\.(?:get|put|patch|post|delete))\s*\(",
        text,
        re.I,
    ):
        args = text[m.end() : m.end() + 768]
        lit = re.match(r"""\s*(['"\x60])([^"'\x60\n]*)\1\s*(?=[,)])""", args)
        method = m[1].split(".")[-1].upper()
        if method == "FETCH":
            override = re.search(
                r"""\bmethod\s*:\s*['"]([A-Za-z]+)""", args.split(")", 1)[0]
            )
            method = (
                override[1].upper()
                if override
                else "?"
                if "method" in args.split(")", 1)[0]
                else "GET"
            )
        calls.append(
            [
                method,
                urlsplit(lit[2]).path if lit and "${" not in lit[2] else "?",
                text.count("\n", 0, m.start()) + 1,
            ]
        )
    return calls


def merge(original, now, approved):
    result = {}
    check = []
    for key, value in now.items():
        if (
            key in approved
            and original.get(key) == value
            and sorted(re.findall(r"\{[\w.]+\}", approved[key]))
            == sorted(re.findall(r"\{[\w.]+\}", value))
        ):
            result[key] = approved[key]
        else:
            check.append(key)
    return {"translations": result, "review": check}


class Buttons(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []
        self.parts = None

    def handle_starttag(self, tag, attrs):
        if tag == "button" and not {"data-i18n", "data-key"}.intersection(dict(attrs)):
            self.line = self.getpos()[0]
            self.parts = []

    def handle_data(self, text):
        if self.parts is not None:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == "button" and self.parts:
            self.found.append((self.line, "".join(self.parts).strip()))
            self.parts = None


def labels(templates):
    rows = []
    for path, t in templates.items():
        parser = Buttons()
        parser.feed(t)
        parser.close()
        rows.extend(
            [path, n, text] for n, text in parser.found if text and "{{" not in text
        )
    return rows


def flaky(history):
    groups = collections.defaultdict(list)
    for run in history:
        for key, value in run["tests"].items():
            if value in ("pass", "fail"):
                groups[(run["sha256"], key)].append(value)
    return [
        [
            sha,
            key,
            len(states),
            sum(a != b for a, b in zip(states, states[1:])),
            states.count("fail") / len(states),
        ]
        for (sha, key), states in groups.items()
        if len(set(states)) > 1
    ]


def gaps(before, after, coverage):
    if hashlib.sha256(after.encode()).hexdigest() != coverage["sha256"]:
        raise ValueError("Чужой отчёт покрытия")
    if len(before) + len(after) > 100000:
        raise ValueError("Слишком большой файл")
    uncovered = set(coverage["missing_lines"])
    return [
        n
        for op, _, _, i, j in difflib.SequenceMatcher(
            None, before.splitlines(), after.splitlines()
        ).get_opcodes()
        if op in ("insert", "replace")
        for n in range(i + 1, j + 1)
        if n in uncovered
    ]


def shrink(value, generator):
    if len(value) > 256:
        raise ValueError("Пример до 256 символов")
    fn = {"json": json.loads, "int": int}[generator]

    def outcome(s):
        try:
            fn(s)
        except json.JSONDecodeError as e:
            return e.msg
        except ValueError:
            return "не целое"

    failure = outcome(value)
    if not failure:
        raise ValueError("Пример проходит")
    while True:
        shorter = next(
            (
                value[:i] + value[i + 1 :]
                for i in range(len(value))
                if outcome(value[:i] + value[i + 1 :]) == failure
            ),
            None,
        )
        if shorter is None:
            return [value, failure]
        value = shorter


def dependencies(lock, target, paths):
    packages = lock["packages"]
    if len(packages) > 10000:
        raise ValueError("Слишком много пакетов")
    pending = collections.deque([("", [])])
    chains = []
    issues = set()
    count = 0
    while pending:
        count += 1
        if count > 50000:
            raise ValueError("Слишком много путей")
        key, steps = pending.popleft()
        node = packages[key]
        links = {**node.get("dependencies", {}), **node.get("optionalDependencies", {})}
        if not key:
            links.update(node.get("devDependencies", {}))
        for name, version in links.items():
            if version.startswith(("file:", "link:")):
                rel = posixpath.normpath(posixpath.join(key, version.split(":", 1)[1]))
                if (
                    "\\" in rel
                    or rel.startswith(("/", "../"))
                    or rel == ".."
                    or rel not in paths
                    and rel + "/package.json" not in paths
                ):
                    issues.add((key, name, rel))
            if name in steps:
                continue
            if name == target:
                chains.append([*steps, name])
                continue
            parent = key
            while True:
                entry = posixpath.join(parent, "node_modules", name)
                if entry in packages:
                    pending.append((entry, steps + [name]))
                    break
                if not parent:
                    break
                parent = (
                    parent.rsplit("/node_modules/", 1)[0]
                    if "/node_modules/" in parent
                    else ""
                )
    return dict(chains=chains, unavailable=sorted(issues))


def compatibility(text):
    if len(text) > 200000:
        raise ValueError("Слишком большой файл")
    reports = []
    for interpreter in dict.fromkeys([sys.executable, "/usr/bin/python3"]):
        r = subprocess.run(
            [
                interpreter,
                "-I",
                "-B",
                "-c",
                """import sys
print(sys.version.split()[0])
try:compile(sys.stdin.read(),"<copy>","exec")
except SyntaxError as e:print(e.lineno,e.msg)""",
            ],
            input=text,
            text=True,
            capture_output=True,
            timeout=5,
            check=True,
        )
        reports.append(r.stdout.splitlines())
    return reports


def selection(text, digest, start, end):
    if digest != hashlib.sha256(
        text.encode()
    ).hexdigest() or not 0 <= start <= end <= len(text):
        raise ValueError("Проверьте версию или выделение")

    def point(idx):
        left = text[:idx]
        return dict(
            line=left.count("\n"),
            character=len(left.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2,
        )

    return dict(start=point(start), end=point(end))


def fixed(history):
    opened = {}
    closed = []
    for report in history:
        if not report.get("complete"):
            continue
        if not report["version"]:
            raise ValueError("Нет версии")
        findings = set(report["fingerprints"])
        for key in opened.keys() - findings:
            closed.append([key, opened.pop(key), report["version"]])
        for key in findings:
            opened.setdefault(key, report["version"])
    return closed


CHECKS = {
    fn.__name__: fn
    for fn in (
        foreign_keys,
        precision,
        python_parameters,
        numeric,
        contracts,
        routes,
        merge,
        labels,
        flaky,
        gaps,
        shrink,
        dependencies,
        compatibility,
        selection,
        fixed,
    )
}
if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("check", choices=CHECKS)
    p.add_argument("document", type=Path)
    a = p.parse_args()
    try:
        print(
            json.dumps(
                CHECKS[a.check](**bridge.local_json(a.document)),
                ensure_ascii=False,
                indent=2,
            )
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        AttributeError,
        sqlite3.Error,
        RecursionError,
    ) as exc:
        raise SystemExit("Проверьте входные данные · " + type(exc).__name__) from None
