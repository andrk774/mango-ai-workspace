"""Real DB, local project snapshots and bounded substitutes for driver and provider."""

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch, Mock
import test_workspace as base
import accelerator
import analysis
import bridge
import catalog_check
import compare_runs
import manage
import model_lab
import operations
import store as s
import worker


class Tables(unittest.TestCase):
    def report(self, before, after, **config):
        return analysis.analyze(
            "data", json.dumps(dict(before=before, after=after, **config))
        )

    def test_disappeared_and_changed_type(self):
        row = [{"i": 1}]
        self.assertIn("отсутствует", self.report(row, [])[0])
        for v in ("1", True, None):
            self.assertIn("тип", self.report(row, [{"i": v}])[0])
        self.assertIn("не найдено", analysis.data_report('{"before":[{"i":1}]}')[0])

    def test_data_keys_and_rules(self):
        values = [dict(id=i, city="a") for i in [1, 2]]
        self.assertIn(
            "не найдено", self.report(values, values[::-1], keys=["city", "id"])[0]
        )
        with self.assertRaisesRegex(ValueError, "повтор"):
            self.report(values, values, keys=["city"])
        rows = self.report(
            [dict(id="0035", place="Сочи, Россия", t=1.1, w=1)],
            [dict(id="35", city="Сочи", country="Россия", t=1.11, w=1.02)],
            tolerance={"t": 0.01, "w": 0.01},
            split={"place": ["city", "country"]},
            width={"id": 4},
        )
        self.assertEqual(len(rows), 3, rows)
        self.assertIn("длина", rows[0])
        self.assertIn("числа", rows[2])
        self.assertEqual(
            self.report([dict(a=1)] * 520, [dict(a=2)] * 520)[-1],
            "Показаны первые 500 строк. Скрыто ещё 20.",
        )
        rows = self.report(
            [dict(k="a", n=1), dict(k="b", n=1)],
            [dict(k="a", n=0), dict(k="b", n=2)],
            totals=["k", "n"],
        )
        self.assertEqual(len([r for r in rows if "итог группы" in r]), 2)

    def test_css(self):
        text = """/* --c:var(--d); #bda */ .x { --a:var(--b); --b:var(--a);content:"animation: hey;" }
        .b { --x:var(--y); --y:var(--z);--z:#fff; color:#ffffff; margin:13px; animation:spin infinite; }
        @media(max-width:767px) {}
        @media(min-width:769px) {}"""
        output = str(analysis.analyze("check", {"test.css": text}))
        for needle in [
            "--a → --b → --a",
            "--x → --y → --z → #fff",
            "#ffffff · записей 2",
            "13 px",
            "768",
            "prefers-reduced-motion",
        ]:
            self.assertIn(needle, output)
        self.assertNotIn("#bda", output)

    def test_packages(self):
        info = catalog_check.package_info(
            {
                "json.py": "import json\n__all__=['X']",
                "pyproject.toml": '[project]\ndynamic=["version"]\nreadme="Readme.md"\n[project.scripts]\nlaunch="json:start"\n[project.optional-dependencies]\ntests=["foo>=1"]\ndev=["foo"]',
                "README.md": "hello",
            }
        )
        self.assertEqual(info["exports"], {"json": ["X"]})
        self.assertEqual(info["extra_groups"], {"foo": ["dev", "tests"]})
        self.assertEqual(info["version"], "dynamic")
        for issue in ["json · модуль", "project.scripts.launch", "README.md"]:
            self.assertIn(issue, str(info["issues"]))
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "mango-1-py3-none-any.whl"
            with zipfile.ZipFile(file, "w") as z:
                z.writestr("mango-1.dist-info/METADATA", "Name: mango\nVersion: 2\n")
            result = catalog_check.wheel_info(file, ["template.htm"])
            self.assertEqual(result["missing"], ["template.htm"])
            self.assertFalse(result["match"])

    def test_patch(self):
        src = {"old/a": "x", "two": "x", "image": "not a real image"}
        header = "From: author\nSubject: test\ndiff --git a/old/a b/new/a\n--- a/old/a\n+++ b/new/a\n"
        hunk = "@@ -1 +1 @@\n-x\n\\ No newline at end of file\n+x\n"
        result = bridge.patch_report(src, header + hunk)
        self.assertFalse(result["blocked"])
        self.assertEqual(result["directories"], {"old": 1, "new": 1})
        self.assertTrue(result["files"][0]["sections"][0]["last_newline_changed"])
        self.assertTrue(bridge.patch_report(src, header + hunk + hunk)["blocked"])
        self.assertTrue(bridge.patch_report({"old/a": "bad"}, header + hunk)["blocked"])
        self.assertFalse(
            bridge.patch_report({"new/a": "x\n"}, header + hunk, True)["blocked"]
        )
        result = bridge.patch_report(
            src,
            header
            + hunk
            + "diff --git a/two b/two\nold mode 100644\nnew mode 100755\ndiff --git a/image b/image\nGIT binary patch\n",
        )
        self.assertEqual(result["unsupported"], 1)
        self.assertEqual(result["files"][1]["changed_lines"], 0)
        self.assertEqual(len(result["declared_header"]), 2)


class Diagnostics(unittest.TestCase):
    def test_cgroup_cpu_is_required_in_bootstrap(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            (path / "memory.max").write_text(str(192 * 2**20))
            (path / "pids.max").write_text("12")
            self.assertFalse(worker.limits(path))
            for limit, valid in [
                ("max 100000", False),
                ("0 1", False),
                ("1 0", False),
                ("1 2", True),
                ("501 1000", False),
            ]:
                (path / "cpu.max").write_text(limit)
                self.assertIs(worker.limits(path), valid)
            (path / "cpu.max").write_text("max 100000")
            with self.assertRaises(SystemExit) as error:
                exec(worker.BOOT.replace("/sys/fs/cgroup", d), {})
            self.assertEqual(error.exception.code, 78)
            compile(worker.PROBE, "probe", "exec")
        for err, reason in [
            (b"no such image", "образ"),
            (b"cgroup unavailable", "cgroup"),
            (b"connect", "Docker"),
        ]:
            with patch(
                "worker.subprocess.run", return_value=Mock(returncode=125, stderr=err)
            ):
                with self.assertRaisesRegex(RuntimeError, reason):
                    worker.preflight()
        with patch(
            "worker.subprocess.run",
            side_effect=[subprocess.TimeoutExpired("docker", 20), None],
        ) as call:
            with self.assertRaisesRegex(RuntimeError, "Истекло"):
                worker.preflight()
            self.assertEqual(call.call_count, 2)

    def test_memory_identity_and_truncated_tree(self):
        with (
            patch("accelerator.start_ticks", side_effect=[1, 1, 2, 2]),
            patch("accelerator.sample", return_value={"rss_kib": 4, "devices": {}}),
        ):
            with self.assertRaisesRegex(ValueError, "процесс"):
                accelerator.measured(dict, os.getpid(), None)
        with (
            patch.object(Path, "is_file", return_value=False),
            patch(
                "accelerator.os.listdir", return_value=[str(i) for i in range(2, 262)]
            ),
            patch("builtins.open", unittest.mock.mock_open(read_data=b"2 (x) S 1 ")),
        ):
            tree = accelerator.children(1)
        self.assertTrue(tree.truncated)
        self.assertEqual(len(tree), 256)
        with patch("accelerator.children", return_value=tree):
            row = accelerator.sample(1, None)
            self.assertTrue(row["incomplete"])
            self.assertEqual(row["process_limit"], 256)
        data = accelerator.telemetry(
            [
                dict(at=t, watts=50, thermal="Active" if t == 3 else None)
                for t in [0, 3, 6, 9, 10]
            ]
        )
        self.assertEqual(
            data,
            dict(
                max_gap_s=3,
                thermal_samples=[2],
                energy_j=500,
                process_limit=None,
                incomplete=False,
            ),
        )
        with patch(
            "accelerator.query", side_effect=[[["a", "N/A"], ["b", "200"]], [["b"]]]
        ):
            cards = accelerator.inventory()
        self.assertIsNone(cards[0]["free_mib"])
        self.assertTrue(cards[1]["busy"])
        with patch(
            "accelerator.subprocess.run",
            return_value=Mock(
                stdout="GPU 0: a (UUID: one)\n MIG 1g (UUID: x)\n MIG 1g (UUID: y)\n"
            ),
        ):
            self.assertEqual(
                [i["partition"] for i in accelerator.partitions()], ["x", "y"]
            )

    def test_model_estimates(self):
        self.assertIsNone(
            model_lab.phases(dict(eval_count=0, eval_duration=5000), 10)[1]
        )
        self.assertEqual(
            model_lab.phases(dict(eval_count=1, eval_duration=1000000), 10)[0]["other"],
            9,
        )
        self.assertEqual(
            [r[0] for r in model_lab.schedule(["a", "b"], [20], 2, False)], list("abba")
        )
        rows = [
            dict(
                model="test",
                digest=d,
                words=n,
                total_ms=t,
                sample_type="ru",
                prefix="same",
            )
            for d, n, t in [
                ("a", 4, 1),
                ("a", 4, 2),
                ("a", 4, 8),
                ("a", 8, 11),
                ("b", 4, 10),
            ]
        ]
        model_lab.statistics_for(rows, 9)
        self.assertEqual(rows[0]["median_ms"], 2)
        self.assertEqual(rows[3]["max_words_within_budget"], 4)
        self.assertEqual(rows[4]["median_ms"], 10)
        with (
            patch(
                "model_lab.model_entry", side_effect=[{}, dict(size=400, size_vram=200)]
            ),
            patch(
                "model_lab.api",
                return_value=closing(
                    __import__("io").BytesIO(b'{"response":"ok","done":true}\n')
                ),
            ),
        ):
            self.assertEqual(
                model_lab.series("example", 1, 512, 0)["weights_vram_pct"], 50
            )
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("model_lab.model_entry", return_value={"digest": "a"}),
            patch(
                "model_lab.series",
                side_effect=[dict(total_ms=2), dict(total_ms=1), OSError()],
            ),
        ):
            name = Path(folder) / "series"
            with self.assertRaises(SystemExit):
                model_lab.main(["--repeat", "3", "--journal", str(name)])
            self.assertEqual(len(name.read_text().splitlines()), 2)

    def test_benchmark_safety(self):
        def row(t, stdout="hello", quota="1 2"):
            return dict(
                image="image",
                exit=0,
                truncated=False,
                stdout=stdout,
                stderr="",
                telemetry=dict(
                    elapsed_ms=t, series=[[0, t, 0]], limits={"cpu.max": quota}, cpus=1
                ),
            )

        groups = [
            [row(100)],
            [row(110), row(120), dict(timeout=True), dict(timeout=True), row(115)],
        ]
        result = compare_runs.compare_measurements(groups)
        self.assertTrue(result["over_budget"])
        self.assertEqual(
            result["results"][1], dict(median_ms=115, timeouts=2, peak_bytes=[110, 120])
        )
        for changed in [row(10, "different"), row(10, quota="1 3")]:
            self.assertIsNone(
                compare_runs.compare_measurements([groups[0], [changed]])["ratio"]
            )


class ReleaseServices(unittest.TestCase):
    setUp = base.Workspace.setUp

    def test_expiring_membership(self):
        d = dict(
            name="boris", role="edit", until=s.now() + 20, shell=False, reason="review"
        )
        self.a.post(self.u + "/members", json=d).raise_for_status()
        self.assertEqual(self.b.get(self.u).status_code, 200)
        with patch("store.now", return_value=d["until"]):
            self.assertEqual(self.b.get(self.u).status_code, 404)
            self.assertFalse(self.b.get("/api/me").json()["projects"])
            self.assertFalse(self.b.get("/api/review-queue").json())
            self.assertEqual(
                self.b.put(self.u + "/files", json=self.file).status_code, 404
            )
            self.assertEqual(self.a.get(self.u).json()["rev"], 1)
        self.a.post(self.u + "/members", json=dict(d, role="remove")).raise_for_status()
        self.a.post(self.u + "/members", json=dict(d, shell=True)).raise_for_status()
        self.assertTrue(self.b.get(self.u).json()["rights"]["shell"])
        self.assertIn("review", str(self.a.get(self.u).json()["events"]))

    def test_rights_renewal_and_new_membership(self):
        url=self.u+"/members"
        grant=dict(name="boris",role="edit",shell=True,ollama=True)
        self.a.post(url,json=grant).raise_for_status()
        with s.db(True) as c:
            c.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)",(self.id,1,"boris",1,"pending","","[]",s.now()))
        self.a.post(url,json=dict(grant,until=s.now()+900)).raise_for_status()
        self.assertTrue(s.availability("boris",None)["assignments"])
        self.a.post(url,json=dict(name="boris",role="remove")).raise_for_status()
        self.a.post(url,json=dict(name="boris",role="edit")).raise_for_status()
        rights=self.b.get(self.u).json()["rights"]
        self.assertFalse(rights["shell"] or rights["ollama"])
        self.assertEqual(self.b.post(self.u+"/ask",json=dict(provider="shell",rev=1,path="main.py",confirm=True,question="test")).status_code,403)
        self.assertFalse(s.availability("boris",None)["assignments"])
        stale=self.a.post(url,json=grant,headers={"Sec-Fetch-Site":"same-origin"})
        self.assertEqual(stale.status_code,409)
        self.assertFalse(self.b.get(self.u).json()["rights"]["shell"])

    def test_backup_failure_and_restore(self):
        operations.pause(True)
        initial = manage.backup()
        info = manage.verify(initial)
        self.assertTrue(info["draining"])
        self.assertEqual(info["versions"], 1)
        self.assertEqual(info["projects"], 1)
        self.assertTrue(initial.with_suffix(".json").exists())
        with patch("manage.os.link", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                manage.backup()
        with patch("manage.shutil.disk_usage", return_value=Mock(free=0)):
            with self.assertRaisesRegex(ValueError, "освободите"):
                manage.backup()
        self.assertTrue(initial.is_file())
        self.assertEqual(len(manage.backup_plan()), 1)
        recovered = manage.recover_project(initial, self.id, "boris")
        self.assertNotEqual(self.id, recovered["id"])
        self.assertEqual(
            self.b.get("/api/projects/" + recovered["id"]).json()["files"],
            base.files.SAMPLE,
        )
        self.assertEqual(self.b.get(self.u).status_code, 404)
        invalid = initial.with_name("broken.db")
        shutil.copyfile(initial, invalid)
        with closing(sqlite3.connect(invalid)) as c:
            c.execute("UPDATE versions SET body=x'4142'")
            c.commit()
            with self.assertRaisesRegex(ValueError, self.id + ".*1"):
                manage.verify(invalid)
            c.execute("PRAGMA user_version=42")
        with self.assertRaisesRegex(ValueError, "схемы 42"):
            manage.verify(invalid)

    def test_queue_receipt(self):
        manage.take({})
        task = dict(
            rev=1,
            provider="shell",
            confirm=True,
            path="main.py",
            question="private",
            requestId="a" * 32,
        )
        first = self.a.post(self.u + "/ask", json=task).json()
        self.assertEqual(
            first["id"], self.a.post(self.u + "/ask", json=task).json()["id"]
        )
        job = manage.take({})
        delivery = dict(job, result=["ok", 0, 0, 0])
        self.assertFalse(manage.finish(dict(delivery, lease="older")))
        self.assertTrue(manage.finish(delivery))
        self.assertTrue(manage.finish(delivery))
        self.assertFalse(manage.finish(dict(delivery, result=["different", 0, 0, 0])))
        with s.db(True) as c:
            self.assertEqual(
                c.execute("SELECT count(*) FROM receipts").fetchone()[0], 1
            )
            self.assertEqual(
                [r[0] for r in c.execute("SELECT stage FROM transitions ORDER BY seq")],
                ["queued", "running", "done"],
            )
            c.execute("UPDATE jobs SET provider='gemini',status='expired'")
            self.assertTrue(
                operations.queue_view(c)["jobs"][0]["external_outcome_unknown"]
            )
        log = operations.diagnostics()
        for token in ("private", "Остров", "anna"):
            self.assertNotIn(token, str(log))

    def test_ui_revision_guard_and_rotation(self):
        with s.db(True) as c:
            c.executemany(
                "INSERT INTO incidents(ts,operation,status,ms) VALUES(?,?,?,?)",
                [(s.now(), "POST sample", 400, 10)] * 2000,
            )
        code = operations.incident("startup", 0, 0)
        self.assertIsNone(code)
        report = operations.diagnostics()
        self.assertTrue(report["truncated"])
        self.assertEqual(len(report["events"]), 2000)
        self.assertEqual(report["error_groups"][0]["count"], 1999)
        self.assertEqual(
            self.a.put(
                self.u + "/files", json=self.file, headers={"X-Mango-UI": "1"}
            ).status_code,
            409,
        )
        self.assertEqual(self.a.get(self.u).json()["rev"], 1)

    def test_sessions_and_incident(self):
        s.availability("boris", s.now() + 100)
        self.assertEqual(self.b.get("/api/me").status_code, 401)
        s.availability("boris", 0)
        self.b.post(
            "/api/login", json=dict(name="anna", password="just-for-tests-123")
        ).raise_for_status()
        rows = self.a.get("/api/sessions").json()
        remote = next(r for r in rows if not r["current"])
        self.a.post("/api/sessions/" + remote["ref"] + "/close").raise_for_status()
        self.assertEqual(self.a.get("/api/me").status_code, 200)
        self.assertEqual(self.b.get("/api/me").status_code, 401)
        error = self.a.get("/api/projects/does-not-exist").headers["X-Mango-Incident"]
        diagnostics = operations.diagnostics()
        self.assertIn(error, str(diagnostics))
        self.assertNotIn("does-not-exist", str(diagnostics))
        operations.publish("maintenance", s.now() + 10)
        self.assertEqual(
            self.a.get("/api/availability").json()["bulletin"]["text"], "maintenance"
        )
        with patch("store.now", return_value=s.now() + 12):
            self.assertIsNone(self.a.get("/api/availability").json()["bulletin"])

    def test_rotation_counter_and_fault_guidance(self):
        now = s.now()
        with patch("store.now", return_value=now - 180):
            code = operations.incident("POST /api/login", 401, 30)
        operations.recommendation(code, "Проверьте настройки", now + 10)
        self.assertEqual(operations.help_for(code), "Проверьте настройки")
        with patch("store.now", return_value=now + 11):
            self.assertIsNone(operations.help_for(code))
        operations.incident("startup", 0, 0)
        operations.incident("POST /api/login", 200, 8)
        timeline = operations.render_timeline(3600)
        self.assertIn("Пробел", timeline)
        self.assertIn("startup", timeline)
        self.assertIn('stroke="orange"', timeline)
        self.assertIn(None, operations.diagnostics(3600)["error_ratio"])
        first = manage.backup()
        second = manage.backup()
        first.with_suffix(".json").write_text('{"bytes":100,"duration_ms":2}')
        second.with_suffix(".json").write_text('{"bytes":100,"duration_ms":8}')
        self.assertEqual(manage.backup_plan()[0]["delta_ms"], 6)
        with patch.object(s, "HOME", s.HOME / "restore-final"):
            result = manage.restore(second)
            self.assertTrue({"copy_ms", "prepare_ms", "verify_ms"} <= result.keys())

    def test_paused_provider_does_not_block_local_checks(self):
        now = s.now()
        with s.db(True) as c:
            for number in range(3):
                c.execute(
                    """INSERT INTO jobs(id,project,author,provider,status,created,updated,answer)
                             VALUES(?,?,?,'gemini','failed',?,?,?)""",
                    (
                        str(number),
                        self.id,
                        "anna",
                        now,
                        now,
                        "Время ожидания истекло. Повтор не выполнялся.",
                    ),
                )
            c.execute("UPDATE task_counter SET value=(SELECT max(rowid) FROM jobs)")
            self.assertEqual(operations.paused_providers(c), ["gemini"])
            with patch("store.now", return_value=now + 61):
                self.assertEqual(operations.paused_providers(c), [])
        self.a.post(
            self.u + "/ask",
            json=dict(rev=1, path="main.py", provider="local", question="test"),
        ).raise_for_status()
        with s.db(True) as c:
            for ix, provider in enumerate(["local", "gemini", "gemini"]):
                c.execute(
                    "INSERT INTO jobs(id,provider,status,created,updated) VALUES(?,?,'queued',?,?)",
                    (str(100 + ix), provider, now - 60 + ix * 20, now - 60 + ix * 20),
                )
            status = operations.queue_view(c)
            self.assertTrue(status["jobs"][-3]["stalled"])
            self.assertFalse(status["jobs"][-2]["stalled"])
            self.assertIsNone(status["providers"]["gemini"]["forecast_s"])
            c.execute("UPDATE jobs SET status='cancelled' WHERE id='101'")
            follow = operations.queue_view(c)
            self.assertTrue(follow["jobs"][-2]["stopped_before_dispatch"])
            self.assertLess(
                follow["providers"]["gemini"]["oldest_wait_s"],
                status["providers"]["gemini"]["oldest_wait_s"],
            )

    def test_assignment_and_availability(self):
        assignment = s.availability("anna", None)
        self.assertEqual(
            assignment["owned"], [dict(id=self.id, title="Остров", sole_owner=True)]
        )
        record = dict(name="boris", role="read")
        self.a.post(self.u + "/members", json=record).raise_for_status()
        first = self.a.get(self.u).json()["members"][0]
        with patch("store.now", return_value=s.now() + 120):
            self.a.post(self.u + "/members", json=record).raise_for_status()
            s.availability("boris", s.now() + 20)
            changed = self.a.get(self.u).json()["members"][0]
            self.assertGreater(
                changed["rights"]["reviewAfter"], first["rights"]["reviewAfter"]
            )
            self.assertEqual(changed["absent"], s.now() + 20)
        manage.take({"tools": {"verified": 10}})
        first = self.a.get("/api/availability").json()
        manage.take({"tools": {"verified": 10}})
        self.assertEqual(
            first["verified"], self.a.get("/api/availability").json()["verified"]
        )
        operations.pause(True)
        current = self.a.get("/api/availability").json()
        self.assertFalse(current["terminal"])
        self.assertTrue(current["editor"] and current["local"])


class MoreChecks(unittest.TestCase):
    def test_import_aliases_and_support(self):
        config = {
            "pyproject.toml": '[project]\ndependencies=["Pillow"]\nrequires-python=">=3.10,!=3.11.*"\n',
            "script.py": "import PIL",
        }
        self.assertIn("имя пакета", str(analysis.requirements_report(config)))
        config["pyproject.toml"] += '[tool.mango.imports]\nPIL="Pillow"'
        self.assertNotIn("имя пакета", str(analysis.requirements_report(config)))
        self.assertEqual(
            catalog_check.package_info(config, ["3.10", "3.11", "3.12"])[
                "excluded_versions"
            ],
            ["3.11"],
        )
        css = """.foo { color:#111111; background:rgba(255,255,255,.5); --mango-backdrop:#ffffff}
        .foo { color:blue }
        .other { background:rgba(23,23,23,.3) }
        .bar {--x:var(--y);--y:#fff;color:var(--x)}"""
        out = str(
            analysis.analyze(
                "check",
                {
                    "main.css": css,
                    "a.html": '<div class="foo"></div><p class="x-{n}"></p>',
                },
            )
        )
        for token in [
            "одинаковый вес",
            "Контраст с --mango-backdrop",
            "неопределён",
            "динамические классы",
            "color → --x",
        ]:
            self.assertIn(token, out)
        original = {"a": "hello\n"}
        markup = bridge.patch_page(
            bridge.patch_report(
                original,
                "From: sender\nSubject: <tag>\n\nMy description\n---\ndiff --git a/a b/a\n@@ -1 +1 @@\n-hello\n+new\n",
            )
        )
        self.assertIn("&lt;tag&gt;", markup)
        self.assertIn("My description", markup)
        self.assertNotIn("<tag>", markup)
        self.assertEqual(original["a"], "hello\n")

    def test_run_program_measurements(self):
        from itertools import count

        seq = count()

        def runner(job, cfg):
            size = len(json.loads(job["payload"]["stdin"]))
            return (
                "",
                None,
                None,
                0,
                dict(
                    image="test",
                    exit=0,
                    truncated=False,
                    stdout=str(size),
                    stderr="",
                    telemetry=dict(
                        prepare_ms=13,
                        elapsed_ms=size + (next(seq) % 2),
                        limits={"cpu.max": "1 2"},
                        cpus=1,
                        series=[[0, 100, 0]],
                    ),
                ),
            )

        with (
            patch("worker.preflight"),
            patch("worker.execute", side_effect=runner),
            patch("bridge.snapshot", return_value={"main.py": "pass"}),
        ):
            with patch("time.monotonic", side_effect=[0, 2, 4, 6, 8, 10, 12, 14]):
                rows = compare_runs.growth(
                    "before", "after", 1, 10, [10, 20], 42, [7, 8]
                )
            first = rows[0]["measurements"]
            self.assertEqual([m["declared_revision"] for m in first], [7, 8])
            self.assertEqual(
                first[0]["runs"],
                [
                    dict(
                        timeout=False,
                        program_ms=10,
                        prepare_ms=13,
                        startup_and_io_ms=1990,
                    )
                ],
            )
            self.assertEqual(len(rows[0]["snapshots"]), 2)
            self.assertEqual(rows[0]["ratio"], 1.1)
            self.assertEqual(rows[1]["growth"][0], 2)
            self.assertEqual(
                compare_runs.inputs(42, 10),
                compare_runs.inputs(rows[0]["seed"], rows[0]["size"]),
            )
            self.assertEqual(len(rows[1]["startup_and_io_ms"]), 2)
        with tempfile.TemporaryDirectory() as tmp:
            left, right = Path(tmp) / "left.txt", Path(tmp) / "right.txt"
            left.write_text("1 0.001 0.001 0.001 0.001 a.py:2(foo)")
            right.write_text("3 0.004 0.002 0.002 0.002 a.py:2(foo)")
            self.assertEqual(
                compare_runs.profile_delta(left, right)[0],
                dict(function="a.py:2(foo)", calls=2, self_seconds=0.003),
            )

    def test_extra_modes(self):
        import contextlib, io

        output = io.StringIO()

        def row(model, n, context, temp, sample, prefix):
            return dict(
                words=n,
                model=model,
                total_ms=2 if prefix else 1,
                first_ms=1,
                cold=False,
                phase_ms=dict(load=0, prompt=0, eval=0, other=1),
            )

        with (
            patch("model_lab.series", side_effect=row),
            patch("model_lab.read", return_value=dict(version="1.2.3")),
            patch("model_lab.model_entry", return_value=dict(digest="sha")),
            contextlib.redirect_stdout(output),
        ):
            model_lab.main(
                [
                    "--sample",
                    "python",
                    "--prefix-test",
                    "--environment",
                    "--repeat",
                    "2",
                ]
            )
        report = json.loads(output.getvalue())
        self.assertEqual([r["prefix"] for r in report], ["same", "new", "same", "new"])
        self.assertEqual(report[1]["prefix_delta_ms"], 1)
        page = model_lab.chart(report)
        for token in ["Остаток", "1.2.3", "python", "ядро"]:
            self.assertIn(token, page)
        output = io.StringIO()
        gpu = "GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        with (
            patch("accelerator.dedicated", return_value=contextlib.nullcontext(1)),
            patch("accelerator.available", side_effect=[{gpu: 3000}, {gpu: 2990}]),
            patch("model_lab.run", return_value=[dict(observed=True)]),
            contextlib.redirect_stdout(output),
        ):
            model_lab.main(["--gpu", gpu])
        self.assertEqual(json.loads(output.getvalue())[0]["free_delta_mib"], -10)

    def test_kit_safety_and_layers(self):
        import release_kit

        with (
            patch("release_kit.manifest", return_value="sha256:expected"),
            patch("release_kit.docker", return_value="sha256:old") as docker,
        ):
            with self.assertRaisesRegex(ValueError, "другая сборка"):
                release_kit.install("saved.tar")
            docker.assert_called_once()
        values = release_kit.breakdown(
            [
                dict(Size=size, CreatedBy=action)
                for size, action in [
                    ("2MB", "install /usr/src/python"),
                    ("5kB", "pip install"),
                    ("1kB", "cp /src/index.html"),
                ]
            ]
        )
        self.assertEqual(
            values, dict(base=2000000, dependencies=5000, application=1000)
        )

    def test_engine_change_and_tmpfs_deficit(self):
        import contextlib, io

        # The host probes a new engine before announcing tools and receiving any task.
        events = []

        def stamp():
            events.append("probe")
            return {"verified": s.now()}

        def invoke(*args, **kwargs):
            events.append(args[0][-1])
            return Mock(stdout=b"null")

        with (
            patch("worker.engine_id", side_effect=["new", "changed"]),
            patch("worker.preflight", side_effect=stamp),
            patch("worker.subprocess.run", side_effect=invoke),
            patch("worker.available", return_value={}),
            patch("worker.time.sleep", side_effect=[None, KeyboardInterrupt()]),
            self.assertRaises(KeyboardInterrupt),
        ):
            worker.run()
        self.assertEqual(events, ["probe", "take", "probe", "take"])
        # Evaluate only the arithmetic guard. No shell, file output or process creation.
        block = worker.BOOT[
            worker.BOOT.index("need=sum") : worker.BOOT.index(
                "for k,v in job['files'].items():"
            )
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            exec(
                block,
                dict(
                    job={"files": {"x": "abc"}},
                    fs=Mock(f_frsize=2, f_bavail=1),
                    json=json,
                    sys=__import__("sys"),
                ),
            )
        self.assertEqual(json.loads(out.getvalue())[-1]["missing"], 2)
