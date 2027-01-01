"""Read selected lock files and compare them with a local release catalogue.

Only pinned Python distributions and numeric Requires-Python clauses are
interpreted. No imports from projects, package installation or network access.
"""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tomllib
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?"
VERSION = r"[0-9][A-Za-z0-9.!+_-]{0,95}"
PYTHON = r"\d{1,3}(?:\.\d{1,3}){0,2}"
ARCH = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "aarch64": "aarch64",
    "arm64": "aarch64",
    "armv7l": "armv7l",
    "i686": "i686",
    "riscv64": "riscv64",
    "any": "any",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def normal(name):
    check(type(name) is str and re.fullmatch(NAME, name), "Некорректное имя пакета.")
    return re.sub(r"[-_.]+", "-", name).lower()


def architecture(s):
    check(isinstance(s, str) and s in ARCH, "Неизвестная архитектура.")
    return ARCH[s]


@contextmanager
def directory(path):
    """Walk supplied paths by directory descriptors. Do not follow symlinks."""
    path = Path(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor or ".", flags)
    try:
        for part in path.parts[1 if path.is_absolute() else 0 :]:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular(fd, name):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    check(stat.S_ISREG(info.st_mode), "Укажите обычный файл без символьной ссылки.")
    raw = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(raw, "rb") as stream:
        check(stat.S_ISREG(os.fstat(raw).st_mode), "Требуется обычный файл.")
        yield stream


def read_text(path):
    with directory(path.parent) as fd, regular(fd, path.name) as stream:
        raw = stream.read(MAX_BYTES + 1)
        check(len(raw) <= MAX_BYTES, "Входной файл больше 4 МиБ.")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("Требуется текст UTF-8.") from None


def pins(path, service, warnings):
    """Read this file only. A directory selects its requirements.txt."""
    path = Path(path)
    with directory(path.parent) as fd:
        if stat.S_ISDIR(
            os.stat(path.name or ".", dir_fd=fd, follow_symlinks=False).st_mode
        ):
            path = path / "requirements.txt"
    body = read_text(path)
    if path.name == "pyproject.toml":
        try:
            rows = tomllib.loads(body).get("project", {}).get("dependencies", [])
            check(isinstance(rows, list), "Проверьте зависимости pyproject.toml.")
        except (tomllib.TOMLDecodeError, AttributeError):
            raise ValueError("Некорректный pyproject.toml.") from None
    else:
        rows = body.splitlines()
    check(len(rows) <= 50000, "Максимум 50 000 записей зависимостей на проект.")
    found = {}
    for i, line in enumerate(rows, 1):
        check(isinstance(line, str), "Некорректная зависимость.")
        stripped = line.partition("#")[0].strip()
        if not stripped:
            continue
        m = re.fullmatch(
            rf"({NAME})(?:\[[a-zA-Z0-9._, -]+\])?\s*==\s*({VERSION})", stripped
        )
        if not m:
            warnings.append(
                f"{service}, запись {i} — вне поддерживаемых точных версий. Не обработана."
            )
            continue
        key = normal(m[1])
        check(
            key not in found or found[key] == m[2],
            f"Разные версии пакета {key} в проекте {service}.",
        )
        found[key] = m[2]
    if not found:
        warnings.append(f"{service} — точные версии отсутствуют.")
    return found


def numeric(s):
    check(
        isinstance(s, str) and re.fullmatch(PYTHON, s, re.ASCII),
        "Ожидается числовая версия Python.",
    )
    raw = tuple(map(int, s.split(".")))
    return raw + (0,) * (3 - len(raw))


def matches(spec, target):
    """Three-valued conjunction. An unsupported clause cannot prove a pass."""
    if spec is None or spec == "":
        return None
    check(
        isinstance(spec, str) and len(spec) <= 256, "Некорректное ограничение Python."
    )
    result = True
    for token in spec.split(","):
        m = re.fullmatch(
            rf"\s*(<=|>=|==|!=|<|>|~=)\s*({PYTHON})(\.\*)?\s*", token, re.ASCII
        )
        if not m:
            result = None
            continue
        op, raw, wild = m.groups()
        expected = numeric(raw)
        length = raw.count(".") + 1
        if wild and op in ("==", "!="):
            ok = (target[:length] == expected[:length]) == (op == "==")
        elif wild or (op == "~=" and length < 2):
            result = None
            continue
        elif op == "~=":
            ok = target >= expected and target[: length - 1] == expected[: length - 1]
        else:
            ok = {
                "<": target < expected,
                "<=": target <= expected,
                ">": target > expected,
                ">=": target >= expected,
                "==": target == expected,
                "!=": target != expected,
            }[op]
        if not ok:
            return False
    return result


def unique(items):
    row = {}
    for k, v in items:
        check(k not in row, "Повтор поля в каталоге.")
        row[k] = v
    return row


def catalogue(path):
    try:
        doc = json.loads(read_text(Path(path)), object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("Некорректный JSON каталога.") from None
    check(
        type(doc) is dict
        and set(doc) == {"schema", "releases"}
        and type(doc["schema"]) is int
        and doc["schema"] == 1
        and type(doc["releases"]) is list,
        "Требуется каталог schema 1 и список releases.",
    )
    index = {}
    files = set()
    for i, row in enumerate(doc["releases"], 1):
        err = f"Проверьте выпуск {i}."
        check(
            type(row) is dict
            and set(row)
            <= {"name", "version", "requires_python", "released", "builds"},
            err,
        )
        name = normal(row.get("name"))
        version = row.get("version")
        check(
            isinstance(version, str)
            and re.fullmatch(VERSION, version)
            and (name, version) not in index,
            err,
        )
        constraint = row.get("requires_python")
        check(
            constraint is None
            or (
                isinstance(constraint, str)
                and len(constraint) <= 256
                and all(c.isprintable() for c in constraint)
            ),
            err,
        )
        day = row.get("released")
        if day is not None:
            try:
                check(
                    isinstance(day, str) and date.fromisoformat(day).isoformat() == day,
                    err,
                )
            except ValueError:
                raise ValueError(err) from None
        builds = row.get("builds", [])
        check(type(builds) is list, err)
        for build in builds:
            check(
                type(build) is dict
                and {"file", "arch", "bytes"}
                <= set(build)
                <= {"file", "arch", "bytes", "sha256"},
                err,
            )
            filename = build["file"]
            check(
                type(filename) is str
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,199}", filename)
                and filename.casefold() not in files,
                err,
            )
            files.add(filename.casefold())
            build["arch"] = architecture(build["arch"])
            check(type(build["bytes"]) is int and 0 < build["bytes"] <= 2**53, err)
            if "sha256" in build:
                check(
                    type(build["sha256"]) is str
                    and re.fullmatch("[0-9a-f]{64}", build["sha256"]),
                    err,
                )
        index[name, version] = row
    return index


def local_file(fd, build):
    try:
        with regular(fd, build["file"]) as f:
            if os.fstat(f.fileno()).st_size != build["bytes"]:
                return "size_mismatch"
            if "sha256" not in build:
                return "size_only"
            if hashlib.file_digest(f, "sha256").hexdigest() != build["sha256"]:
                return "hash_mismatch"
            return "verified"
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "unsafe_or_unreadable"


def evaluate(projects, catalog, archives, python, arch, as_of):
    """Report one archive per unique pinned release and target architecture."""
    target = numeric(python)
    check(python.count(".") >= 1, "Укажите минимум две части версии Python.")
    arch = architecture(arch)
    check(arch != "any", "Укажите архитектуру целевой машины.")
    warnings = []
    owners = defaultdict(list)
    versions = defaultdict(dict)
    services = set()
    for service, path in projects:
        check(len(services) < 64, "За один раз можно проверить до 64 проектов.")
        check(
            re.fullmatch(NAME, service) and service not in services,
            "Проверьте уникальные имена проектов.",
        )
        services.add(service)
        for name, ver in pins(path, service, warnings).items():
            owners[name, ver].append(service)
            versions[name][service] = ver
    index = catalogue(catalog)
    rows = []
    totals = {"available_bytes": 0, "missing_bytes": 0, "unknown_sizes": 0}
    with directory(archives) as fd:
        for (name, ver), projects_for_pin in sorted(owners.items()):
            meta = index.get((name, ver), {})
            supported = matches(meta.get("requires_python"), target)
            day = meta.get("released")
            age_days = (as_of - date.fromisoformat(day)).days if day else None
            if age_days is not None and age_days < 0:
                warnings.append(f"{name}=={ver} — выпуск позже даты проверки.")
                age_days = None
            row = {
                "name": name,
                "version": ver,
                "projects": sorted(projects_for_pin),
                "in_catalog": bool(meta),
                "released": day,
                "age_days": age_days,
                "requires_python": meta.get("requires_python"),
                "python": {True: "compatible", False: "blocked", None: "unknown"}[
                    supported
                ],
            }
            candidates = []
            local_arch = set()
            supplied = set()
            problems = []
            for b in meta.get("builds", []):
                supplied.add(b["arch"])
                state = local_file(fd, b)
                available = state in {"verified", "size_only"}
                if available:
                    local_arch.add(b["arch"])
                elif state != "missing":
                    problems.append({"file": b["file"], "issue": state})
                if b["arch"] in {arch, "any"}:
                    candidates.append(
                        (
                            not available,
                            state != "verified",
                            b["bytes"],
                            b["file"],
                            state,
                        )
                    )
            row.update(
                local_arches=sorted(local_arch),
                catalog_arches=sorted(supplied),
                issues=problems,
            )
            if candidates:
                missing, _, size, filename, state = min(candidates)
                totals["missing_bytes" if missing else "available_bytes"] += size
                row.update(
                    file=filename,
                    bytes=size,
                    state=state,
                    architecture="missing_local" if missing else "available",
                )
            else:
                totals["unknown_sizes"] += 1
                row.update(
                    file=None,
                    bytes=None,
                    state="unknown",
                    architecture="missing_variant" if supplied else "unknown",
                )
            rows.append(row)
    rows.sort(
        key=lambda x: (
            x["age_days"] is None,
            x["released"] or "",
            x["name"],
            x["version"],
        )
    )
    differences = {
        k: v for k, v in sorted(versions.items()) if len(set(v.values())) > 1
    }
    review = bool(
        warnings
        or differences
        or not rows
        or any(
            r["python"] != "compatible"
            or r["architecture"] != "available"
            or r["age_days"] is None
            or r["issues"]
            for r in rows
        )
    )
    return {
        "python": python,
        "arch": arch,
        "as_of": as_of.isoformat(),
        "totals": totals,
        "differences": differences,
        "packages": rows,
        "warnings": warnings,
        "review": review,
    }


def human(result):
    print(f"Python {result['python']} · {result['arch']} · {result['as_of']}")
    python_labels = {
        "compatible": "подходит",
        "blocked": "НЕ ПОДХОДИТ",
        "unknown": "нет заключения",
    }
    arch_labels = {
        "missing_variant": "отсутствует сборка в каталоге",
        "missing_local": "нужен локальный архив",
        "available": "найдена сборка",
        "unknown": "архитектура неизвестна",
    }
    states = {
        "verified": "проверен SHA-256",
        "size_only": "проверен только размер",
        "missing": "файл отсутствует",
        "size_mismatch": "размер отличается",
        "hash_mismatch": "SHA-256 отличается",
        "unsafe_or_unreadable": "нельзя безопасно прочитать",
        "unknown": "нет сведений",
    }
    for r in result["packages"]:
        stamp = (
            f"{r['released']} · {r['age_days']} дн."
            if r["age_days"] is not None
            else "дата неизвестна"
        )
        print(f"\n{r['name']}=={r['version']} · {', '.join(r['projects'])} · {stamp}")
        print(f"  Python {r['requires_python'] or '—'} · {python_labels[r['python']]}")
        print(
            f"  {arch_labels[r['architecture']]} · локально {', '.join(r['local_arches']) or '—'}"
        )
        if r["file"]:
            print(f"  {r['file']} · {r['bytes']} байт · {states[r['state']]}")
        for item in r["issues"]:
            print(f"  ! {item['file']} · {states[item['issue']]}")
    for k, v in result["differences"].items():
        print(
            f"\nРазные версии {k} · "
            + ", ".join(f"{service}={pin}" for service, pin in sorted(v.items()))
        )
    for w in result["warnings"]:
        print(f"! {w}")
    totals = result["totals"]
    print(
        f"\nНа диске {totals['available_bytes']} байт · не хватает {totals['missing_bytes']} байт · без оценки размера {totals['unknown_sizes']}"
    )
    print(
        "Нужна сверка."
        if result["review"]
        else "В рамках проверенных условий замечаний нет."
    )


def package_info(data, targets=()):
    """Read an in-memory text snapshot, never import modules or run builds."""
    import ast

    root = tomllib.loads(data.get("pyproject.toml", ""))
    meta = root.get("project", {})
    if not isinstance(meta, dict):
        raise ValueError("Проверьте раздел project")
    issues = []
    modules = {}
    public = {}
    imports = set()
    for path, body in data.items():
        if not path.endswith(".py"):
            continue
        module = (
            path.removeprefix("src/")[:-3].replace("/", ".").removesuffix(".__init__")
        )
        try:
            tree = ast.parse(body)
        except SyntaxError:
            issues.append(path + " · ошибка синтаксиса")
            continue
        modules[module] = {
            n.name
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(x.name.split(".")[0] for x in node.names)
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imports.add(node.module.split(".")[0])
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
            ):
                if isinstance(node.value, (ast.List, ast.Tuple)) and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str)
                    for e in node.value.elts
                ):
                    public[module] = [e.value for e in node.value.elts]
    for name in sorted(imports & sys.stdlib_module_names & modules.keys()):
        issues.append(name + " · модуль проекта затеняет стандартный импорт")
    for section in ("scripts", "gui-scripts"):
        for key, entry in meta.get(section, {}).items():
            module, _, name = entry.partition(":")
            if name not in modules.get(module, set()):
                issues.append(
                    f"pyproject.toml · project.{section}.{key} · проверьте {entry}"
                )
    for field in ("license", "readme"):
        value = meta.get(field)
        if isinstance(value, dict):
            value = value.get("file")
        elif field == "license":
            continue
        if value and value not in data:
            similar = next(
                (path for path in data if path.casefold() == value.casefold()), ""
            )
            issues.append(f"{field} · нет {value} · {similar}")
    groups = defaultdict(list)
    for name, items in meta.get("optional-dependencies", {}).items():
        for req in items:
            match = re.match(NAME, req)
            if match:
                groups[normal(match[0])].append(name)
    support = {v: matches(meta.get("requires-python"), numeric(v)) for v in targets}
    return dict(
        issues=issues,
        support=support,
        excluded_versions=[k for k, v in support.items() if v is False],
        version="dynamic"
        if "version" in meta.get("dynamic", [])
        else meta.get("version"),
        exports=public,
        extra_groups={k: sorted(set(v)) for k, v in groups.items()},
    )


def wheel_info(path, expected):
    import zipfile
    import email.parser

    check(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size <= 128 * 1024**2,
        "Проверьте wheel",
    )
    with zipfile.ZipFile(path) as archive:
        items = archive.infolist()
        records = [e for e in items if e.filename.endswith(".dist-info/METADATA")]
        check(
            len(records) == 1 and records[0].file_size < MAX_BYTES,
            "Нет однозначного METADATA",
        )
        with archive.open(records[0]) as src:
            entry = email.parser.BytesHeaderParser().parsebytes(src.read(MAX_BYTES))
        fields = path.stem.split("-")
        check(len(fields) >= 5 and path.suffix == ".whl", "Некорректное имя wheel")
        declared = [entry.get("Name"), entry.get("Version")]
        return {
            "archive": fields[:2],
            "metadata": declared,
            "match": bool(declared[0])
            and normal(fields[0]) == normal(declared[0])
            and fields[1] == declared[1],
            "missing": sorted(set(expected) - set(archive.namelist())),
        }


def audit_package(argv):
    import bridge

    parser = argparse.ArgumentParser(
        description="Статический разбор локального проекта Python"
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("--python", action="append", default=[])
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--expect", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        info = package_info(bridge.snapshot(args.folder, omit_images=True), args.python)
        if args.previous:
            old = package_info(bridge.snapshot(args.previous, omit_images=True))
            info["removed"] = {
                k: sorted(set(v) - set(info["exports"].get(k, [])))
                for k, v in old["exports"].items()
            }
        if args.wheel:
            info["wheel"] = wheel_info(args.wheel, args.expect)
        print(json.dumps(info, ensure_ascii=False, indent=2))
    except (ValueError, OSError, AttributeError, RecursionError, TypeError):
        parser.error("Проверьте путь и структуру локального проекта")
    return 0


def main(argv=None):
    values=sys.argv[1:] if argv is None else argv
    if values[:1]==["package"]:
        return audit_package(values[1:])
    parser = argparse.ArgumentParser(
        description="Локальная сверка фиксированных версий Python без сети. Python 3.11+ на Linux."
    )
    parser.add_argument("projects", nargs="+", metavar="ИМЯ=ПУТЬ")
    parser.add_argument("--catalog", required=True, help="Каталог выпусков JSON")
    parser.add_argument("--archives", required=True, help="Папка локальных архивов")
    parser.add_argument("--python", required=True, help="Целевая версия Python")
    parser.add_argument("--arch", required=True, help="Целевая архитектура")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--strict", action="store_true", help="Возвращать код 1 при замечаниях"
    )
    args = parser.parse_args(argv)
    try:
        projects = []
        for raw in args.projects:
            label, sep, path = raw.partition("=")
            check(sep and path, "Ожидаются пары ИМЯ=ПУТЬ.")
            projects.append((label, path))
        report = evaluate(
            projects, args.catalog, args.archives, args.python, args.arch, args.as_of
        )
    except (ValueError, OSError, RecursionError) as e:
        message = (
            str(e)
            if isinstance(e, ValueError)
            else "Не удалось прочитать входные файлы. Проверьте тип и доступность."
        )
        print("Ошибка. " + message, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        human(report)
    return int(args.strict and report["review"])


if __name__ == "__main__":
    raise SystemExit(main())
