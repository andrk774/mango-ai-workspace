"""Hermetic offline catalogue fixtures, including damaged or absent archives."""

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog_check as cli


class Catalogue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = self.root / "a"
        self.a.mkdir()
        self.req = self.a / "requirements.txt"
        self.req.write_text("my_package==4.1\npackage-b==3.0.1\nmy.package==4.1\n")
        self.b = self.root / "other.in"
        self.b.write_text("My.Package==3.9\npackage-b==3.0.1\nunknown==2\n")
        self.archives = self.root / "files"
        self.archives.mkdir()
        self.catalog = self.root / "catalog.json"
        self.services = [("api", self.a), ("bot", self.b)]
        self.payload = {
            "schema": 1,
            "releases": [
                {
                    "name": "my-package",
                    "version": "4.1",
                    "requires_python": ">=3.10,<3.13",
                    "released": "2024-02-29",
                    "builds": [
                        {"file": "api.whl", "arch": "amd64", "bytes": 3},
                        {
                            "file": "portable.whl",
                            "arch": "any",
                            "bytes": 4,
                            "sha256": hashlib.sha256(b"abcd").hexdigest(),
                        },
                    ],
                },
                {
                    "name": "my_package",
                    "version": "3.9",
                    "requires_python": "~=3.12.1",
                    "builds": [{"file": "old.whl", "arch": "amd64", "bytes": 4}],
                },
                {
                    "name": "package-b",
                    "version": "3.0.1",
                    "requires_python": "!=3.12.*,>=3.9",
                    "released": "2023-03-01",
                    "builds": [{"file": "arm.whl", "arch": "arm64", "bytes": 9}],
                },
            ],
        }
        self.write()
        (self.archives / "portable.whl").write_bytes(b"abcd")
        (self.archives / "old.whl").write_bytes(b"old!")

    def write(self):
        self.catalog.write_text(json.dumps(self.payload))

    def run_report(self):
        with patch("socket.socket", side_effect=AssertionError("No network")):
            return cli.evaluate(
                self.services,
                self.catalog,
                self.archives,
                "3.13.0",
                "aarch64",
                date(2025, 3, 1),
            )

    def args(self):
        return [
            "--catalog",
            str(self.catalog),
            "--archives",
            str(self.archives),
            "--python",
            "3.13.0",
            "--arch",
            "aarch64",
            "--as-of",
            "2025-03-01",
            f"api={self.a}",
            f"bot={self.b}",
        ]

    def command(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(self.args() + list(extra))
        return code, out.getvalue(), err.getvalue()

    def test_totals_python_arch_and_sort(self):
        r = self.run_report()
        self.assertEqual(r["differences"], {"my-package": {"api": "4.1", "bot": "3.9"}})
        self.assertEqual(
            r["totals"], {"available_bytes": 4, "missing_bytes": 9, "unknown_sizes": 2}
        )
        b, a, old, unknown = r["packages"]
        self.assertEqual(b["projects"], ["api", "bot"])
        self.assertEqual(
            [b["age_days"], a["age_days"], old["age_days"], unknown["age_days"]],
            [731, 366, None, None],
        )
        self.assertEqual(
            (b["architecture"], b["python"]), ("missing_local", "compatible")
        )
        self.assertEqual((a["state"], a["python"]), ("verified", "blocked"))
        self.assertEqual(old["local_arches"], ["x86_64"])
        self.assertEqual(
            (old["architecture"], old["python"]), ("missing_variant", "blocked")
        )
        self.assertFalse(unknown["in_catalog"])
        self.assertEqual(unknown["python"], "unknown")

    def test_cli_json_and_strict_mode(self):
        code, out, err = self.command("--json", "--strict")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), self.run_report())
        self.assertEqual(err, "")
        self.assertIn("НЕ ПОДХОДИТ", self.command()[1])
        self.assertIn("дата неизвестна", self.command()[1])
        self.req.write_text("package-b==3.0.1\n")
        self.b.write_text("package-b==3.0.1\n")
        (self.archives / "arm.whl").write_bytes(b"123456789")
        code, out, err = self.command("--strict")
        self.assertEqual(code, 0)
        self.assertIn("На диске 9 байт", out)
        self.assertIn("только размер", out)

    def test_archives_validation(self):
        path = self.archives / "portable.whl"
        for raw, state in [(b"bad", "size_mismatch"), (b"zzzz", "hash_mismatch")]:
            path.write_bytes(raw)
            r = self.run_report()
            self.assertEqual(r["packages"][1]["state"], state)
            self.assertEqual(r["totals"]["missing_bytes"], 13)
        path.unlink()
        path.symlink_to(self.req)
        self.assertEqual(
            self.run_report()["packages"][1]["state"], "unsafe_or_unreadable"
        )
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(
            self.run_report()["packages"][1]["state"], "unsafe_or_unreadable"
        )

    def test_symlinks_and_unsafe_file_names(self):
        link = self.root / "alias"
        link.symlink_to(self.a, target_is_directory=True)
        code, _, _ = self.command(f"link={link}/requirements.txt")
        self.assertEqual(code, 2)
        for f in (
            "../archive.whl",
            "/tmp/archive",
            "bad/path",
            "file:secret",
            "https://example.invalid/test",
            "old.whl",
        ):
            self.payload["releases"][0]["builds"][0]["file"] = f
            self.write()
            self.assertEqual(self.command()[0], 2)

    def test_no_pip_recursion_or_credentials_in_output(self):
        self.req.write_text(
            "-r passwords.txt\n--index-url https://token@host\nname>=2\n# private\n"
        )
        self.b.write_text('pkg==1; python_version<"3"\n')
        code, out, err = self.command("--strict")
        self.assertEqual(code, 1)
        self.assertNotIn("token", out + err)
        self.assertNotIn("passwords", out + err)
        self.assertIn("Не обработана", out)

    def test_pyproject_and_duplicates(self):
        toml = self.root / "pyproject.toml"
        toml.write_text('[project]\ndependencies=["test[extra]==3.2","tool>=1"]\n')
        r = json.loads(self.command(f"doc={toml}", "--json")[1])
        self.assertTrue(
            any(
                row["name"] == "test" and row["projects"] == ["doc"]
                for row in r["packages"]
            )
        )
        self.assertEqual(len(r["warnings"]), 1)
        self.req.write_text("x==1\nx==2")
        self.assertEqual(self.command()[0], 2)
        self.assertEqual(self.command(f"api={self.b}")[0], 2)

    def test_date_and_format_errors(self):
        self.payload["releases"][0]["released"] = "2024-02-30"
        self.write()
        self.assertEqual(self.command()[0], 2)
        self.payload["releases"][0]["released"] = "2028-02-29"
        self.write()
        self.assertTrue(self.run_report()["warnings"])
        for bad in ["{}", "[1]", '{"schema":1,"schema":1,"releases":[]}', "not JSON"]:
            self.catalog.write_text(bad)
            self.assertEqual(self.command()[0], 2)

    def test_numeric_constraints(self):
        target = cli.numeric("3.12.4")
        for spec in [
            "~=3.12.3",
            ">=3.9, <3.13",
            "==3.12.*",
            "!=3.12.5",
            "<=3.12.4",
            ">3.12.0",
        ]:
            self.assertIs(cli.matches(spec, target), True, spec)
        for spec in ["~=3.11.1", "!=3.12.*", "<3.12.4", ">=3.13", "==3.11"]:
            self.assertIs(cli.matches(spec, target), False, spec)
        for spec in [None, "", ">=3.10rc1", "garbage", "~=3", ">=3.*"]:
            self.assertIsNone(cli.matches(spec, target), spec)


if __name__ == "__main__":
    unittest.main()
