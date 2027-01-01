"""Copy between a trusted local tree and Workspace. Never write to an existing tree."""

import argparse
import difflib
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import unicodedata
from pathlib import Path, PurePosixPath

import files

SKIP = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
    ".vscode",
    ".idea",
    "dist",
    "build",
    ".mypy_cache",
    ".tox",
    ".cache",
}


def snapshot(folder, skipped=None, allowed=None, omit_images=False):
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Укажите папку без символических ссылок")
    result = {}
    total = 0

    def visit(base):
        nonlocal total
        for item in sorted(base.iterdir()):
            relative = item.relative_to(folder).as_posix()
            if allowed and not any(
                relative.startswith(t + "/")
                or t.startswith(relative + "/")
                or relative == t
                for t in allowed
            ):
                continue
            if item.is_symlink():
                raise ValueError("Символические ссылки запрещены")
            if (
                omit_images
                and item.is_file()
                and item.suffix.lower()
                in {".gif", ".jpg", ".jpeg", ".webp", ".ico", ".png"}
            ):
                if skipped is not None:
                    skipped["графика"] = skipped.get("графика", 0) + 1
                continue
            if item.name.lower() in SKIP or (
                item.name.lower().startswith(".env") and item.name != ".env.example"
            ):
                if skipped is not None:
                    reason = "служебные" if item.name.lower() in SKIP else "настройки"
                    skipped[reason] = skipped.get(reason, 0) + 1
                continue
            name = files.path(item.relative_to(folder).as_posix())
            if item.is_dir():
                visit(item)
            elif item.is_file():
                if len(result) >= files.COUNT or item.stat().st_size > files.LIMIT:
                    raise ValueError("Слишком много данных")
                with item.open("rb") as src:
                    raw = src.read(files.LIMIT + 1)
                total += len(raw)
                if len(raw) > files.LIMIT or total > files.MAX:
                    raise ValueError("Превышен лимит")
                result[name] = raw.decode("utf-8")
            else:
                raise ValueError("Специальные файлы запрещены")

    if allowed:
        for name in allowed:
            here = folder
            for part in name.split("/"):
                here = here / part
                if here.is_symlink() or not here.is_dir() or part.lower() in SKIP:
                    raise ValueError("Недоступна папка " + name)
    visit(folder)
    files.validate(result)
    return result


def archive(path):
    with Path(path).open("rb") as f:
        return files.unpack(f.read(4194305))


def new_copy(zipfile, dest):
    data = archive(zipfile)
    root = Path(dest).absolute()
    root.mkdir(mode=0o700, exist_ok=False)
    for name, body in data.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(body.encode())
    return root


def compare(before, after):
    for name in sorted(set(before) | set(after)):
        if name not in before:
            yield "+ " + name
        elif name not in after:
            yield "- " + name
        elif before[name] != after[name]:
            yield "~ " + name


def report(folder, omit_images=False):
    skipped = {}
    data = snapshot(folder, skipped, omit_images=omit_images)
    return dict(
        **editor_report(data),
        files=len(data),
        bytes=sum(len(text.encode()) for text in data.values()),
        skipped=skipped,
        pointers=[
            name
            for name, text in data.items()
            if text.startswith("version https://git-lfs.github.com/spec/v1")
        ],
    )


def lines(before, after, name):
    files.path(name)
    if name not in before and name not in after:
        raise ValueError("Файл отсутствует")
    if name not in before and not after[name]:
        return "+ " + name + " · добавлен пустой файл"
    if name not in after and not before[name]:
        return "- " + name + " · удалён пустой файл"
    # Keep line boundaries so LF, CRLF and an absent terminal newline
    # cannot collapse into the same representation.
    chunks = difflib.unified_diff(
        before.get(name, "").splitlines(keepends=True),
        after.get(name, "").splitlines(keepends=True),
        "a/" + name,
        "b/" + name,
    )
    result = []
    for part in chunks:
        if part.endswith("\r\n"):
            result.append(part[:-2] + " [CRLF]")
        elif part.endswith("\n"):
            result.append(part[:-1])
        elif part.endswith("\r"):
            result.append(part[:-1] + " [CR]")
        else:
            result.extend((part, "\\ Нет перевода строки в конце файла"))
    return "\n".join(result)


def verify(before, after):
    def manifest(data):
        return {
            k: (len(v.encode()), hashlib.sha256(v.encode()).hexdigest())
            for k, v in data.items()
        }

    a, b = manifest(before), manifest(after)
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def long_paths(data, dest, limit):
    return [
        str(Path(dest).absolute() / name)
        for name in sorted(data)
        if len(str(Path(dest).absolute() / name)) > limit
    ]


def local_json(source):
    if (
        source.is_symlink()
        or not source.is_file()
        or source.stat().st_size > 4 * 1024**2
    ):
        raise ValueError("Укажите JSON до 4 МиБ без ссылок")
    try:
        return json.loads(source.read_bytes())
    except RecursionError:
        raise ValueError("Слишком глубокая структура файла") from None


def scope(plan, group):
    if not isinstance(plan, dict) or group not in plan:
        raise ValueError("Выберите группу папок")
    occupied = []
    for name, folders in plan.items():
        if not isinstance(folders, list) or not folders or not name:
            raise ValueError("Ожидается список папок")
        for folder in folders:
            if not isinstance(folder, str):
                raise ValueError("Проверьте название папки")
            here = unicodedata.normalize("NFC", files.path(folder)).casefold() + "/"
            if any(here.startswith(t) or t.startswith(here) for t in occupied):
                raise ValueError("Пересечение папок")
            occupied.append(here)
    return tuple(plan[group])


def editor_report(data):
    missing = []
    settings = []
    examples = {"charset": "utf-8", "end_of_line": "lf"}
    img = re.compile(
        r"""(?i)(?:!\[[^\]]{0,200}\]\(|(?:src|href)\s*=\s*['"]|url\(['"]?)([^()\s'"<>]{1,240}\.(?:png|jpe?g|webp|gif|svg|ico))"""
    )
    for name, text in data.items():
        if PurePosixPath(name).name == ".editorconfig":
            selector = "*"
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("["):
                    selector = line[:128]
                elif "=" in line and not line.startswith(("#", ";")):
                    key, value = [s.strip().lower() for s in line.split("=", 1)]
                    settings.append(
                        dict(
                            file=name,
                            scope=selector,
                            option=key,
                            status="совпадает с редактором"
                            if examples.get(key) == value
                            else "вручную",
                        )
                    )
        for item in img.finditer(text):
            src = item.group(1)
            if ":" in src or src.startswith("/") or "\\" in src:
                continue
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(name), src))
            if relative not in data and len(missing) < 300:
                missing.append(dict(file=name, resource=relative))
    return dict(editorconfig=settings[:500], missing_images=missing)


def markers(data):
    rows = []
    for name, text in data.items():
        if name.endswith((".json", ".sarif")):
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()
        for line, body in enumerate(text.splitlines(), 1):
            if re.search(r"\bTODO\b", body):
                rows.append(dict(path=name, line=line, sha256=digest))
                if len(rows) > 5000:
                    raise ValueError("Слишком много пометок TODO")
    return rows


def check_location(data, name, line, digest):
    if (
        not isinstance(name, str)
        or files.path(name) not in data
        or type(line) is not int
    ):
        raise ValueError("Путь или строка не входят в снимок")
    text = data[name]
    if hashlib.sha256(text.encode()).hexdigest() != digest or not 0 < line <= len(
        text.splitlines()
    ):
        raise ValueError("Версия файла или номер строки не совпадают")
    return name, line


def compare_todos(data, rows):
    if not isinstance(rows, list) or len(rows) > 5000:
        raise ValueError("Ожидался список до 5000 записей")
    local = {(m["path"], m["line"]) for m in markers(data)}
    imported = {check_location(data, m["path"], m["line"], m["sha256"]) for m in rows}
    return {
        "совпали": sorted(local & imported),
        "только в проекте": sorted(local - imported),
        "только в отчёте": sorted(imported - local),
    }


def diagnostics(data, doc):
    if doc.get("version") != "2.1.0" or not isinstance(doc.get("runs"), list):
        raise ValueError("Нужен SARIF 2.1.0")
    output = []
    for run in doc["runs"]:
        items = run.get("artifacts", [])
        ids = {}
        for i, item in enumerate(items):
            loc = item["location"]
            if loc.get("uriBaseId") or not isinstance(loc.get("uri"), str):
                raise ValueError("Требуется относительный путь")
            name = files.path(loc["uri"])
            if name in ids:
                raise ValueError("Повторный путь")
            ids[name] = item.get("hashes", {}).get("sha-256")
        for warning in run["results"]:
            for point in warning.get("locations", []):
                region = point["physicalLocation"]
                loc = region["artifactLocation"]
                uri = loc.get("uri")
                if loc.get("uriBaseId"):
                    raise ValueError("Неизвестная база пути")
                if "index" in loc:
                    index = loc["index"]
                    if type(index) is not int or not 0 <= index < len(items):
                        raise ValueError("Неизвестный номер файла")
                    indexed = items[index]["location"]["uri"]
                    if uri is not None and indexed != uri:
                        raise ValueError("Противоречивый путь")
                    uri = indexed
                name, line = check_location(
                    data, uri, region["region"]["startLine"], ids.get(uri)
                )
                output.append(
                    dict(
                        path=name,
                        line=line,
                        rule=warning.get("ruleId"),
                        message=warning["message"].get("text", "")[:500],
                    )
                )
                if len(output) > 5000:
                    raise ValueError("Слишком много замечаний")
    return output


def patch_report(original,raw,reverse=False):
    """Dry-run literal git diff sections. No fuzzy search or file writes."""
    if len(raw.encode("utf-8"))>2**20:
        raise ValueError("Патч до одного МиБ")
    sections=re.split(r"(?m)^diff --git ",raw)
    if len(sections)<2 or len(sections)>301:
        raise ValueError("Нужен git diff до 300 файлов")
    header=sections.pop(0)
    result={"unsupported":0,"files":[],"directories":{},"reverse":reverse,
            "declared_header":[v[:220] for v in header.splitlines() if v.startswith(("Subject:","From:"))]}
    result["declared_description"]=header.partition("\n\n")[2].split("\n---\n",1)[0][:2000]
    for part in sections:
        lines=part.splitlines(keepends=True)
        match=re.fullmatch(r"a/(\S+) b/(\S+)\r?\n",lines[0]) if lines else None
        if not match:
            raise ValueError("Не поддерживается синтаксис пути")
        src,dst=map(files.path,match.groups())
        if reverse:
            src,dst=dst,src
        old=original.get(src,"").splitlines(keepends=True)
        item=dict(source=src,target=dst,changed_lines=0,sections=[],modes=[],blocked=[])
        result["files"].append(item)
        for path in sorted({str(PurePosixPath(src).parent),str(PurePosixPath(dst).parent)}):
            result["directories"][path]=result["directories"].get(path,0)+1
        intervals=[]
        i=1
        while i<len(lines):
            text=lines[i].rstrip("\r\n")
            i+=1
            if text.startswith(("Binary files ","GIT binary patch")):
                item["blocked"].append("Двоичный файл не поддерживается")
                result["unsupported"]+=1
                break
            if text.startswith(("old mode ","new mode ","deleted file mode ","new file mode ")):
                item["modes"].append(text)
            if not text.startswith("@@"):
                continue
            h=re.match(r"^@@ -(\d{1,8})(?:,(\d{1,8}))? \+(\d{1,8})(?:,(\d{1,8}))? @@",text)
            if not h:
                raise ValueError("Проверьте заголовок фрагмента")
            a,n,b,m=[int(x or "1") for x in h.groups()]
            if reverse:
                a,n,b,m=b,m,a,n
            left,right=[],[]
            while i<len(lines):
                line=lines[i]
                if line.startswith(("@@","-- \n")) or line[:1] not in ("+","-"," "):
                    break
                i+=1
                value=line[1:]
                if i<len(lines) and lines[i].startswith("\\ No newline at end of file"):
                    value=value.removesuffix("\n")
                    i+=1
                if line[0]!="+":left.append(value)
                if line[0]!="-":right.append(value)
                item["changed_lines"]+=line[0]!=" "
            if reverse:
                left,right=right,left
            begin=a-1 if n else a
            end=begin+max(1,n)
            num=len(intervals)+1
            reasons=[]
            if n!=len(left) or m!=len(right):
                reasons.append("неполный фрагмент")
            if begin<0 or begin>len(old) or old[begin:begin+n]!=left:
                reasons.append("контекст не совпадает")
            if any(x<end and begin<y for x,y in intervals):
                reasons.append("пересечение с другим фрагментом")
            intervals.append((begin,end))
            item["sections"].append(dict(number=num,start=a,deleted=n,added=m,
                last_newline_changed=bool(left and right and left[-1].endswith("\n")!=right[-1].endswith("\n")),
                reasons=reasons))
            if reasons:
                item["blocked"].append(f"Фрагмент {num} · "+", ".join(reasons))
        adding=any(m.startswith("deleted file" if reverse else "new file") for m in item["modes"])
        deleting=any(m.startswith("new file" if reverse else "deleted file") for m in item["modes"])
        item["action"]="create" if adding else "delete" if deleting else "move" if src!=dst else "modify"
        if (adding or src!=dst) and dst in original:
            item["blocked"].append("Целевой файл уже существует")
        if not adding and src not in original:
            item["blocked"].append("Нет исходного файла")
        if not item["sections"] and not item["modes"] and src==dst and not item["blocked"]:
            item["blocked"].append("Изменение не распознано")
    result["blocked"]=any(f["blocked"] for f in result["files"])
    return result



def patch_page(report):
    from html import escape
    parts=['<!doctype html><html lang="ru"><meta charset="utf-8"><title>Проверка патча</title>',
           "<h1>Проверка патча</h1><p>Заявленное авторство не проверено.</p><pre>",
           escape("\n".join(report["declared_header"])+"\n"+report["declared_description"]),
           "</pre><p>Неподдерживаемых двоичных файлов "+str(report["unsupported"])+"</p>"]
    for item in report["files"]:
        parts.append("<article><h2>"+escape(item["action"]+" · "+item["source"]+" → "+item["target"])+"</h2><pre>"+
                     escape(json.dumps(item,ensure_ascii=False,indent=2))+"</pre></article>")
    return "".join(parts)+"</html>"


def main():
    parser = argparse.ArgumentParser()
    choices = parser.add_subparsers(dest="mode", required=True)
    patch=choices.add_parser("patch")
    patch.add_argument("folder",type=Path)
    patch.add_argument("diff",type=Path)
    patch.add_argument("--reverse",action="store_true")
    patch.add_argument("--html",type=Path)
    check = choices.add_parser("check")
    check.add_argument("folder", type=Path)
    check.add_argument("--omit-images", action="store_true")
    for command in ("todos", "sarif"):
        sub = choices.add_parser(command)
        sub.add_argument("folder", type=Path)
        sub.add_argument("report", type=Path, nargs="?" if command == "todos" else None)
    for name in ["pack", "diff", "verify", "paths"]:
        task = choices.add_parser(name)
        task.add_argument("folder", type=Path)
        task.add_argument("zip", type=Path)
        if name in {"pack", "verify", "diff"}:
            task.add_argument("--scopes", type=Path)
            task.add_argument("--group")
            task.add_argument("--omit-images", action="store_true")
        if name == "diff":
            task.add_argument("--file")
        if name == "paths":
            task.add_argument("--limit", type=int, default=260)
    edit = choices.add_parser("open")
    edit.add_argument("zip", type=Path)
    edit.add_argument("folder", type=Path)
    edit.add_argument(
        "--ide", type=Path, help="Абсолютный путь к доверенной программе Mango IDE"
    )
    args = parser.parse_args()
    if args.mode=="patch":
        if not args.diff.is_file() or args.diff.stat().st_size>2**20:
            raise ValueError("Нужен локальный патч до 1 МиБ")
        report_data=patch_report(snapshot(args.folder,omit_images=True),args.diff.read_text(),args.reverse)
        if args.html:
            with args.html.open("x",encoding="utf-8") as stream:
                stream.write(patch_page(report_data))
        print(json.dumps(report_data,ensure_ascii=False,indent=2))
        if report_data["blocked"]:
            sys.exit(1)
        return
    if args.mode in {"pack", "verify", "diff"}:
        if (args.scopes is None) != (args.group is None):
            raise ValueError("Укажите и --scopes, и --group")
        allowed = scope(local_json(args.scopes), args.group) if args.scopes else None
        source = snapshot(args.folder, allowed=allowed, omit_images=args.omit_images)
    if args.mode in {"todos", "sarif"}:
        data = snapshot(args.folder, omit_images=True)
        try:
            if args.mode == "sarif":
                result = diagnostics(data, local_json(args.report))
            else:
                result = (
                    compare_todos(data, local_json(args.report))
                    if args.report
                    else markers(data)
                )
        except (KeyError, TypeError, IndexError, AttributeError):
            raise ValueError("Неверная структура отчёта") from None
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.mode == "check":
        print(
            json.dumps(
                report(args.folder, args.omit_images), ensure_ascii=False, indent=2
            )
        )
    elif args.mode == "paths":
        print(
            "\n".join(long_paths(archive(args.zip), args.folder, args.limit))
            or "Длины путей допустимы"
        )
    elif args.mode == "verify":
        mismatches = verify(source, archive(args.zip))
        print("\n".join(mismatches) or "Размеры и SHA-256 совпадают")
        if mismatches:
            sys.exit(1)
    elif args.mode == "pack":
        src = source
        for missing in editor_report(src)["missing_images"]:
            print("Проверьте ресурс", json.dumps(missing, ensure_ascii=False))
        if args.zip.resolve().is_relative_to(args.folder.resolve()):
            raise ValueError("Сохраните архив вне исходной папки")
        with open(
            args.zip, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as f:
            f.write(files.pack(src))
        print(len(src), "файлов. Проверьте содержимое архива перед отправкой.")
    elif args.mode == "diff" and args.file:
        print(lines(source, archive(args.zip), args.file) or "Файлы совпадают")
    elif args.mode == "diff":
        print("\n".join(compare(source, archive(args.zip))) or "Файлы совпадают")
    else:
        if args.ide and not (
            args.ide.is_absolute()
            and args.ide.is_file()
            and os.access(args.ide, os.X_OK)
        ):
            raise ValueError("Проверьте путь к IDE")
        output = new_copy(args.zip, args.folder)
        print("Исходный архив", args.zip.absolute())
        print("Новая копия", output)
        if args.ide:
            subprocess.run([str(args.ide), "--new-window", str(output)], check=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
