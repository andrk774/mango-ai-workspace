import unittest

import test_workspace as base
from fastapi.testclient import TestClient


class Room(unittest.TestCase):
    setUp = base.Workspace.setUp

    def call(self, client, action, **kw):
        return client.post(self.u + "/room", json={"action": action, "rev": 2} | kw)

    def member(self, name="boris", role="read", **kw):
        self.a.post(
            self.u + "/members", json=dict(name=name, role=role, **kw)
        ).raise_for_status()

    def test_private_review(self):
        self.a.put(self.u + "/files", json=self.file).raise_for_status()
        self.assertEqual(self.call(self.b, "open").status_code, 404)
        self.member(snapshot=True)
        self.assertEqual(self.call(self.b, "open").status_code, 403)
        self.member()
        base.s.account("zoe", "just-for-tests-123")
        c = TestClient(base.main.app, headers={"X-Mango": "1"})
        c.post(
            "/api/login", json=dict(name="zoe", password="just-for-tests-123")
        ).raise_for_status()
        self.member("zoe")

        def read(user):
            return self.call(user, "open").raise_for_status().json()

        self.assertFalse(read(self.a)["canVote"])
        self.assertEqual(
            self.call(self.a, "progress", verdict="approve").status_code, 403
        )
        self.assertEqual(
            self.call(self.b, "progress", verdict="approve").status_code, 400
        )
        approve = dict(verdict="approve", checked=["note.txt"])
        self.call(self.b, "progress", **approve).raise_for_status()
        self.assertEqual(self.call(self.b, "progress", **approve).status_code, 409)
        self.assertEqual(read(self.a)["approvals"], 1)
        self.call(
            c, "progress", verdict="change", note="Уточнить имя"
        ).raise_for_status()
        self.assertEqual(read(self.a)["agenda"], ["Уточнить имя"])
        self.call(c, "conflict", serial=1, note="Закрытая причина").raise_for_status()
        self.assertNotIn("Закрытая причина", str(read(self.b)))
        self.assertIn("Закрытая причина", str(read(self.a)))
        self.assertEqual(read(self.a)["agenda"], [])
        self.member(role="remove")
        self.assertEqual(read(self.a)["approvals"], 0)
        self.assertEqual(self.call(self.b, "search", note="hello").status_code, 404)

    def test_repeated_changes_across_offsets(self):
        old="long "*40
        self.a.put(self.u+"/files",json=dict(self.file,text="a\n"+old+"\nanchor\n"+old)).raise_for_status()
        self.a.put(self.u+"/files",json=dict(self.file,rev=2,text="new\na\nnext\nanchor\nnext")).raise_for_status()
        data=self.call(self.a,"open",rev=3).raise_for_status().json()
        self.assertFalse(data["limitedSamples"])
        self.assertEqual(len(data["samples"]),1)
        self.assertTrue(data["samples"][0]["shortened"])
        self.assertEqual(data["samples"][0]["count"],2)
        self.assertIn(data["samples"][0]["line"],[3,5])

    def test_show_version(self):
        self.a.put(self.u + "/files", json=self.file).raise_for_status()
        self.member()
        self.assertEqual(self.call(self.b, "present", path="note.txt").status_code, 403)
        self.call(self.a, "present", path="note.txt").raise_for_status()
        self.a.put(
            self.u + "/files", json=dict(rev=2, path="note.txt", text="changed")
        ).raise_for_status()
        result = self.call(self.b, "read").raise_for_status().json()
        self.assertEqual(result["excerpt"][0]["text"], "hello")
        self.assertEqual(
            self.call(self.b, "search", note="hello").json()["matches"][0]["version"], 2
        )
        self.assertEqual(self.call(self.a, "progress").status_code, 409)
        self.member(role="remove")
        self.assertEqual(self.call(self.b, "read").status_code, 404)

    def test_timeline(self):
        self.a.put(self.u + "/files", json=self.file).raise_for_status()
        for rev, text in [(2, "changed"), (3, "changed\nnext")]:
            self.a.put(
                self.u + "/files", json=dict(rev=rev, path="note.txt", text=text)
            ).raise_for_status()
        self.member()
        log = self.call(self.b, "timeline", rev=4).raise_for_status().json()["rows"]
        self.assertEqual(log[0]["folders"], {"В корне": 1})
        data = dict(rev=4, target=3, path="note.txt")
        self.assertEqual(self.call(self.b, "inverse", **data).status_code, 403)
        self.assertEqual(self.call(self.a, "inverse", **data).status_code, 409)
        self.assertEqual(
            self.call(self.a, "changes", **data).json()["changes"][0]["path"],
            "note.txt",
        )
        from review_room import compare_file, reverse_file

        self.assertEqual(reverse_file("a\nb", "a\nc", "z\nc"), "z\nb")
        self.assertEqual(
            reverse_file("A\nB\n", "A\nX\nB\n", "A\nX\nB\nC\n"), "A\nB\nC\n"
        )
        self.assertTrue(compare_file("a\n b", "a\n    b")["indent"])
        self.assertEqual(compare_file("a\nb\nc", "c\na\nb")["moves"], [[1, 2, 2]])

    def test_gap_is_not_a_combined_change(self):
        self.member()
        with base.s.db(True) as c:
            for rev in range(1, 33):
                base.s.save(c, self.id, "anna", rev, {"note.txt": str(rev)}, "edit")
        reply = self.call(self.b, "open", target=4, rev=33).raise_for_status().json()
        self.assertTrue(reply["baseMissing"])
        self.assertTrue(reply["readOnly"])
        self.assertFalse(reply["canVote"])
        self.assertIsNone(reply["base"])
        self.assertEqual(reply["files"], [])
        self.assertEqual(
            self.call(
                self.b, "progress", target=4, rev=33, verdict="approve"
            ).status_code,
            409,
        )
        self.assertEqual(self.call(self.b, "open", target=5, rev=33).json()["base"], 4)

    def test_full_replacement_allows_review(self):
        self.member()
        before = {f"before/{i}.py": "a" for i in range(300)}
        after = {f"after/{i}.py": "b" for i in range(300)}
        with base.s.db(True) as c:
            base.s.save(c, self.id, "anna", 1, before, "initial")
            base.s.save(c, self.id, "anna", 2, after, "restore")
        checked = list(before) + list(after)
        self.assertEqual(
            self.call(
                self.b, "progress", rev=3, verdict="approve", checked=checked[:-1]
            ).status_code,
            400,
        )
        self.assertEqual(
            self.call(self.b, "progress", rev=3, verdict="approve", checked=checked)
            .raise_for_status()
            .json()["approvals"],
            1,
        )

    def test_private_reason_and_archived_project(self):
        self.a.put(self.u + "/files", json=self.file).raise_for_status()
        self.member()
        self.call(self.b, "conflict", note="Закрытая причина").raise_for_status()
        r = self.call(
            self.b, "progress", note="Закрытая причина и новое дополнение", serial=1
        )
        self.assertEqual(r.status_code, 400)
        self.call(
            self.b, "progress", note="Новый текст для группы", serial=1
        ).raise_for_status()
        self.a.post(self.u + "/settings", json={"archived": True}).raise_for_status()
        r = self.call(self.b, "open").raise_for_status().json()
        self.assertTrue(r["readOnly"])
        self.assertFalse(r["canVote"])
        self.assertEqual(self.call(self.a, "present", path="note.txt").status_code, 403)
        self.assertEqual(self.call(self.b, "progress", serial=2).status_code, 403)
