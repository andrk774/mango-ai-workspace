import unittest
from unittest.mock import patch
import os, json
import test_workspace as base
from test_workspace import s, manage, privacy


class Transfer(unittest.TestCase):
    setUp = base.Workspace.setUp

    @patch.dict(os.environ, CLOUD_USERS="anna")
    def test_transfer(self):
        self.a.post(
            self.u + "/members", json=dict(name="boris", role="edit")
        ).raise_for_status()
        self.b.put(
            self.u + "/files",
            json=dict(
                self.file, text="private\n2027-12-02\n2027-12-03\nIvan demo@example.org"
            ),
        ).raise_for_status()
        cfg = privacy.announce({"claude": "model"})
        manage.take(cfg)
        d = dict(
            provider="claude",
            model="model",
            recipient="Anthropic",
            rev=2,
            question="demo",
            paths=["note.txt"],
            path="note.txt",
            omit=[[1, 1, 1]],
            mask=True,
            names=["Ivan"],
            reveal=[[1, 2]],
        )
        self.b.post(self.u + "/handoffs", json=d).raise_for_status()
        self.assertFalse(self.b.get(self.u + "/handoffs").json()["items"])
        self.assertEqual(self.b.post(self.u + "/preview", json=d).status_code, 403)
        self.assertIsNone(manage.take(cfg))
        first = self.a.get(self.u + "/handoffs").json()["items"][0]
        self.b.post(
            self.u + "/handoffs", json=dict(d, question="demo2")
        ).raise_for_status()
        item = self.a.get(self.u + "/handoffs").json()["items"][0]
        task = json.loads(item["task"])
        with patch.dict(os.environ, CLAUDE_CONTEXT_TOKENS="10"):
            self.assertEqual(
                self.a.post(self.u + "/preview", json=task).status_code, 413
            )
        r = self.a.post(self.u + "/preview", json=task).raise_for_status().json()
        self.assertEqual(list(r["stats"][0]["counts"].values()), [1, 0, 1, 1])
        self.assertIn("2027/12/03", r["payload"])
        self.assertNotIn("private", r["payload"])
        self.assertEqual(
            self.a.post(
                self.u + "/ask",
                json=dict(task, confirm=True, omit=[], previewHash=r["hash"]),
            ).status_code,
            409,
        )

        def send(proof):
            return self.a.post(
                self.u + "/ask",
                json=dict(
                    task,
                    confirm=True,
                    previewHash=r["hash"],
                    requestId="handoff_" + proof,
                ),
            )

        self.assertEqual(send(first["proof"]).status_code, 409)
        sent = send(item["proof"]).raise_for_status().json()
        self.assertEqual(send(item["proof"]).json()["id"], sent["id"])
        self.assertFalse(self.a.get(self.u + "/handoffs").json()["items"])
        job = manage.take(cfg)
        privacy.check_dispatch(job)
        self.assertEqual(job["payload"], r["payload"])

    def test_examples_and_queue(self):
        self.a.post(
            self.u + "/members", json=dict(name="boris", role="read")
        ).raise_for_status()
        d = dict(
            paths=["foo/a.py", "foobar/a.py"],
            blocked=["foo"],
            text="@example",
            expected=["@example"],
            rev=1,
        )
        r = self.a.post(self.u + "/filter-sample", json=d).raise_for_status().json()
        self.assertNotEqual(r["previousMissed"], r["missed"])
        self.assertNotEqual(r["paths"][0]["reason"], r["paths"][1]["reason"])
        self.assertFalse(self.a.get(self.u).json()["local_only"])
        self.assertTrue(self.b.get("/api/review-queue").json())
        self.b.post(
            self.u + "/room", json=dict(action="conflict", rev=1, note="private")
        ).raise_for_status()
        s.account("zorro", "just-for-tests-123")
        self.a.post(
            self.u + "/members", json=dict(name="zorro", role="read")
        ).raise_for_status()
        self.a.post(
            self.u + "/assign", json=dict(rev=1, reviewer="boris", replacement="zorro")
        ).raise_for_status()
        self.assertFalse(self.b.get("/api/review-queue").json())
        self.assertEqual(
            self.a.post(self.u + "/room", json=dict(action="open", rev=1)).json()[
                "delegates"
            ][0]["replacement"],
            "zorro",
        )
