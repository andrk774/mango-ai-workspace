import tempfile
import unittest
from pathlib import Path

import bridge


class Exchange(unittest.TestCase):
    def test_issues(self):
        data = {"src/a.py": "# TODO edit\n"}
        rows = bridge.markers(data)
        self.assertEqual(bridge.compare_todos(data, rows)["совпали"], [("src/a.py", 1)])
        report = {
            "version": "2.1.0",
            "runs": [
                {
                    "artifacts": [
                        {
                            "location": {"uri": "src/a.py"},
                            "hashes": {"sha-256": rows[0]["sha256"]},
                        }
                    ],
                    "results": [
                        {
                            "ruleId": "docs",
                            "message": {"text": "note"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"index": 0},
                                        "region": {"startLine": 1},
                                    }
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        self.assertEqual(bridge.diagnostics(data, report)[0]["line"], 1)
        with self.assertRaises(ValueError):
            bridge.diagnostics({"src/a.py": "changed"}, report)
        rows[0]["path"] = "../a.py"
        with self.assertRaises(ValueError):
            bridge.compare_todos(data, rows)
        report["runs"][0]["artifacts"][0]["location"]["uri"] = "/a.py"
        with self.assertRaises(ValueError):
            bridge.diagnostics(data, report)

    def test_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            (root / "a/readme.md").write_text("![banner](img.png)")
            (root / "a/img.png").write_bytes(b"\x00\x03")
            (root / "b/.editorconfig").write_text(
                "[*]\nend_of_line = lf\nindent_size = 4"
            )
            allowed = bridge.scope({"docs": ["a"], "code": ["b"]}, "docs")
            data = bridge.snapshot(root, allowed=allowed, omit_images=True)
            self.assertEqual(list(data), ["a/readme.md"])
            review = bridge.report(root, True)
            self.assertEqual(review["missing_images"][0]["resource"], "a/img.png")
            self.assertEqual(review["editorconfig"][1]["status"], "вручную")
            with self.assertRaises(ValueError):
                bridge.scope({"docs": ["a"], "code": ["A/b"]}, "docs")
            with self.assertRaises(ValueError):
                bridge.scope({"docs": ["../docs"]}, "docs")
            with self.assertRaises(ValueError):
                bridge.snapshot(root, allowed=("absent",))

    def test_eol_and_empty_file_diff(self):
        def delta(old, new):
            return bridge.lines(
                {} if old is None else {"a": old},
                {} if new is None else {"a": new},
                "a",
            )

        self.assertIn("Нет перевода", delta("a", "a\n"))
        self.assertIn("CRLF", delta("a\r\n", "a\n"))
        self.assertIn("пустой", delta("", None))
        self.assertIn("пустой", delta(None, ""))
        self.assertFalse(delta("x\n", "x\n"))

    def test_verify_selected_scope(self):
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root / "tree"
            (tree / "docs").mkdir(parents=True)
            (tree / "other.py").write_text("other")
            (tree / "docs" / "pic.png").write_bytes(b"\x00")
            item = tree / "docs" / "page.md"
            item.write_text("unchanged")
            plan = root / "plan.json"
            plan.write_text('{"docs":["docs"]}')

            def run(mode):
                out = io.StringIO()
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            "bridge.py",
                            mode,
                            str(tree),
                            str(root / "docs.zip"),
                            "--scopes",
                            str(plan),
                            "--group",
                            "docs",
                            "--omit-images",
                        ],
                    ),
                    redirect_stdout(out),
                ):
                    bridge.main()
                return out.getvalue()

            run("pack")
            self.assertIn("совпадают", run("verify"))
            self.assertIn("совпадают", run("diff"))
            item.write_text("changed")
            self.assertIn("~ docs/page.md", run("diff"))
            with self.assertRaises(SystemExit) as caught:
                run("verify")
            self.assertEqual(caught.exception.code, 1)
