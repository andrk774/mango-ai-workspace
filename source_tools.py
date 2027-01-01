"""Purely local project analysis. No imports, file or network access to input data."""

import ast
import re
import symtable
from collections import defaultdict, deque
from pathlib import PurePosixPath
from urllib.parse import urlsplit


class _SeparateComprehensions(ast.NodeTransformer):
    """Keep scopes visible to symtable even on Python 3.12 with PEP 709."""

    def visit_ListComp(self, node):
        self.generic_visit(node)
        return ast.GeneratorExp(elt=node.elt, generators=node.generators)

    visit_SetComp = visit_ListComp

    def visit_DictComp(self, node):
        self.generic_visit(node)
        return ast.GeneratorExp(
            elt=ast.Tuple(elts=[node.key, node.value], ctx=ast.Load()),
            generators=node.generators,
        )


def scopes(source):
    """Use the compiler's name resolution, including nested functions and comprehensions."""
    tree = ast.parse(source)
    names = (ast.FunctionDef, ast.AsyncFunctionDef)

    def ordered(x):
        return sorted(
            (n for n in ast.walk(x) if isinstance(n, names)), key=lambda n: n.lineno
        )

    rewritten = ast.unparse(_SeparateComprehensions().visit(ast.parse(source)))
    root = symtable.symtable(rewritten, "<source>", "exec")
    tables = defaultdict(deque)

    def collect(table):
        for child in table.get_children():
            tables[child.get_name(), child.get_lineno()].append(child)
            collect(child)

    def closure(table, name):
        for child in table.get_children():
            if name not in child.get_identifiers():
                continue
            symbol = child.lookup(name)
            if symbol.is_free() and (symbol.is_referenced() or closure(child, name)):
                return True
        return False

    collect(root)
    for node, transformed in zip(
        ordered(tree), ordered(ast.parse(rewritten)), strict=True
    ):
        matching = tables[node.name, transformed.lineno]
        if not matching:
            continue
        table = matching.pop()
        args = node.args
        for arg in [
            *args.posonlyargs,
            *args.args,
            *args.kwonlyargs,
            args.vararg,
            args.kwarg,
        ]:
            if arg is None:
                continue
            name = arg.arg
            if name.startswith("__") and not name.endswith("__"):
                # A private method argument is name-mangled by the compiler.
                names = [v for v in table.get_parameters() if v.endswith(name)]
                if name not in names and len(names) == 1:
                    name = names[0]
            if name not in table.get_identifiers():
                continue
            captured = closure(table, name)
            read = table.lookup(name).is_referenced() or captured
            # Only unconditional overwrite before a read. Skip control flow and
            # aliasing rather than claiming that a conditional assignment kills it.
            overwritten = None
            for statement in node.body:
                if isinstance(statement, ast.Expr) and isinstance(
                    statement.value, ast.Constant
                ):
                    continue
                if not captured and isinstance(statement, ast.Assign):
                    if any(
                        isinstance(t, ast.Name) and t.id == arg.arg
                        for t in statement.targets
                    ):
                        if not any(
                            isinstance(n, ast.Name) and n.id == arg.arg
                            for n in ast.walk(statement.value)
                        ):
                            overwritten = statement.lineno
                break
            yield node, arg, read, captured, overwritten


def python_parameters(text, exclude=()):
    return [
        [fn.name, arg.arg, arg.lineno, arg.col_offset + 1]
        for fn, arg, read, captured, overwritten in scopes(text)
        if (not read or overwritten)
        and arg.arg not in exclude
        and arg.arg not in ("self", "cls")
    ]


def scope_report(text):
    result = {
        "parameters": [],
        "defaults": [],
        "nonlocal": [],
        "writes": [],
        "shadowed": [],
        "expired": [],
        "availability": [],
    }
    for fn, arg, read, captured, overwritten in scopes(text):
        result["parameters"].append(
            dict(
                function=fn.name,
                parameter=arg.arg,
                line=arg.lineno,
                used=read,
                closure=captured,
                overwrites=overwritten,
            )
        )
    tree = ast.parse(text)
    parents = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }
    bindings = {}
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)

    def enclosing(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, functions):
                return node
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            bindings.setdefault((enclosing(node), node.arg), node.lineno)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bindings.setdefault((enclosing(node), node.id), node.lineno)
    for parent in ast.walk(tree):
        if not isinstance(
            parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        defs = {}
        values = defaultdict(list)
        for stmt in parent.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        values[target.id].append((stmt.lineno, ast.unparse(stmt.value)))
        definite = set()
        conditional = set()
        expired = {}
        if hasattr(parent, "args"):
            args = parent.args
            definite.update(
                a.arg
                for a in [
                    *args.posonlyargs,
                    *args.args,
                    *args.kwonlyargs,
                    args.vararg,
                    args.kwarg,
                ]
                if a
            )
        for node in parent.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name in defs:
                    result["shadowed"].append([node.name, defs[node.name], node.lineno])
                defs[node.name] = node.lineno
                definite.add(node.name)
                if hasattr(node, "args"):
                    for default in [*node.args.defaults, *node.args.kw_defaults]:
                        if default:
                            snapshots = {}
                            if isinstance(default, ast.Name):
                                assignments = values[default.id]
                                before = [
                                    v for line, v in assignments if line < node.lineno
                                ]
                                after = [
                                    v for line, v in assignments if line > node.lineno
                                ]
                                snapshots = {
                                    "at_definition": before[-1] if before else None,
                                    "later_assignments": after,
                                }
                            result["defaults"].append(
                                dict(
                                    name=node.name,
                                    when="При объявлении",
                                    **snapshots,
                                    expression=ast.unparse(default),
                                    line=default.lineno,
                                )
                            )
            else:
                if isinstance(node, ast.Nonlocal):
                    result["nonlocal"].append([node.lineno, node.names])
                    for name in node.names:
                        outer = enclosing(parent)
                        while outer is not None and (
                            (outer, name) not in bindings
                            or any(
                                isinstance(v, ast.Nonlocal) and name in v.names
                                for v in outer.body
                            )
                        ):
                            outer = enclosing(outer)
                        for write in ast.walk(parent):
                            if (
                                isinstance(write, ast.Name)
                                and isinstance(write.ctx, ast.Store)
                                and write.id == name
                                and enclosing(write) is parent
                            ):
                                result["writes"].append(
                                    dict(
                                        name=name,
                                        line=write.lineno,
                                        scope=getattr(outer, "name", None),
                                        declaration=bindings.get((outer, name)),
                                    )
                                )
                for child in ast.walk(node):
                    if (
                        isinstance(child, ast.Name)
                        and isinstance(child.ctx, ast.Load)
                        and child.id in expired
                    ):
                        result["expired"].append(
                            [child.id, expired[child.id], child.lineno]
                        )
                if isinstance(node, ast.Try):
                    for handler in node.handlers:
                        if handler.name:
                            expired[handler.name] = handler.lineno
                            definite.discard(handler.name)
                if isinstance(node, (ast.If, ast.Try, ast.For, ast.While)):
                    conditional.update(
                        c.id
                        for c in ast.walk(node)
                        if isinstance(c, ast.Name) and isinstance(c.ctx, ast.Store)
                    )
                if (
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and node.value is not None
                ):
                    for name in (
                        node.targets if isinstance(node, ast.Assign) else [node.target]
                    ):
                        if isinstance(name, ast.Name):
                            definite.add(name.id)
                            expired.pop(name.id, None)
            result["availability"].append(
                dict(
                    scope=getattr(parent, "name", "module"),
                    line=node.lineno,
                    declared=sorted(definite),
                    conditional=sorted(conditional - definite),
                )
            )
    return result


def _resolve(spec, value):
    seen = set()
    while isinstance(value, dict) and "$ref" in value:
        key = value["$ref"]
        if (
            not isinstance(key, str)
            or not key.startswith("#/")
            or key in seen
            or len(seen) >= 48
        ):
            raise ValueError("Нужна локальная ссылка без циклов")
        seen.add(key)
        value = spec
        for token in key[2:].split("/"):
            value = value[token.replace("~1", "/").replace("~0", "~")]
    return value


def _choose(types, accept):
    if not accept:
        if "application/json" in types:
            return "application/json"
        return next(iter(types))
    rules = []
    for i, part in enumerate(accept.split(",")):
        token, *options = part.strip().lower().split(";")
        q = float(
            next((t.strip()[2:] for t in options if t.strip().startswith("q=")), "1")
        )
        if not 0 <= q <= 1 or "/" not in token:
            raise ValueError("Проверьте Accept")
        rules.append((token.strip(), q, -i))
    candidates = []
    for mime in types:
        key = mime.partition(";")[0].strip().lower()
        matches = [
            (2 - t.count("*"), i, q)
            for t, q, i in rules
            if t in ("*/*", key.split("/")[0] + "/*", key)
        ]
        if matches:
            specificity, order, q = max(matches)
            if q:
                candidates.append((q, specificity, order, mime))
    if not candidates:
        raise ValueError("Не найден допустимый формат")
    return max(candidates)[-1]


def contracts(spec, method, path, status="200", example=None, accept=None):
    target = urlsplit(path).path
    candidates = []
    for route in spec["paths"]:
        if len(route) > 512:
            raise ValueError("Длинный маршрут")
        parts = route.split("/")
        query = target.split("/")
        if len(parts) == len(query) and all(
            p == v or (v and re.fullmatch(r"\{[^{}\/]+\}", p))
            for p, v in zip(parts, query)
        ):
            candidates.append((route != target, route.count("{"), route))
    if not candidates:
        raise ValueError("Нет маршрута в контракте")
    candidates.sort()
    if len(candidates) > 1 and candidates[0][:2] == candidates[1][:2]:
        raise ValueError("Неоднозначные маршруты")
    route = candidates[0][2]
    verbs = _resolve(spec, spec["paths"][route])
    method = method.lower()
    if method not in verbs:
        allowed = " ".join(
            k.upper()
            for k in verbs
            if k
            in ("get", "post", "patch", "put", "delete", "options", "trace", "head")
        )
        raise ValueError("Допустимые методы — " + allowed)
    op = verbs[method]
    responses = op["responses"]
    code = str(status)
    if not re.fullmatch("[1-5][0-9]{2}", code):
        raise ValueError("Проверьте код ответа")
    key = next((k for k in (code, code[0] + "XX", "default") if k in responses), None)
    if key is None:
        raise ValueError("В контракте нет такого ответа")
    raw = responses[key]
    response = _resolve(spec, raw)
    headers = {}
    for parameter in verbs.get("parameters", []) + op.get("parameters", []):
        p = _resolve(spec, parameter)
        headers[p["in"], p["name"]] = bool(p.get("required") or p["in"] == "path")
    out = dict(
        status=int(code),
        body=None,
        route=route,
        source=key,
        ref=raw.get("$ref"),
        parameters=[
            dict(location=k[0], name=k[1], required=v) for k, v in headers.items()
        ],
    )
    content = response.get("content", {})
    if code in ("204", "304") or method == "head" or not content:
        return out
    mime = _choose(content, accept)
    media = content[mime]
    out["format"] = mime
    examples = media.get("examples", {})
    request = _resolve(spec, op.get("requestBody", {})).get("content", {})
    request_keys = {k for value in request.values() for k in value.get("examples", {})}
    out["unpaired"] = sorted(request_keys - examples.keys())
    if example is None and "example" in media:
        out["body"] = media["example"]
    else:
        if example is None and len(examples) == 1:
            example = next(iter(examples))
        if example not in examples:
            raise ValueError("Укажите существующий пример ответа")
        selected = examples[example]
        out["body"] = _resolve(spec, selected)["value"]
        out["example_ref"] = selected.get("$ref")
    return out


def modules(files, before=None, history=(), move=None):
    """Compare explicit local imports. All paths and bodies come from the JSON document."""
    if len(files) > 350 or any(
        not name.endswith(".py") or name.startswith("/") or ".." in name.split("/")
        for name in files
    ):
        raise ValueError("Ожидаются до 350 относительных путей Python")
    names = defaultdict(list)

    def dotted(name):
        path = PurePosixPath(name).with_suffix("")
        return ".".join(path.parts[:-1] if path.name == "__init__" else path.parts)

    for name in files:
        names[dotted(name)].append(name)
    graph = {name: set() for name in files}
    typed = {name: set() for name in files}
    dynamic, refs, exports = [], [], {}
    for name, text in files.items():
        tree = ast.parse(text)
        conditional = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and ast.unparse(node.test) in (
                "TYPE_CHECKING",
                "typing.TYPE_CHECKING",
            ):
                conditional.update(c for stmt in node.body for c in ast.walk(stmt))
        public = []
        for node in tree.body:
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ) and not node.name.startswith("_"):
                public.append(node.name)
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
            ):
                if isinstance(node.value, (ast.List, ast.Tuple)) and all(
                    isinstance(v, ast.Constant) and isinstance(v.value, str)
                    for v in node.value.elts
                ):
                    exports[name] = {
                        "explicit": True,
                        "names": [v.value for v in node.value.elts],
                    }
        exports.setdefault(name, dict(explicit=False, names=public))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in (
                "importlib.import_module",
                "__import__",
            ):
                dynamic.append(
                    [name, node.lineno, ast.unparse(node.args[0]) if node.args else "?"]
                )
                continue
            if isinstance(node, ast.Import):
                imports = [n.name for n in node.names]
            elif isinstance(node, ast.ImportFrom):
                parts = []
                if node.level:
                    parent = PurePosixPath(name).parts[:-1]
                    if node.level > len(parent):
                        refs.append(
                            dict(
                                file=name,
                                line=node.lineno,
                                error="Выход за пределы пакета",
                            )
                        )
                        continue
                    parts = list(parent[: len(parent) - node.level + 1])
                if node.module:
                    parts.append(node.module)
                base = ".".join(parts)
                imports = [
                    base + "." + n.name if base + "." + n.name in names else base
                    for n in node.names
                ]
            else:
                continue
            for dep in dict.fromkeys(imports):
                if dep not in names:
                    continue
                targets = sorted(
                    names[dep], key=lambda x: (not x.endswith("/__init__.py"), x)
                )
                selected = targets[0]
                record = dict(
                    file=name,
                    line=node.lineno,
                    module=dep,
                    candidates=targets,
                    target=selected,
                    reason="Пакет имеет приоритет"
                    if len(targets) > 1
                    else "Точное совпадение",
                    types_only=node in conditional,
                )
                refs.append(record)
                (typed if node in conditional else graph)[name].add(selected)

    def paths(start, edges):
        queue = deque([[start]])
        seen = {start}
        while queue:
            path = queue.popleft()
            for nxt in sorted(edges[path[-1]]):
                if nxt == start:
                    return path + [start], seen
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(path + [nxt])
        return [], seen

    def cycles(edges):
        seen = set()
        result = []
        for start in edges:
            cycle, _ = paths(start, edges)
            if cycle and frozenset(cycle) not in seen:
                seen.add(frozenset(cycle))
                result.append(cycle)
        return sorted(result, key=len)

    def reach(starts):
        seen = set()
        for name in starts:
            queue = [name]
            found = {name}
            while queue:
                nxt = queue.pop()
                targets = graph[nxt] - found
                found.update(targets)
                queue.extend(targets)
            found.remove(name)
            seen.add((name, tuple(sorted(found))))
        return {name: list(vals) for name, vals in sorted(seen)}

    runtime = cycles(graph)
    combined = cycles({k: v | typed[k] for k, v in graph.items()})
    result = dict(
        imports=refs,
        cycles=runtime,
        typing_cycles=[c for c in combined if c not in runtime],
        dynamic=dynamic,
        exports=exports,
        dependencies=reach(graph),
    )
    if before is not None:
        old = modules(before)["dependencies"]
        result["added"] = {
            name: sorted(set(items) - set(old.get(name, [])))
            for name, items in result["dependencies"].items()
        }
    if move:
        result["move"] = [
            r
            for r in refs
            if r.get("target", "") == move
            or r.get("target", "").startswith(move.rstrip("/") + "/")
            or r["file"].startswith(move.rstrip("/") + "/")
        ]
    if history:
        from collections import Counter
        from itertools import combinations

        pairs = Counter()
        for changes in history:
            pairs.update(combinations(sorted(set(changes) & files.keys()), 2))
        result["together"] = [
            dict(files=pair, count=n, observations=len(history))
            for pair, n in pairs.most_common(100)
        ]
    return result
