import unittest
from lab_tools import python_parameters, scope_report, contracts, modules


class Sources(unittest.TestCase):
    def test_names(self):
        src = "def price(rate):\n def tax(rate): return rate*2\n return tax(5)"
        self.assertEqual(python_parameters(src), [["price", "rate", 1, 11]])
        for text in (
            "return lambda: rate",
            "return [rate*x for x in []]",
            "rate=rate+1",
        ):
            self.assertFalse(python_parameters("def f(rate): " + text))
        for text in (
            "return [rate for rate in []]",
            "return lambda rate: rate",
            "rate=3;return rate",
        ):
            self.assertEqual(python_parameters("def f(rate): " + text)[0][1], "rate")
        self.assertEqual(python_parameters("def f(x: x): return 0")[0][1], "x")
        r = scope_report("""amount=2
def f(x=amount):
    if x: y=3
    def add():
        nonlocal x
        x+=1
        return x
    return add
amount=5
def duplicate(): pass
def duplicate(): pass
try: pass
except Exception as exc: pass
print(exc)""")
        self.assertEqual(r["defaults"][0]["at_definition"], "2")
        self.assertEqual(r["defaults"][0]["later_assignments"], ["5"])
        self.assertEqual(
            r["writes"], [{"line": 6, "declaration": 2, "scope": "f", "name": "x"}]
        )
        self.assertEqual(r["nonlocal"], [[5, ["x"]]])
        self.assertTrue(r["parameters"][0]["closure"])
        self.assertTrue(any("y" in x["conditional"] for x in r["availability"]))
        self.assertEqual(r["expired"][0][0], "exc")
        self.assertEqual(r["defaults"][0]["expression"], "amount")
        self.assertEqual(r["shadowed"], [["duplicate", 10, 11]])

    def test_contract(self):
        response = {
            "content": {
                "application/json": {
                    "example": "specific",
                    "examples": {"a": {"$ref": "#/components/examples/a"}},
                },
                "text/plain": {"example": "text"},
            }
        }
        item = {
            "parameters": [{"in": "header", "name": "X"}],
            "get": {
                "requestBody": {
                    "content": {"application/json": {"examples": {"a": {}, "b": {}}}}
                },
                "responses": {
                    "200": response,
                    "204": {},
                    "default": {
                        "content": {"application/json": {"example": "fallback"}}
                    },
                },
            },
        }
        spec = {
            "paths": {
                "/trips/{id}": {"get": {"responses": {"200": {}}}},
                "/trips/me": item,
            },
            "components": {"examples": {"a": {"value": "ok"}}},
        }
        for _ in range(2):
            reply = contracts(spec, "GET", "/trips/me?page=2")
            self.assertEqual(reply["body"], "specific")
            self.assertEqual(reply["unpaired"], ["b"])
            self.assertFalse(reply["parameters"][0]["required"])
            spec["paths"] = dict(reversed(spec["paths"].items()))
        self.assertIsNone(contracts(spec, "GET", "/trips/me", 204)["body"])
        self.assertEqual(contracts(spec, "GET", "/trips/me", 418)["source"], "default")
        self.assertEqual(contracts(spec, "get", "/trips/me", example="a")["body"], "ok")
        self.assertEqual(
            contracts(spec, "get", "/trips/me", accept="application/json;q=0, */*")[
                "body"
            ],
            "text",
        )
        with self.assertRaisesRegex(ValueError, "GET"):
            contracts(spec, "POST", "/trips/me")
        with self.assertRaises(ValueError):
            contracts(spec, "get", "/trips/me", accept="*/*;q=0")
        spec["components"]["examples"]["a"] = {"$ref": "#/components/examples/a"}
        with self.assertRaises(ValueError):
            contracts(spec, "get", "/trips/me", example="a")

    def test_modules(self):
        src = {
            "pkg/a.py": "from .sub import b\n# import misc\n__all__=['go']",
            "pkg/sub/b.py": "from .. import a\n__import__(value)",
            "misc.py": "pass",
            "pkg.py": "pass",
            "pkg/__init__.py": "pass",
            "reader.py": "import pkg\nif TYPE_CHECKING: import last",
            "last.py": "import reader",
        }
        r = modules(
            src, before={}, history=[list(src), ["pkg/a.py", "pkg.py"]], move="pkg/sub"
        )
        self.assertIn("pkg/a.py", r["cycles"][0])
        self.assertIn("last.py", r["typing_cycles"][0])
        self.assertEqual(r["dependencies"]["reader.py"], ["pkg/__init__.py"])
        self.assertEqual(r["added"]["pkg/a.py"], ["pkg/sub/b.py"])
        self.assertEqual(r["exports"]["pkg/a.py"]["names"], ["go"])
        self.assertEqual(r["dynamic"], [["pkg/sub/b.py", 2, "value"]])
        self.assertEqual(r["together"][0]["count"], 2)
        self.assertEqual(len(r["move"]), 2)
