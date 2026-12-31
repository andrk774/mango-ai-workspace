import unittest
from unittest.mock import patch
import test_workspace as base
import operations
import manage


class Operator(unittest.TestCase):
    setUp = base.Workspace.setUp

    def test_lease(self):
        with operations.lease():
            with self.assertRaises(RuntimeError):
                with operations.lease():
                    self.fail("double lease")
        with operations.lease():
            self.assertTrue(operations.report()["projects"][0]["versions_bytes"])

    def test_pause(self):
        manage.take({})
        request = dict(
            rev=1, provider="shell", path="main.py", confirm=True, question="synthetic"
        )
        self.a.post(self.u + "/ask", json=request).raise_for_status()
        job = manage.take({})
        self.assertIsNotNone(job)
        operations.pause(True)
        self.assertEqual(operations.report()["running"], 1)
        self.assertFalse(operations.report()["queue_idle"])
        self.assertIsNone(manage.take({}))
        self.assertTrue(manage.finish(dict(job, result=["result",0,0,0])))
        self.assertTrue(operations.report()["queue_idle"])
        self.assertGreaterEqual(
            self.a.post(self.u + "/ask", json=request).status_code, 400
        )
        operations.pause(False)
        self.assertFalse(operations.report()["draining"])
        manage.take({})
        self.a.post(self.u + "/ask", json=request).raise_for_status()

    def test_warning(self):
        from pathlib import Path

        saved = Path.stat

        def stat(path, *a, **kw):
            if path.name == "workspace.db-wal":
                from types import SimpleNamespace

                return SimpleNamespace(st_size=128 * 1024**2)
            return saved(path, *a, **kw)

        with patch.object(Path, "stat", stat):
            self.assertTrue(operations.report()["wal_warning"])
