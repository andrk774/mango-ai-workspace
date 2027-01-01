"""No device or model is assumed. Exercise the local NVIDIA probe and its failure paths."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import accelerator
import model_lab

GPU = "GPU-a1111111-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
OTHER = "GPU-b2222222-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


class DeviceSelection(unittest.TestCase):
    def test_driver_problems_are_not_ollama_errors(self):
        for failure in (
            FileNotFoundError(),
            subprocess.TimeoutExpired(["nvidia-smi"], 4),
            subprocess.CalledProcessError(1, ["nvidia-smi"], stderr=b"private"),
        ):
            with (
                self.subTest(failure=failure),
                patch("accelerator.subprocess.run", side_effect=failure),
            ):
                with self.assertRaisesRegex(ValueError, "nvidia-smi") as exc:
                    accelerator.available()
                self.assertNotIn("private", str(exc.exception))
        with (
            patch(
                "accelerator.subprocess.run", return_value=Mock(stdout="bad,row,format")
            ),
            self.assertRaisesRegex(ValueError, "nvidia-smi"),
        ):
            accelerator.available()

    def test_only_free_gpu_can_start(self):
        for device, limit, free in [
            ("", 4096, {}),
            ("GPU-" + "a" * 16, 4096, {}),
            (GPU, 0, {GPU: 8192}),
            (GPU, 4096, {GPU: 4095}),
            (GPU, 4096, {OTHER: 8192}),
        ]:
            with (
                self.subTest(device=device),
                patch("accelerator.available", return_value=free),
                patch("accelerator.subprocess.Popen") as start,
            ):
                with (
                    self.assertRaises(ValueError),
                    accelerator.dedicated(device, limit),
                ):
                    self.fail("Must reject invalid, missing or busy device")
                start.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux NVIDIA diagnostic")
    def test_slot_is_exclusive_and_released_on_failure(self):
        with accelerator.slot(GPU):
            with self.assertRaises(ValueError), accelerator.slot(GPU):
                self.fail("Duplicate reservation")
            with accelerator.slot(OTHER):
                pass
        with accelerator.slot(GPU):
            pass

    def test_driver_query_only_counts_ollama_tree(self):
        with (
            patch("accelerator.children", return_value={os.getpid()}),
            patch(
                "accelerator.query",
                return_value=[[GPU, str(os.getpid()), "77"], [OTHER, "9999999", "33"]],
            ),
        ):
            measurement = accelerator.sample(os.getpid(), GPU)
        self.assertEqual(measurement["devices"], {GPU: 77})

    def test_defer_before_device_or_model_access(self):
        with (
            patch("model_lab.window", return_value=False),
            patch("accelerator.dedicated") as start,
            patch("model_lab.api") as api,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            model_lab.main(["--gpu", GPU, "--hours", "23", "5"])
            self.assertEqual(json.loads(out.getvalue())["state"], "deferred")
            start.assert_not_called()
            api.assert_not_called()

    def test_empty_gpu_does_not_call_default_ollama(self):
        with patch("model_lab.api") as api:
            with self.assertRaises(SystemExit):
                model_lab.main(["--gpu", ""])
            api.assert_not_called()


class ProbeEvidence(unittest.TestCase):
    def test_placement_requires_matching_fresh_device_and_model(self):
        good = {GPU: 30}
        for first, last, loaded, accepted in (
            ({}, good, 48, True),
            (good, {}, 48, False),
            (good, good, 0, False),
            (good, good, None, False),
            (good, good, True, False),
            (good, {OTHER: 48}, 48, False),
        ):
            with (
                self.subTest(first=first, last=last, loaded=loaded),
                patch(
                    "accelerator.sample",
                    side_effect=[{"rss_kib": 1, "devices": x} for x in (first, last)],
                ),
            ):
                m = accelerator.measured(
                    lambda loaded=loaded: {"vram_bytes": loaded}, 1, GPU
                )
                self.assertIs(m["observed"], accepted)

    def test_other_device_detected_before_generation(self):
        for devices in ({OTHER: 48}, {GPU: 30, OTHER: 48}):
            with self.subTest(devices=devices), patch(
                "accelerator.sample", return_value={"rss_kib": 1, "devices": devices}
            ):
                job = Mock(return_value={"vram_bytes": 48})
                with self.assertRaisesRegex(ValueError, "другой GPU"):
                    accelerator.measured(job, 1, GPU)
                job.assert_not_called()

    def test_sampling_error_cannot_look_like_a_pass(self):
        good = {"rss_kib": 2, "devices": {GPU: 28}}
        import threading

        sampled = threading.Event()

        def fail_in_thread(*args):
            if threading.current_thread() is not threading.main_thread():
                sampled.set()
                raise ValueError("nvidia-smi unavailable")
            return good

        def request():
            self.assertTrue(sampled.wait(2))
            return {"vram_bytes": 28}

        with patch("accelerator.sample", side_effect=fail_in_thread):
            m = accelerator.measured(request, 1, GPU)
        self.assertFalse(m["observed"])
        self.assertEqual(m["placement"], "incomplete")

    def test_failed_placement_saves_diagnostic_and_exits_nonzero(self):
        @contextlib.contextmanager
        def dedicated(*args):
            yield 100

        result = {
            "model": "test",
            "requested": GPU,
            "words": 4,
            "cold": True,
            "first_ms": 1,
            "total_ms": 2,
            "observed": False,
            "placement": "unconfirmed",
        }
        with (
            tempfile.TemporaryDirectory() as d,
            patch("accelerator.dedicated", dedicated),
            patch("model_lab.model_entry", return_value={"name": "test"}),
            patch("accelerator.measured", return_value=result) as measured,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            report = Path(d) / "gpu.html"
            with self.assertRaises(SystemExit) as exc:
                model_lab.main(
                    ["--gpu", GPU, "--words", "4", "16", "--html", str(report)]
                )
            self.assertNotEqual(exc.exception.code, 0)
            self.assertEqual(measured.call_count, 1)
            self.assertFalse(json.loads(out.getvalue())[0]["observed"])
            page = report.read_text()
            self.assertNotIn(GPU, page)
            self.assertIn("не подтверждено", page)

    def test_driver_fields_and_foreign_jobs_fail_closed(self):
        good = {"rss_kib": 2, "devices": {GPU: 28}}
        with patch("accelerator.sample", return_value=good):
            self.assertFalse(accelerator.measured(dict, 1, GPU)["observed"])
        for flag in ("shared", "incomplete"):
            with patch("accelerator.sample", side_effect=[good, {**good, flag: True}]):
                row = accelerator.measured(lambda: {"vram_bytes": 20}, 1, GPU)
            self.assertFalse(row["observed"])
            self.assertEqual(row["placement"], flag)
        job = Mock()
        with (
            patch("accelerator.sample", return_value={**good, "shared": True}),
            self.assertRaises(ValueError),
        ):
            accelerator.measured(job, 1, GPU)
        job.assert_not_called()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux CLI")
class SimulatedGPUCommand(unittest.TestCase):
    """Real subprocess, procfs and HTTP, simulated driver and text generation."""

    def test_dedicated_server_and_cpu_fallback(self):
        # Expose the simulated commands only to a child process, never to the host.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def script(name, code):
                p = root / name
                p.write_text(f"#!{sys.executable}\n" + code)
                p.chmod(0o700)

            script(
                "nvidia-smi",
                """
import os, sys
from pathlib import Path
gpu = os.environ['TEST_DEVICE']
if sys.argv[1] == '--query-gpu=uuid,memory.free':
    print(gpu, 8192, sep=',')
elif sys.argv[1] == '--query-compute-apps=gpu_uuid,pid,used_memory':
    if Path('loaded').exists():
        print(gpu, Path('server').read_text(), 44, sep=',')
elif sys.argv[1] != '--query-compute-apps=gpu_uuid':
    sys.exit(1)
""",
            )
            script(
                "ollama",
                """
import json, os, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
assert sys.argv[1:] == ['serve']
assert os.environ['CUDA_VISIBLE_DEVICES'] == os.environ['TEST_DEVICE']
assert os.environ['OLLAMA_NO_CLOUD'] == '1'
host, port = os.environ['OLLAMA_HOST'].split(':')
assert host == '127.0.0.1'
Path('server').write_text(str(os.getpid()))
class Handler(BaseHTTPRequestHandler):
    def reply(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode() + b'\\n')
    def do_GET(self):
        assert self.path in ('/api/tags','/api/ps')
        loaded = self.path == '/api/tags' or Path('loaded').exists()
        self.reply(dict(models=[dict(name='test', size_vram=int(os.environ['VRAM']))] if loaded else []))
    def do_POST(self):
        assert self.path == '/api/generate'
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert data['model'] == 'test' and 'apple' in data['prompt']
        Path('loaded').touch()
        self.reply(dict(response='Mango', done=True))
HTTPServer((host, int(port)), Handler).serve_forever()
""",
            )
            cli = Path(model_lab.__file__).resolve()
            for vram, code in ((44 * 1024**2, 0), (0, 1)):
                (root / "loaded").unlink(missing_ok=True)
                env = {
                    "PATH": folder + os.pathsep + os.defpath,
                    "HOME": folder,
                    "TEST_DEVICE": GPU,
                    "VRAM": str(vram),
                    "OLLAMA_URL": "http://127.0.0.1:1",
                    "OLLAMA_MODEL": "test",
                }
                p = subprocess.run(
                    [sys.executable, str(cli), "--gpu", GPU, "--words", "4", "16"],
                    cwd=root,
                    env=env,
                    text=True,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(p.returncode, code, p.stderr)
                rows = json.loads(p.stdout)
                self.assertEqual(len(rows), 2 if vram else 1)
                self.assertEqual(rows[0]["peak_vram_mib"], {GPU: 44})
                self.assertIs(rows[0]["observed"], bool(vram))
                self.assertEqual(
                    rows[0]["placement"], "confirmed" if vram else "model_unconfirmed"
                )
                self.assertFalse(
                    (Path("/proc") / (root / "server").read_text()).exists()
                )
