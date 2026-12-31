import unittest, sys, sqlite3, hashlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab_tools as tools


class Tools(unittest.TestCase):
    def test_sql(self):
        sql = "CREATE TABLE a(id integer primary key);CREATE TABLE b(ref int NOT NULL REFERENCES a(id))"
        self.assertIn("обязательно → a.id", tools.foreign_keys(sql)[0])
        with self.assertRaises((sqlite3.Error, ValueError)):
            tools.foreign_keys(sql + ";ATTACH 'x' AS t;")
        self.assertEqual(
            [x["loss"] for x in tools.precision(["0.1", "0.5", "9007199254740993"])],
            [True, False, True],
        )

    def test_python(self):
        src = "def f(a,b,c):return b"
        self.assertEqual(tools.python_parameters(src, ["a"]), [["f", "c", 1, 11]])
        self.assertEqual(tools.numeric(1.5, ">6.2f"), "|  1.50|")
        with self.assertRaises(ValueError):
            tools.numeric(0, "10000.2f")
        rows = tools.compatibility(src)
        self.assertTrue(all(len(row) == 1 for row in rows))

    def test_dependencies(self):
        graph = {
            "packages": {
                "": {"dependencies": {"a": "1", "b": "1", "x": "file:../bad"}},
                "node_modules/a": {"dependencies": {"target": "2"}},
                "node_modules/b": {"dependencies": {"target": "2"}},
            }
        }
        data = tools.dependencies(graph, "target", [])
        self.assertEqual(data["chains"], [["a", "target"], ["b", "target"]])
        self.assertEqual(data["unavailable"], [("", "x", "../bad")])

    def test_timeline(self):
        runs = [dict(tests={"t": v}, sha256="test") for v in ("pass", "fail", "pass")]
        self.assertEqual(tools.flaky(runs)[0][3], 2)
        self.assertEqual(tools.shrink("abc", "json")[0], "")
        digest = hashlib.sha256("a\n🍋".encode()).hexdigest()
        self.assertEqual(
            tools.gaps("a", "a\n🍋", dict(sha256=digest, missing_lines=[1, 2])), [2]
        )
        self.assertEqual(tools.selection("a\n🍋", digest, 2, 3)["end"]["character"], 2)
        with self.assertRaises(ValueError):
            tools.selection("a", "x", 0, 1)
        records = [
            dict(complete=v != 2, version=v, fingerprints=["a"] if v == 1 else [])
            for v in range(1, 5)
        ]
        self.assertEqual(tools.fixed(records), [["a", 1, 3]])

    def test_api(self):
        response = {
            "200": {"content": {"application/json": {"example": {"order": 11}}}}
        }
        spec = {"paths": {"/orders/{id}": {"get": {"responses": response}}}}
        self.assertEqual(
            tools.contracts(spec, "GET", "/orders/11")["body"]["order"], 11
        )
        self.assertEqual(
            tools.routes("fetch('/api?q=1'); client.post(url)"),
            [["GET", "/api", 1], ["POST", "?", 1]],
        )
        self.assertEqual(
            tools.labels({"doc": "<button>Hi</button><button data-i18n>ok</button>"}),
            [["doc", 1, "Hi"]],
        )
        self.assertEqual(
            tools.merge(
                {"a": "Hi"}, {"a": "Hi", "b": "New"}, {"a": "Привет", "b": "Мимо"}
            ),
            dict(translations={"a": "Привет"}, review=["b"]),
        )
