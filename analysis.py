"""Bounded, stdlib-only static analysis. Project sources never enter sys.path."""
import ast
import json
import re
import subprocess
import sys
import threading
import tomllib
import posixpath
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

slots = threading.BoundedSemaphore(2)


def analyze(operation, *args):
    if not slots.acquire(timeout=1):
        raise ValueError("Анализатор занят. Повторите позже.")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-S", str(Path(__file__).resolve())],
            input=json.dumps([operation, args]).encode(),
            cwd=Path(__file__).resolve().parent,
            env={}, capture_output=True, timeout=5, check=True,
        )
        data = json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ValueError("Превышен лимит анализа. Уменьшите объём данных.")
    finally:
        slots.release()
    if "error" in data:
        raise ValueError(data["error"])
    return data["value"]


class Number(str):
    pass


def format_json(body):
    # Preserve number lexemes. Scan object keys in lexical order after strict validation.
    def invalid(_):
        raise ValueError("Проверьте синтаксис JSON")

    try:
        obj = json.loads(body, parse_int=Number, parse_float=Number, parse_constant=invalid)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Ошибка JSON {exc.lineno}:{exc.colno}") from exc
    stack = []
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"|[{}]', body):
        part = token[0]
        if part == "{":
            stack.append({})
        elif part == "}":
            stack.pop()
        elif stack and re.compile(r"\s*:").match(body, token.end()):
            key = json.loads(part)
            if key in stack[-1]:
                def loc(i):
                    return f"{body.count(chr(10),0,i)+1}:{i-body.rfind(chr(10),0,i)}"
                raise ValueError(f"Повтор ключа JSON в {loc(stack[-1][key])} и {loc(token.start())}")
            stack[-1][key] = token.start()

    def emit(value, depth):
        if isinstance(value, Number):
            return str(value)
        if not isinstance(value, (dict, list)) or not value:
            return json.dumps(value, ensure_ascii=False)
        if depth > 100:
            raise ValueError("Слишком глубокая вложенность JSON")
        lead = "\n" + "  " * (depth + 1)
        if isinstance(value, dict):
            content = (json.dumps(k, ensure_ascii=False) + ": " + emit(v, depth+1) for k,v in value.items())
            left,right = "{}"
        else:
            content = (emit(v, depth+1) for v in value)
            left,right = "[]"
        return left + lead + ("," + lead).join(content) + lead[:-2] + right
    result = emit(obj,0) + "\n"
    if len(result.encode()) > 262144:
        raise ValueError("После форматирования размер превысит 256 КиБ")
    return result


def signatures(text):
    def keep(nodes):
        result=[]
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                node.decorator_list = []
                if isinstance(node, ast.ClassDef):
                    node.body=keep(node.body)
                else:
                    # Defaults can contain private configuration.
                    node.args.defaults=[ast.Constant(Ellipsis) for _ in node.args.defaults]
                    node.args.kw_defaults=[ast.Constant(Ellipsis) if d else None for d in node.args.kw_defaults]
                    node.body=[]
                node.body=node.body or [ast.Expr(value=ast.Constant(Ellipsis))]
                result.append(node)
        return result
    return "\n\n".join(map(ast.unparse,keep(ast.parse(text).body)))


def check(data, previous=None):
    issues=[]
    graph={}
    headings={}
    modules={path[:-3].replace("/","."):path for path in data if path.endswith(".py")}
    def add(line, msg):
        if len(issues)<500:
            issues.append(dict(path=path, line=line or 1, message=msg[:300]))
    for path,text in sorted(data.items()):
        try:
            if path.endswith(".json"):
                format_json(text)
            if path.endswith(".toml"):
                tomllib.loads(text)
            if path.endswith(".md"):
                for i,line in enumerate(text.splitlines(),1):
                    for target in re.findall(r"\]\(([^\s)]+)\)",line):
                        if re.match(r"(?:\w+:|//)",target):
                            continue
                        name,_,anchor = unquote(target).partition("#")
                        dest=posixpath.normpath(posixpath.join(posixpath.dirname(path),name)) if name else path
                        if dest not in data:
                            add(i, "Нет файла " + dest)
                        elif anchor:
                            if dest not in headings:
                                headings[dest]={re.sub(r"[^\w -]", "", t.lower()).strip().replace(" ","-")
                                    for t in re.findall(r"^#{1,6} (.+)$",data[dest],re.M)}
                            if anchor not in headings[dest]:
                                add(i, "Нет раздела #" + anchor)
            if not path.endswith(".py"):
                continue
            for i,line in enumerate(text.splitlines(),1):
                indent=line[:len(line)-len(line.lstrip(" \t"))]
                if " " in indent and "\t" in indent:
                    add(i, f"Смешанный отступ. Замените на {len(indent.expandtabs(8))} пробелов.")
            tree=ast.parse(text)
            functions={n.name:n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
            graph[path]=set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import,ast.ImportFrom)):
                    names=[a.name for a in node.names] if isinstance(node,ast.Import) else [node.module]
                    graph[path].update(modules[n] for n in names if n in modules)
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in functions:
                    args=functions[node.func.id].args
                    params=args.posonlyargs + args.args
                    for p,v in zip(params,node.args):
                        if isinstance(p.annotation,ast.Name) and isinstance(v,ast.Constant):
                            expected=p.annotation.id
                            if expected in ("str","int","bytes","bool") and type(v.value).__name__ != expected:
                                add(node.lineno, f"{p.arg} ожидает {expected}, получен {type(v.value).__name__}")
                    if args.kwarg is None:
                        accepted={p.arg for p in args.args+args.kwonlyargs}
                        for kw in node.keywords:
                            if kw.arg and kw.arg not in accepted:
                                add(node.lineno,"Неизвестный параметр " + kw.arg)
        except SyntaxError as exc:
            add(exc.lineno,exc.msg)
        except ValueError as exc:
            line=re.search(r"(?:line |JSON |в )(\d+)",str(exc))
            add(int(line[1]) if line else text.count("\n")+1, str(exc))
    visited=set()
    def visit(path, stack):
        if path in stack:
            cycle=stack[stack.index(path):]+[path]
            issues.append(dict(path=path,line=1,message="Цикл импортов · "+" → ".join(cycle)))
        elif path not in visited:
            visited.add(path)
            for edge in sorted(graph.get(path,())):
                if len(issues)<500:
                    visit(edge,stack+[path])
    for node in graph:
        visit(node,[])
    if previous is None:
        return issues
    old=Counter((v["path"],v["message"]) for v in check(previous))
    result=[]
    for v in issues:
        key=(v["path"],v["message"])
        if old[key]:
            old[key]-=1
        else:
            result.append(v)
    return result


def review(path, body):
    lines = body.splitlines()
    msg = [f"{path} · {len(lines)} строк · {len(body.encode())} байт"]
    if path.endswith(".py"):
        try:
            tree = ast.parse(body)
        except (SyntaxError, ValueError, RecursionError) as e:
            return "\n".join(
                msg
                + [
                    f"Ошибка разбора, строка {getattr(e, 'lineno', '?')}: {getattr(e, 'msg', 'проверьте синтаксис')}"
                ]
            )
        msg.append("Синтаксис Python корректен.")
        for n in ast.walk(tree):
            if len(msg) > 60:
                break
            if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)):
                doc = (ast.get_docstring(n) or "").split("\n")[0][:150]
                msg.append(f"Стр. {n.lineno} · {n.name} {doc}")
                if not isinstance(n, ast.ClassDef) and any(
                    isinstance(d, (ast.List, ast.Set, ast.Dict))
                    for d in n.args.defaults
                ):
                    msg.append("Проверьте изменяемое значение аргумента по умолчанию.")
            if isinstance(n, ast.ExceptHandler) and not n.type:
                msg.append(f"Стр. {n.lineno} · уточните тип исключения.")
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)
                and n.func.id in ("eval", "exec")
            ):
                msg.append(f"Стр. {n.lineno} · проверьте источник исполняемых данных.")
    elif path.endswith(".json"):
        try:
            format_json(body)
            msg.append("Синтаксис JSON корректен.")
        except ValueError as exc:
            msg.append(str(exc))
    for i, t in enumerate(lines, 1):
        if len(msg) > 70:
            break
        if re.search(r"TODO|FIXME|XXX", t):
            msg.append(f"Стр. {i} · {t.strip()[:140]}")
    return "\n".join(msg)


def local(path, text, question):
    words = set(re.findall(r"\w{3,}", question.lower()))
    lines = sorted(
        enumerate(text.splitlines(), 1),
        key=lambda t: -len(words.intersection(re.findall(r"\w{3,}", t[1].lower()))),
    )
    matches = [
        f"{i}  {line[:180]}"
        for i, line in lines[:6]
        if words.intersection(re.findall(r"\w{3,}", line.lower()))
    ]
    return (
        review(path, text)
        + ("\n\nПо запросу\n" + "\n".join(matches) if matches else "")
        + "\n\nЛокальная проверка и поиск. Для свободного диалога выберите модель."
    )


def tool(key, path, body):
    if key == "review":
        return review(path, body), None
    if key == "stats":
        return (
            f"{len(body.splitlines())} строк · {len(body.split())} слов · {len(body)} символов",
            None,
        )
    if key == "outline":
        return "\n".join(
            line[:240] for line in body.splitlines() if re.match(r"^#{1,6} ", line)
        )[:12000] or "Нет заголовков Markdown.", None
    if key == "json":
        return "Просмотрите форматирование перед сохранением.", format_json(body)
    raise ValueError("Нет такого инструмента")


def inspect_proposal(before,text,single,paths):
    def definitions(source):
        return {n.name:n for n in ast.parse(source).body
                if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
    try:
        existing=definitions(before)
    except SyntaxError:
        existing={}
    try:
        proposed=definitions(text)
        if single:
            if len(proposed)!=1:
                raise ValueError("Нужна одна функция")
            name,node=next(iter(proposed.items()))
            original=existing.get(name)
            if not original or type(original)!=type(node) or isinstance(node,ast.ClassDef):
                raise ValueError("Имя и тип функции должны совпадать")
            def start(fn):
                return min([fn.lineno]+[d.lineno for d in fn.decorator_list])-1
            source=before.splitlines(keepends=True)
            lines=text.splitlines(keepends=True)[start(node):node.end_lineno]
            final=source[original.end_lineno-1]
            eol=final[len(final.rstrip("\r\n")):]
            lines[-1]=lines[-1].rstrip("\r\n")+eol
            source[start(original):original.end_lineno]=lines
            text="".join(source)
            proposed=definitions(text)
        imports=set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node,ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            if isinstance(node,ast.ImportFrom) and node.module and not node.level:
                imports.add(node.module.split(".")[0])
        project={p.split("/")[0].removesuffix(".py") for p in paths}
        return dict(syntax="",removed=sorted(existing.keys()-proposed.keys()),text=text,
                    unknown=sorted(imports-sys.stdlib_module_names-project))
    except SyntaxError as exc:
        return dict(syntax=f"Строка {exc.lineno} · {exc.msg}",text=text,removed=[],unknown=[])


if __name__ == "__main__":
    import resource
    for kind, limit in [(resource.RLIMIT_AS, 96*1024**2), (resource.RLIMIT_CPU,3),
                        (resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0)]:
        resource.setrlimit(kind, (limit,limit))
    op, args = json.load(sys.stdin)
    try:
        operations={"inspect":inspect_proposal,"check":check,"tool":tool,"review":review,"local":local,"signatures":signatures}
        print(json.dumps({"value":operations[op](*args)}))
    except (SyntaxError, ValueError, RecursionError) as exc:
        print(json.dumps({"error":str(exc)[:300]}))
