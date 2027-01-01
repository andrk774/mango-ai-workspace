"""Exercise only isolated functions in the fixed runner bootstrap."""
import io
import json
import unittest
import worker


class Streams(unittest.TestCase):
    def read(self, data):
        scope = {}
        text = worker.BOOT
        exec(text[text.index("output ="):text.index("with tempfile.TemporaryFile")], scope)
        scope["collect"](io.BytesIO(data), 0)
        self.scope = scope
        return scope["output"][0]

    def test_two_cuts(self):
        head = "x" * 11999
        tail = "y" * 11999
        for gap in ["А-----с", "😀----😀", "界----字"]:
            self.assertEqual(self.read((head + gap + tail).encode()), (head + tail, True))
        original = head + "Ё" + tail
        self.assertEqual(self.read(original.encode()), (original, False))

    def test_account(self):
        text, clipped = self.read(b"a"*30000)
        stats = self.scope["streams"]
        self.assertEqual(stats[0]["omitted"], 6000)
        self.assertEqual(stats[0]["peak"], 30000)
        self.assertIsNotNone(stats[0]["first_ms"])
        self.scope["collect"](io.BytesIO(b"warning"), 1)
        summary, *_, details = worker.parse_output("shell", json.dumps(
            [0, text, "warning", clipped, "3", {"streams": stats}]))
        self.assertIn("пропущено 6000", details["stdout"])
        self.assertEqual(details["stderr"], "warning")
        self.assertEqual(details["exit"], 0)
        self.assertIn("Код выхода", summary)
        self.read(b"")
        self.assertIsNone(self.scope["streams"][0]["first_ms"])
        self.read(b"\xff\xf0"+"😀".encode())
        self.assertEqual(self.scope["streams"][0]["invalid"], 2)

    def test_progress(self):
        result = worker.parse_output("shell",json.dumps([2, "1\r22\r333\r\n", "Код выхода: 0", False, "3"]))
        self.assertEqual(result[-1]["stdout"], "333\n")
        self.assertEqual(result[-1]["exit"], 2)

    def test_descendant_pipe(self):
        import time
        import os
        # Benign inherited stdout stays open after the original process exits.
        read,write=os.pipe()
        started=time.monotonic()
        with os.fdopen(read,"rb",buffering=0) as pipe:
            with self.assertRaises(TimeoutError):
                worker.pipe_exchange(pipe, lambda: True, .08)
            os.close(write)
        self.assertLess(time.monotonic()-started,1)
