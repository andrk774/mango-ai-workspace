"""Bounded, stdlib-only static analysis. Project sources never enter sys.path."""
import ast
import json
import re
import subprocess
import sys
import threading
import time
import tomllib
import posixpath
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

# Each subprocess has this address-space limit at the bottom of this module.
CHILD_BYTES = 96 * 1024**2
WEB_RESERVE = 32 * 1024**2
slots = threading.Condition()
running = 0


def free_memory(root=Path("/sys/fs/cgroup")):
    for maximum, used in (("memory.max", "memory.current"),
                          ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes")):
        try:
            limit = (root / maximum).read_text().strip()
            if limit != "max":
                return max(0, int(limit) - int((root / used).read_text()))
        except (OSError, ValueError):
            continue
    return None


def acquire(timeout=5):
    global running
    deadline = time.monotonic() + timeout
    with slots:
        while True:
            free = free_memory()
            # Reserve the full cost even if a newly forked process has not
            # yet appeared in memory.current. Keep the prior two-worker cap.
            if running < 2 and (free is None or free >= WEB_RESERVE + (running + 1) * CHILD_BYTES):
                running += 1
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Анализатор занят. Проверьте память и повторите позже.")
            slots.wait(min(.1, remaining))


def analyze(operation, *args):
    global running
    acquire()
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
        with slots:
            running -= 1
            slots.notify_all()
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


def python_hints(tree, add):
    """Explain local control flow without executing imports or user code."""
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    scopes = (*funcs, ast.Lambda, ast.ClassDef)

    def local_nodes(items):
        todo = list(reversed(items))
        while todo:
            item = todo.pop()
            yield item
            if not isinstance(item, scopes):
                todo.extend(reversed(list(ast.iter_child_nodes(item))))

    def ref(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return ref(node.value) + "." + node.attr
        return ""

    imports = {a.asname or a.name.split(".")[0]: n.lineno for n in tree.body
               if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    enums = {n.name: {v.targets[0].id for v in n.body if isinstance(v, ast.Assign)
                      and isinstance(v.targets[0], ast.Name) and not v.targets[0].id.startswith("_")}
             for n in tree.body if isinstance(n, ast.ClassDef)
             and any(ref(base) in {"Enum", "enum.Enum", "IntEnum", "enum.IntEnum"} for base in n.bases)}

    def ends(body):
        if not body:
            return False
        stmt = body[-1]
        return isinstance(stmt, (ast.Return, ast.Raise)) or (
            isinstance(stmt, ast.If) and ends(stmt.body) and ends(stmt.orelse))

    for fn in (n for n in ast.walk(tree) if isinstance(n, funcs)):
        args = fn.args
        params = args.posonlyargs + args.args
        defaults = list(zip(params[::-1], args.defaults[::-1])) + list(zip(args.kwonlyargs, args.kw_defaults))
        for param, default in defaults:
            if isinstance(default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp)) or (
                isinstance(default, ast.Call) and ref(default.func) in {"list","dict","set","bytearray"}):
                add(default.lineno, f"Изменяемое значение {param.arg} сохраняется между вызовами {fn.name}")
        if fn.decorator_list:
            add(fn.lineno, "Применение декораторов к "+fn.name+" · "+
                " → ".join(ast.unparse(n)[:80] for n in reversed(fn.decorator_list)))
        nodes = list(local_nodes(fn.body))
        used = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        bindings = {n.id:n.lineno for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        if not any(isinstance(n, scopes) for n in nodes):
            for param in params + args.kwonlyargs:
                bindings[param.arg] = param.lineno
                if param.arg not in used and param.arg not in {"self", "cls"} and not param.arg.startswith("_"):
                    add(param.lineno, "Проверьте параметр без обращений · "+param.arg)
        for name in sorted(bindings.keys() & imports.keys()):
            add(bindings[name], f"{name} перекрывает импорт из строки {imports[name]}")
        returns = [n for n in nodes if isinstance(n, ast.Return)]
        if returns:
            msg = ", ".join(str(n.lineno) + (" (None)" if not n.value else "") for n in returns)
            add(fn.lineno, f"Выходы {fn.name} · "+msg+("" if ends(fn.body) else " · проверьте неявный None в конце"))
        for n in nodes:
            if isinstance(n, ast.Call) and isinstance(fn, ast.AsyncFunctionDef):
                name = ref(n.func)
                if name in {"open", "time.sleep", "subprocess.run","subprocess.call","input",
                            "requests.get","requests.post","requests.request","os.system"}:
                    add(n.lineno, "Возможная блокировка корутины · "+name)
            if isinstance(n, ast.Match):
                choices = set()
                for case in n.cases:
                    if case.guard is not None:
                        continue
                    if isinstance(case.pattern, ast.MatchAs) and not case.pattern.pattern:
                        choices = set()
                        break
                    choices.update(ref(p.value) for p in ast.walk(case.pattern) if isinstance(p, ast.MatchValue))
                for enum, members in enums.items():
                    seen = {s.split(".")[1] for s in choices if s.startswith(enum+".")}
                    if seen and members-seen:
                        add(n.lineno,"В match нет ветвей "+enum+" · "+", ".join(sorted(members-seen)))
            if isinstance(n, ast.BinOp):
                operands = (n.left, n.right)
                if any(isinstance(a,ast.Call) and ref(a.func) in {"Decimal","decimal.Decimal"} for a in operands) and any(
                    (isinstance(a, ast.Constant) and type(a.value) is float) or
                    (isinstance(a, ast.Call) and ref(a.func)=="float") for a in operands):
                    add(n.lineno, "Смешаны Decimal и float. Проверьте тип операции и точность")
        # Compare only successive loops in the same linear block.
        iterators = {}
        for stmt in fn.body:
            if isinstance(stmt,ast.For) and isinstance(stmt.iter,ast.Name) and stmt.iter.id in iterators:
                key = stmt.iter.id
                if iterators[key]:
                    add(stmt.lineno, f"Повторный проход {key}. Первый цикл на строке {iterators[key]}")
                else:
                    iterators[key] = stmt.lineno
            for n in local_nodes([stmt]):
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store,ast.Del)):
                    iterators.pop(n.id, None)
            if isinstance(stmt,ast.Assign) and (isinstance(stmt.value,ast.GeneratorExp) or (
                isinstance(stmt.value,ast.Call) and ref(stmt.value.func) in {"map","zip","iter","filter","enumerate"})):
                for target in stmt.targets:
                    if isinstance(target,ast.Name):
                        iterators[target.id] = 0


def css_inspect(text,add,templates=(),step=4):
    """Review simple literal declarations. Never apply unknown CSS to the editor."""
    # Preserve positions and line numbers even with escaped quotes.
    chars=list(text)
    i=0
    while i<len(text):
        comment=text.startswith("/*",i)
        if not comment and text[i] not in ('"',"'"):
            i+=1
            continue
        start=i
        if comment:
            end=text.find("*/",i+2)
            i=len(text) if end<0 else end+2
        else:
            i+=1
            while i<len(text):
                if text[i]==text[start]:
                    i+=1
                    break
                i+=2 if text[i]=="\\" else 1
        for j in range(start,min(i,len(text))):
            if chars[j]!="\n":
                chars[j]=" "
    source="".join(chars)
    palette={}
    fixed={}
    widths=[]
    reduced=bool(re.search(r"prefers-reduced-motion\s*:\s*reduce",source))
    for i,line in enumerate(source.splitlines(),1):
        for m in re.finditer(r"(--[\w-]+)\s*:\s*([^;{}]{1,160})",line):
            palette[m[1]]=(m[2].strip(),i)
        for m in re.finditer(r"#([0-9a-fA-F]{3,8})\b",line):
            value=m[1].lower()
            if len(value) in (3,4):
                value="".join(x*2 for x in value)
            if len(value) in (6,8):
                fixed.setdefault(value,[]).append(i)
        for m in re.finditer(r"\b(?:gap|padding|margin)(?:-[a-z]+)?\s*:\s*(\d{1,5})px\b",line):
            if int(m[1])%step:
                add(i,f"Проверьте размер {m[1]} px. Шаг {step} px.")
        for m in re.finditer(r"(min|max)-width\s*:\s*(\d{1,6})px\b",line):
            if "@media" in line:
                widths.append((int(m[2]),m[1],i))
        if re.search(r"\banimation(?:-name)?\s*:",line) and not reduced:
            add(i,"Проверьте анимацию без prefers-reduced-motion")
    for color,locs in fixed.items():
        add(locs[0],f"Цвет #{color} · записей {len(locs)}")
    widths.sort()
    for (x,a,_),(y,b,line) in zip(widths,widths[1:]):
        if (a,b)==("max","min") and y>x+1:
            add(line,f"Проверьте интервал {x+1}–{y-1} px")
    refs={k:re.findall(r"var\(\s*(--[\w-]+)",v) for k,(v,_) in palette.items()}
    # Iterative depth-first traversal. Each edge is examined at most once.
    done=set()
    for key in palette:
        if key in done:
            continue
        path=[]
        visiting=set()
        stack=[(key,False)]
        while stack:
            k,close=stack.pop()
            if close:
                visiting.remove(k)
                path.pop()
                done.add(k)
            elif k in visiting:
                add(palette[k][1],"Цикл CSS · "+" → ".join(path[path.index(k):]+[k]))
            elif k not in done and k in palette:
                visiting.add(k)
                path.append(k)
                stack.append((k,True))
                if not refs[k] and len(path)>1:
                    add(palette[path[0]][1]," → ".join(path+[palette[k][0]]))
                stack.extend((v,False) for v in refs[k])



    for key,(_,line) in palette.items():
        value=key
        seen=[]
        while value in palette and value not in seen and len(seen)<24:
            seen.append(value)
            target=palette[value][0]
            link=re.fullmatch(r"var\(\s*(--[\w-]+)\s*\)",target)
            if not link:
                if len(seen)>1:
                    add(line,"Значение "+" → ".join(seen+[target]))
                break
            value=link[1]
    # Distinguish literal class names from templated names. No claim about JS reachability.
    known={name for raw in templates for item in re.findall(r"""\bclass\s*=\s*["']([^"']+)["']""",raw)
           for name in item.split() if re.fullmatch(r"[\w-]+",name)}
    dynamic=any(re.search(r"class(?:Name)?\s*=\s*[^>]*?[\{\$]",raw) for raw in templates)
    winners={}
    for item in re.finditer(r"([^{}]{1,240})\{([^{}]{1,2000})\}",source):
        selector=item[1].strip()
        where=source.count("\n",0,item.start())+1
        if not re.fullmatch(r"[a-zA-Z0-9_.#-]+",selector):
            continue
        for cls in re.findall(r"\.([\w-]+)",selector):
            if templates and cls not in known:
                add(where,"."+cls+(" · динамические классы, проверьте вручную" if dynamic else " · не найден в шаблонах"))
        weight=(selector.count("#"),selector.count("."),int(selector[:1] not in "#."))
        for prop,val in re.findall(r"([\w-]+)\s*:\s*([^;}{]+)",item[2]):
            if (selector,prop) in winners:
                add(where,f"{selector} · {prop} · одинаковый вес {weight}, последнее правило идёт после строки {winners[selector,prop]}")
            winners[selector,prop]=where
            for key in re.findall(r"var\(\s*(--[\w-]+)",val):
                if key in palette:
                    add(where,f"{prop} → {key} · определение в строке {palette[key][1]}")
    # Contrast for literal text over a translucent surface on an explicit backdrop.
    def light(rgb):
        return sum((v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4)*w
                   for v,w in zip((x/255 for x in rgb),[0.2126,0.7152,0.0722]))
    def rgb(code):
        return [int(code[i:i+2],16) for i in (0,2,4)]
    for m in re.finditer(r"\{([^{}]{1,2000})\}",source):
        back=re.search(r"background(?:-color)?\s*:\s*rgba\(([^)]+)\)",m[1])
        if not back:
            continue
        where=source.count("\n",0,m.start())+1
        lower=re.search(r"--mango-backdrop\s*:\s*#([0-9a-fA-F]{6})\b",m[1])
        front=re.search(r"(?:^|;)\s*color\s*:\s*#([0-9a-fA-F]{6})\b",m[1])
        if lower and front:
            try:
                red,green,blue,alpha=map(float,back[1].split(","))
                if 0<=alpha<=1 and all(0<=v<=255 for v in (red,green,blue)):
                    mixed=[v*alpha+(1-alpha)*l for v,l in zip([red,green,blue],rgb(lower[1]))]
                    levels=sorted([light(rgb(front[1])),light(mixed)])
                    add(where,f"Контраст с --mango-backdrop · {(levels[1]+0.05)/(levels[0]+0.05):.2f}")
                    continue
            except ValueError:
                pass
        add(where,"Контраст полупрозрачного фона неопределён без нижнего слоя")


def check(data, previous=None, hints=False):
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
            if path.endswith(".css"):
                css_inspect(text,add,[body for name,body in data.items() if name.endswith((".html",".htm",".jinja"))])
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
            if hints:
                python_hints(tree, add)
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
    old=Counter((v["path"],v["message"]) for v in check(previous, hints=hints))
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


def reconcile(data, before, after, add, need):
    """Use typed keys and bounded comparisons. Never guess a duplicate match."""
    from decimal import Decimal, localcontext
    def number(v):
        return type(v) in (Decimal, int)
    def valid(v):
        if number(v):
            n=Decimal(v)
            need(n.is_finite() and abs(n.adjusted())<=250 and len(n.as_tuple().digits)<=250, "Число выходит за допустимые границы.")
        else:
            need(v is None or type(v) in (str,bool),"В строках допустимы только простые значения JSON.")
        return v
    for side in [before,after]:
        for record in side:
            for v in record.values():
                valid(v)
    keys=data.get("keys",[])
    need(isinstance(keys,list) and len(keys)<=12 and all(isinstance(k,str) and k for k in keys),"Проверьте keys.")
    tol=data.get("tolerance",{})
    widths=data.get("width",{})
    splits=data.get("split",{})
    need(isinstance(tol,dict) and all(number(t) and valid(t)>=0 for t in tol.values()),"Проверьте tolerance.")
    need(isinstance(widths,dict) and all(type(n) is int and 0<n<=500 for n in widths.values()),"Проверьте width.")
    need(isinstance(splits,dict) and len(splits)<=8 and all(isinstance(v,list) and 2<=len(v)<=8 and all(isinstance(k,str) for k in v) for v in splits.values()),"Проверьте split.")
    def index(side,label):
        result={}
        for i,row in enumerate(side,1):
            if keys:
                need(all(row.get(k) is not None for k in keys),f"{label} · Строка {i} · отсутствует ключ")
                k=tuple((type(row[f]) is bool,row[f]) for f in keys)
            else:
                k=i
            need(k not in result,f"{label} · Строка {i} · повтор ключа, уточните keys")
            result[k]=(i,row)
        return result
    a,b=index(before,"До"),index(after,"После")
    with localcontext() as ctx:
        ctx.prec=800
        for k,(i,left) in a.items():
            if k not in b:
                add(f"Строка {i} · отсутствует после переноса")
                continue
            _,right=b[k]
            expected=left.copy()
            for field,names in splits.items():
                if field not in expected:
                    continue
                value=expected.pop(field)
                chunks=value.split(",") if isinstance(value,str) else []
                if len(chunks)!=len(names):
                    add(f"Строка {i} · {field} · не удалось разделить")
                    continue
                for name,v in zip(names,chunks):
                    need(name not in expected,"Пересечение полей split")
                    expected[name]=v.strip()
            for col in sorted(expected.keys()|right.keys()):
                loc=f"Строка {i} · {col} · "
                if col not in expected or col not in right:
                    add(loc+"изменился набор полей")
                    continue
                x,y=expected[col],right[col]
                if col in widths and (not isinstance(y,str) or len(y)<widths[col]):
                    add(loc+"нарушена длина идентификатора")
                if x=="" and y is None:
                    add(loc+"пустая строка стала NULL")
                elif number(x) and number(y):
                    if abs(x-y)>tol.get(col,0):
                        add(loc+f"расхождение числа {x} → {y}")
                elif type(x)!=type(y):
                    add(loc+"изменился тип значения")
                elif x!=y:
                    add(loc+"значение изменилось")
        for k,(j,_) in b.items():
            if k not in a:
                add(f"Строка {j} · добавлена после переноса")
        if "totals" in data:
            spec=data["totals"]
            need(isinstance(spec,list) and len(spec)==2 and all(isinstance(k,str) for k in spec),"Нужны totals из категории и суммы")
            group,amount=spec
            def sums(side):
                result={}
                for row in side:
                    need(group in row and number(row.get(amount)),"Проверьте поля totals")
                    k=(type(row[group]) is bool,row[group])
                    result[k]=result.get(k,0)+row[amount]
                return result
            old,new=sums(before),sums(after)
            for k in dict.fromkeys([*old,*new]):
                if old.get(k)!=new.get(k):
                    add(f"Изменился итог группы {group} · {k[1]}")



def data_report(raw):
    """Strict data shapes only. Incoming SQL is never executed."""
    import sqlite3
    import time
    from decimal import Decimal, InvalidOperation

    def need(ok, message):
        if not ok:
            raise ValueError(message)

    try:
        data=json.loads(raw,parse_float=Decimal,parse_constant=lambda _:need(False,"Нечисловое значение"))
    except ValueError:
        raise ValueError("Проверьте входной JSON.") from None
    need(isinstance(data,dict),"Нужен объект с примерами данных.")
    rows=[]
    hidden=0
    def add(value):
        nonlocal hidden
        if len(rows)>=500:
            hidden+=1
        else:
            rows.append(value[:600])
    schema=data.get("schema","")
    need(isinstance(schema,str) and len(schema)<=20000,"Проверьте схему.")
    for table in schema.split(";"):
        if not table.strip():
            continue
        match=re.fullmatch(r"\s*create\s+table\s+(\w+)\s*\((.*)\)\s*",table,re.I|re.S)
        need(match,"Поддерживается только простая запись CREATE TABLE.")
        name,cols=match.groups()
        add("Таблица · "+name)
        for field in cols.split(","):
            pieces=field.split()
            need(len(pieces)>1 and pieces[0].isidentifier(),"Проверьте объявление поля.")
            fk=re.search(r"\breferences\s+(\w+)\s*\(\s*(\w+)\s*\)",field,re.I)
            need(not re.search(r"\bforeign\s+key\b",field,re.I),"Укажите REFERENCES после типа столбца.")
            required=bool(re.search(r"\bnot\s+null\b|\binteger\s+primary\s+key\b",field,re.I))
            add("  "+name+"."+pieces[0]+(" · обязательно" if required else " · возможно NULL")+
                ((" → "+fk[1]+"."+fk[2]) if fk else ""))
    before,after=data.get("before",[]),data.get("after",[])
    for group in [before,after]:
        need(isinstance(group,list) and len(group)<=2000 and all(isinstance(v,dict) for v in group),
             "Нужны массивы объектов до 2000 строк.")
    key=data.get("unique")
    if key:
        need(isinstance(key,str),"Ожидается имя столбца.")
        values=[v[key] for v in before if v.get(key) is not None]
        need(all(type(v) in (Decimal,int,str) for v in values),"В ключах допустимы числа и строки.")
        add("Лишних строк для UNIQUE("+key+") без учёта NULL · "+str(len(values)-len(set(values))))
    if "after" in data:
        reconcile(data,before,after,add,need)
    for name in ("model","table"):
        need(isinstance(data.get(name,{}),dict),"Описание структуры должно быть объектом.")
    left,right=data.get("model",{}),data.get("table",{})
    for col in sorted(left.keys()|right.keys()):
        if col not in left or col not in right:
            add("Нет поля в "+("модели" if col not in left else "таблице")+" · "+col)
        elif left[col]!=right[col]:
            add("Разные ограничения · "+col+" · "+str(left[col])+" → "+str(right[col]))
    chain=data.get("migrations",{})
    need(isinstance(chain,dict) and len(chain)<=200 and all(v is None or isinstance(v,str) for v in chain.values()),
         "Нужен объект из номеров миграций и предшественников.")
    if chain:
        heads=sorted(chain.keys()-set(chain.values()))
        add("Вершины миграций · "+(", ".join(heads) or "нет"))
        if len(heads)>1:add("Несколько незавершённых ветвей")
        for key,parent in chain.items():
            add(key+" → "+str(parent or "начало"))
            if parent is not None and parent not in chain:add("Нет предшественника "+parent)
            node,seen=key,set()
            while node in chain:
                if node in seen:
                    add("Цикл миграций · "+node)
                    break
                seen.add(node)
                node=chain[node]
    if data.get("benchmark"):
        # The schema, queries and values are fixed synthetic data.
        conn=sqlite3.connect(":memory:")
        try:
            results=[]
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, category INTEGER NOT NULL)")
            conn.executemany("INSERT INTO sample(category) VALUES(?)",((i%80,) for i in range(5000)))
            for mode in ("Без индекса","С индексом"):
                if results:
                    conn.execute("CREATE INDEX by_category ON sample(category)")
                size=conn.execute("PRAGMA page_count").fetchone()[0]*conn.execute("PRAGMA page_size").fetchone()[0]
                detail=conn.execute("EXPLAIN QUERY PLAN SELECT id FROM sample WHERE category=18").fetchone()[3]
                conn.execute("SAVEPOINT batch")
                t=time.perf_counter_ns()
                conn.executemany("INSERT INTO sample(category) VALUES(?)",((i%80,) for i in range(1000)))
                elapsed=(time.perf_counter_ns()-t)/1e6
                conn.execute("ROLLBACK TO batch")
                conn.execute("RELEASE batch")
                results.append(size)
                add(f"{mode} · {detail} · {size} Б · вставка 1000 строк {elapsed:.3f} мс")
            add(f"Прирост базы · {results[-1]-results[0]} Б")
            conn.execute("CREATE TABLE child(id INTEGER PRIMARY KEY, parent INTEGER REFERENCES sample ON DELETE CASCADE)")
            conn.executemany("INSERT INTO child VALUES(?,?)",[(10,1),(11,2),(12,1)])
            conn.execute("DELETE FROM sample WHERE id=1")
            left={v[0] for v in conn.execute("SELECT id FROM child")}
            add("Каскадный пример · вместе с sample 1 удалены child "+", ".join(map(str,sorted({10,11,12}-left))))
        finally:
            conn.close()
    if hidden: rows.append(f"Показаны первые 500 строк. Скрыто ещё {hidden}.")
    return rows or ["Расхождений в переданных данных не найдено."]


def requirements_report(files):
    """Offline diagnostics for common requirements and npm package lock v2/v3."""
    rows=[]
    def note(path,msg):
        if len(rows)<500:rows.append(path+" · "+msg[:360])
    declared=set()
    normalize=lambda v: re.sub("[-_.]+","-",v).lower()
    for path,body in files.items():
        parent=posixpath.dirname(path)
        leaf=posixpath.basename(path)
        if leaf=="package.json":
            try:
                package=json.loads(body)
                lock=json.loads(files.get(posixpath.join(parent,"package-lock.json"),"{}"))
                packages=lock.get("packages",{})
                if not isinstance(packages,dict):raise ValueError()
                npm=packages.get("",{})
                for group,label in [("dependencies","приложение"),("devDependencies","разработка"),("optionalDependencies","опционально")]:
                    for name,version in package.get(group,{}).items():
                        if not isinstance(version,str):continue
                        note(path,label+" · "+name)
                        if npm.get(group,{}).get(name)!=version:
                            note(path,"Сверьте package-lock.json · "+name)
                        if version.startswith("file:"):
                            resolved=posixpath.normpath(posixpath.join(parent,version[5:]))
                            if resolved not in files and not any(k.startswith(resolved+"/") for k in files):
                                note(path,"Нет в снимке · "+name)
                for source,item in packages.items():
                    if not source or not isinstance(item,dict):continue
                    for dep in item.get("dependencies",{}):
                        if isinstance(dep,str):
                            note(path,source+" → "+dep)
            except (ValueError,AttributeError,TypeError):
                note(path,"Не удалось прочитать JSON или манифест зависимостей.")
        if leaf.startswith("requirements") and leaf.endswith((".txt",".in")):
            for text in body.splitlines():
                if text.strip().startswith(("../","./","-r ","-e .")):
                    dest=text.strip().removeprefix("-r ").removeprefix("-e ")
                    target=posixpath.normpath(posixpath.join(parent,dest))
                    if target not in files and not any(k.startswith(target+"/") for k in files):
                        note(path,"Ссылка за пределами снимка или нет файла · "+dest[:140])
                m=re.match(r"^\s*([a-zA-Z0-9_.-]+)",text)
                if m and not m[1].startswith(("-",".")):declared.add(normalize(m[1]))
        if leaf=="pyproject.toml":
            try:
                project=tomllib.loads(body).get("project",{})
                extra=project.get("optional-dependencies",{})
                for label,requirements in [("приложение",project.get("dependencies",[])),*extra.items()]:
                    if not isinstance(requirements,list):continue
                    for req in requirements:
                        name=re.split(r"[\[\s@<=>~!;]",str(req),1)[0]
                        declared.add(normalize(name))
                        note(path,label+" · "+name)
            except (ValueError,AttributeError,TypeError):
                note(path,"Проверьте pyproject.toml")
    if "pyproject.toml" in files:
        try:
            aliases=tomllib.loads(files["pyproject.toml"]).get("tool",{}).get("mango",{}).get("imports",{})
            for module,package in aliases.items():
                if module.isidentifier() and isinstance(package,str) and normalize(package) in declared:
                    declared.add(normalize(module))
        except (AttributeError,ValueError):
            note("pyproject.toml","Проверьте tool.mango.imports")
    local={normalize(posixpath.basename(p).removesuffix(".py")) for p in files}
    local.update(normalize(part) for path in files for part in path.split("/")[:-1])
    for path,body in files.items():
        if not path.endswith(".py"):continue
        try:
            tree=ast.parse(body)
        except SyntaxError:
            note(path,"Невозможно проверить импорты из-за синтаксиса")
            continue
        for n in ast.walk(tree):
            names=[]
            if isinstance(n,ast.Import):names=[a.name for a in n.names]
            if isinstance(n,ast.ImportFrom) and n.module and not n.level:names=[n.module]
            for name in names:
                pkg=name.split(".")[0]
                if pkg not in sys.stdlib_module_names and normalize(pkg) not in local | declared:
                    note(path,f"Строка {n.lineno} · сверить имя пакета для импорта {pkg}")
    return rows or ["Нет расхождений в поддерживаемых манифестах."]


if __name__ == "__main__":
    import resource
    for kind, limit in [(resource.RLIMIT_AS, CHILD_BYTES), (resource.RLIMIT_CPU,3),
                        (resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,0)]:
        resource.setrlimit(kind, (limit,limit))
    op, args = json.load(sys.stdin)
    try:
        operations={"data":data_report,"deps":requirements_report,"inspect":inspect_proposal,"check":check,"tool":tool,"review":review,"local":local,"signatures":signatures}
        print(json.dumps({"value":operations[op](*args)}))
    except (SyntaxError, ValueError, RecursionError) as exc:
        print(json.dumps({"error":str(exc)[:300]}))
