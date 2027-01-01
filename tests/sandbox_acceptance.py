"""Offline integration check on the pinned image. Run directly, never on user data."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_runs
import worker


SPEC = """import time, unittest
from pathlib import Path

class Example(unittest.TestCase):
    def test_first(self):
        print('first', time.strftime('%H',time.localtime(0)))
        self.assertFalse(Path('new').exists())
        Path('new').write_text('created')
        Path('update').write_text('modified')
        Path('remove').unlink()
        until = time.process_time() + 0.65
        while time.process_time() < until:
            pass
    def test_second(self):
        print('second')
"""
NAMES = ["examples.Example.test_first", "examples.Example.test_second"]


def verify(runs):
    initial, shuffled, offset = runs
    for run, expected, hour in (
        (initial, NAMES, "00"),
        (shuffled, list(reversed(NAMES)), "00"),
        (offset, NAMES, "03"),
    ):
        record = run["result"]
        assert run["order"] == expected
        assert not record["exit"] and not record["truncated"], record
        lines = {"test_first": "first " + hour, "test_second": "second"}
        assert record["stdout"].splitlines() == [
            lines[name.split(".")[-1]] for name in expected
        ], record
        data = record["telemetry"]
        assert data["tz"] == run["zone"]
        assert not data["partial"]
        assert data["changed"] == {
            "new": "создан",
            "remove": "удалён",
            "update": "изменён",
        }, data
        samples = data["series"]
        assert len(samples) >= 2
        assert all(0 < row[1] <= 192 * 1024**2 for row in samples)
        assert samples[-1][2] > samples[0][2], samples


def check():
    with TemporaryDirectory() as folder:
        for name, content in {
            "examples.py": SPEC,
            "update": "a",
            "remove": "b",
        }.items():
            Path(folder, name).write_text(content, encoding="utf-8")
        shuffled = compare_runs.pair(folder, NAMES, 42, False)
        zones = compare_runs.pair(folder, NAMES, 42, True)
        for key in ("image", "python", "actual", "requested"):
            assert shuffled["manifest"][key] == zones["manifest"][key]
        manifest = zones["manifest"]
        assert manifest["image"] == worker.PYTHON
        for run in shuffled["runs"] + zones["runs"]:
            assert run["result"]["python"] == manifest["python"]
        verify([*shuffled["runs"], zones["runs"][1]])
        verify([zones["runs"][0], shuffled["runs"][1], zones["runs"][1]])
        print(json.dumps([shuffled, zones], ensure_ascii=False))
    with TemporaryDirectory() as a, TemporaryDirectory() as b:
        source = "import json\nnumbers=json.loads(input())\n"
        Path(a, "main.py").write_text(source + "print(sum(numbers))\n")
        Path(b, "main.py").write_text(source + "print(sum(reversed(numbers)))\n")
        report = compare_runs.bench(a, b, 2, 30, compare_runs.inputs(8, 160), [10, 11])
        assert (
            report["answers_match"] and report["same_resources"] and report["ratio"] > 0
        )
        for i, row in enumerate(report["measurements"]):
            assert row["declared_revision"] == 10 + i
            for sample in row["runs"]:
                assert 0 < sample["prepare_ms"] < sample["startup_and_io_ms"]
                assert sample["program_ms"] > 0
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    check()
