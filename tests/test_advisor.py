import unittest
import analysis


class Advisor(unittest.TestCase):
    def test_bounded_hints(self):
        files = {
            "a.py": """import time
from enum import Enum
class Side(Enum):
    Left = 1
    Right = 2
@outer(1)
@inner
async def read(side, data=[], *, options={}, _unused=None):
    time.sleep(1)
    rows = iter(data)
    for x in rows: print(x)
    for y in rows: print(y)
    match side:
        case Side.Left: return Decimal("1.1") + 0.2

def other(time):
    return time
"""
        }
        self.assertEqual(analysis.analyze("check", files), [])
        notes = analysis.analyze("check", files, None, True)
        text = "\n".join(r["message"] for r in notes)
        for part in [
            "значение data",
            "значение options",
            "inner → outer(1)",
            "неявный None",
            "блокировка",
            "первый цикл",
            "Side · Right",
            "Decimal и float",
            "перекрывает импорт",
            "без обращений · options",
        ]:
            self.assertIn(part.casefold(), text.casefold())
        self.assertNotIn("_unused", text)
        self.assertEqual(analysis.analyze("check", files, files, True), [])

    def test_new_iterator_and_catchall(self):
        source = """def demo(xs):
    items=iter(xs)
    for x in items: pass
    items=iter(xs)
    for x in items: pass
    if xs: return 2
    else: return 4
"""
        rows = analysis.analyze("check", {"a.py": source}, None, True)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("None", rows[0]["message"])


import test_workspace as base
import json


class DataReports(unittest.TestCase):
    setUp = base.Workspace.setUp

    def test_read_only_examples(self):
        uri = self.u + "/validate-data"
        d = dict(
            rev=1,
            mode="data",
            example=json.dumps(
                {
                    "schema": "CREATE TABLE t (id INTEGER PRIMARY KEY, p INTEGER NOT NULL REFERENCES other(id))",
                    "unique": "id",
                    "before": [{"id": 1, "x": "", "n": 0.201}, {"id": 1}],
                    "after": [{"id": 1, "x": None, "n": 0.2}, {"id": 1}],
                    "model": {"tag": ["ok"]},
                    "table": {"tag": ["bad"], "id": "int"},
                    "migrations": {"a": None, "b": "a", "c": "a", "e": "d"},
                    "benchmark": True,
                }
            ),
        )
        self.assertEqual(self.b.post(uri, json=d).status_code, 404)
        res = self.a.post(uri, json=d).raise_for_status()
        report = "\n".join(res.json()["lines"])
        for marker in [
            "обязательно → other.id",
            "NULL · 1",
            "стала NULL",
            "числа 0.201",
            "Разные ограничения",
            "Нет поля",
            "Несколько незавершённых",
            "Нет предшественника d",
            "SCAN sample",
            "by_category",
            "Прирост базы",
            "удалены child 10, 12",
        ]:
            self.assertIn(marker, report)
        d["example"] = '{"schema":"DROP TABLE accounts;"}'
        self.assertEqual(self.a.post(uri, json=d).status_code, 400)
        self.assertEqual(self.a.get(self.u).status_code, 200)
        self.assertEqual(
            self.a.post(uri, json=dict(mode="deps", rev=1)).status_code, 200
        )

    def test_dependencies(self):
        rows = analysis.analyze(
            "deps",
            {
                "pyproject.toml": '[project]\ndependencies = ["some-project>=1"]',
                "main.py": "import json, unknown, some_project",
                "package.json": '{"dependencies":{"abc":"2"},"devDependencies":{"linter":"file:../x"}}',
                "package-lock.json": '{"packages":{"":{"dependencies":{"abc":"1"}},"node_modules/abc":{"dependencies":{"xyz":"*"}}}}',
            },
        )
        text = "\n".join(rows)
        for entry in [
            "разработка · linter",
            "Нет в снимке",
            "package-lock.json · abc",
            "abc → xyz",
            "импорта unknown",
        ]:
            self.assertIn(entry, text)
        self.assertNotIn("импорта some_project", text)

    def test_history_and_overlap(self):
        import assist
        message="0123456789 abcdefghijklmnopqrstuvwxyz " * 5
        self.assertTrue(assist.question_overlap("why? "+message, {"archive/item":message},{"blocked":["archive"]}))
        self.assertFalse(assist.question_overlap(message, {"app":message},{}))
        self.assertFalse(assist.question_overlap(message[:40], {"secret":message},{"blocked":["secret"]}))
        self.a.put(self.u+"/files",json=self.file).raise_for_status()
        self.assertEqual(self.a.post(self.u+"/batch",json=dict(rev=2,edits={"note.txt":"hello"})).json(),{"rev":2})
        result=self.a.post(self.u+"/compare",json=dict(rev=2,target=1)).raise_for_status().json()
        self.assertEqual((result["changed"],result["added"],result["removed"]),(0,0,1))
