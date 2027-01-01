import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import model_lab as lab
import worker


class Meter(unittest.TestCase):
    def test_pair(self):
        import compare_runs

        with (
            patch("worker.preflight", return_value={"python": "3"}),
            patch("bridge.snapshot", return_value={"a.py": "pass"}),
            patch("worker.execute", return_value=("", None, None, 0, {})) as execute,
        ):
            first, second = compare_runs.pair(".", ["test.a", "test.b"], 32, False)[
                "runs"
            ]
            self.assertNotEqual(first["order"], second["order"])
            self.assertEqual(execute.call_count, 2)
            first, second = compare_runs.pair(".", ["test.a"], 32, True)["runs"]
            self.assertNotEqual(first["zone"], second["zone"])
        with self.assertRaises(ValueError):
            compare_runs.plan(["a; b"], 1)

    def test_worker(self):
        compile(worker.BOOT, "sandbox", "exec")
        t = {"series": [[0, 4096, 0], [150, 8192, 62000]], "changed": {"new": "создан"}}
        self.assertEqual(
            worker.parse("shell", json.dumps([0, "ok", "", False, "3.12", t]))[4][
                "telemetry"
            ],
            t,
        )

    def test_memory(self):
        import accelerator

        m = accelerator.measured(dict, os.getpid(), None)
        self.assertGreater(m["peak_rss_kib"], 0)
        self.assertFalse(m["observed"])
        with patch(
            "accelerator.query", side_effect=[[["a", "1024"], ["b", "4096"]], [["a"]]]
        ):
            self.assertEqual(accelerator.available(), {"b": 4096})

    def test_loopback(self):
        self.assertTrue(lab.window([22, 6], 5))
        self.assertFalse(lab.window([22, 6], 15))
        with self.assertRaises(ValueError):
            lab.profile("a", "b")

        class Stub(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models":[]}')

            def do_POST(self):
                assert self.path == "/api/generate"
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert body["stream"] and "apple" in body["prompt"]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b'{"response":"Ma"}\n{"response":"ngo"}\n{"done":true,"prompt_eval_count":8}\n'
                )

        with (
            HTTPServer(("127.0.0.1", 0), Stub) as srv,
            patch.dict(
                os.environ, OLLAMA_URL="http://127.0.0.1:" + str(srv.server_port)
            ),
        ):
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                row = lab.series("test", 3, 512, 0)
                self.assertTrue(row["cold"])
                self.assertGreaterEqual(row["total_ms"], row["first_ms"])
                self.assertEqual(len(row["gaps_ms"]), 1)
                self.assertEqual(row["actual"], 8)
            finally:
                srv.shutdown()
                t.join()

    @patch("time.sleep")
    @patch("model_lab.available_memory", return_value=512)
    def test_pressure(self, *_):
        with patch(
            "model_lab.model_entry",
            side_effect=[{"expires_at": "a"}, {"expires_at": "b"}],
        ):
            self.assertEqual(lab.unload("test", 1024, True, 10), "отменено")
        with (
            patch(
                "model_lab.model_entry",
                side_effect=[{"expires_at": "a"}, {"expires_at": "a"}, None],
            ),
            patch("model_lab.read", return_value={"done": True}),
        ):
            self.assertEqual(lab.unload("test", 1024, True, 10), "выгружена")


class MeasurementTests(unittest.TestCase):
    @unittest.skipUnless(os.path.isdir("/proc/self/task"), "Linux procfs required")
    def test_real_child(self):
        import subprocess
        import sys

        import accelerator

        with subprocess.Popen(
            [sys.executable, "-c", "import time;time.sleep(15)"]
        ) as p:
            try:
                self.assertIn(p.pid, accelerator.children(os.getpid()))
            finally:
                p.terminate()

    def test_chart(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        row = {
            "model": "<test>",
            "words": 4,
            "first_ms": 5,
            "total_ms": 10,
            "peak_rss_kib": 1024,
        }
        data = [dict(row, cold=True), dict(row, cold=False)]
        html = lab.chart(data)
        self.assertEqual(html.count('class="cold"'), 1)
        self.assertIn('class="warm"', html)
        self.assertNotIn("<test>", html)
        self.assertIn("1.0 МиБ", html)
        with TemporaryDirectory() as folder:
            report = Path(folder) / "report.html"
            report.write_text("protected")
            with self.assertRaises(ValueError):
                lab.output(data, report)
            self.assertEqual(report.read_text(), "protected")

    def test_invalid_pid_and_placement(self):
        from unittest.mock import Mock

        import accelerator

        job = Mock(return_value={"vram_bytes": 100 * 1024**2})
        with self.assertRaises(ValueError):
            accelerator.measured(job, -1, None)
        with (
            patch("accelerator.sample", return_value={"rss_kib": 0, "devices": {}}),
            self.assertRaises(ValueError),
        ):
            accelerator.measured(job, 1, None)
        job.assert_not_called()
        for placement, expected in [
            ({"a": 100}, True),
            ({"b": 100}, False),
            ({"a": 0}, False),
            ({"a": 100, "b": 10}, False),
        ]:
            job.reset_mock()

            def sample(pid, gpu, placement=placement):
                return {"rss_kib": 50, "devices": placement if job.called else {}}

            with patch("accelerator.sample", side_effect=sample):
                measured = accelerator.measured(job, 1, "a")
                job.assert_called_once_with()
                self.assertEqual(measured["observed"], expected)
                if "b" in placement:
                    self.assertEqual(measured["placement"], "other_device")
