import unittest
from unittest.mock import patch
import json
import test_workspace as base
import manage
import store as s
import retention


class Lifecycle(unittest.TestCase):
    setUp = base.Workspace.setUp

    def test_gap(self):
        snapshot = manage.backup()
        ledger = s.HOME / "ledger"
        rows = [[n, f"{n:024x}", 100] for n in range(1, 44)]
        rows.pop(41)
        ledger.write_text(json.dumps(dict(last=43, entries=rows)))
        with patch.object(s, "HOME", s.HOME / "restore"):
            with self.assertRaisesRegex(ValueError, "42"):
                manage.restore(snapshot, ledger)
            self.assertFalse((s.HOME / "workspace.db").exists())
            rows.insert(41, [42, self.id, 200])
            ledger.write_text(json.dumps(dict(last=43, entries=rows)))
            self.assertEqual(manage.restore(snapshot, ledger)["removed"], 1)
            with s.db(True) as c:
                self.assertEqual(retention.apply(c, retention.read(ledger)), 0)
                self.assertEqual(c.execute("SELECT count(*) FROM deletions").fetchone()[0],43)

    def test_automatic(self):
        snapshot = manage.backup()
        with s.db(True) as c:
            c.execute("DELETE FROM projects WHERE id=?", (self.id,))
            new = s.create(c,"anna","Остров",base.files.SAMPLE,"test")["id"]
        with self.assertRaisesRegex(ValueError, "удал"):
            manage.recover_project(snapshot, self.id, "boris")
        with patch.object(s, "HOME", s.HOME / "restore"):
            self.assertEqual(manage.restore(snapshot)["removed"], 1)
        with s.db(True) as c:
            self.assertEqual(retention.apply(c, retention.ledger(c)),0)
            self.assertEqual(c.execute("SELECT id FROM projects").fetchone()[0], new)
        receipt = retention.coverage(3, 2)
        self.assertEqual(receipt["pending_snapshots"], 1)
        self.assertEqual(receipt["manual"], 2)
        self.assertNotIn("Остров", json.dumps(receipt,ensure_ascii=False))

    def test_policy(self):
        with s.db(True) as c:
            c.execute("UPDATE events SET ts=1")
            c.execute("INSERT INTO expiry VALUES(?,?)",(self.id,s.now()))
            self.assertEqual(retention.policy(c, 1, 2, False)["materials"],1)
            self.assertEqual(c.execute("SELECT count(*) FROM projects").fetchone()[0],1)
        backup = manage.backup()
        self.assertEqual(manage.verify(backup)["expired"],1)
        with patch.object(s, "HOME", s.HOME / "new"):
            self.assertEqual(manage.restore(backup)["removed"],1)

    def test_issued_copy(self):
        result=self.a.get(self.u+"/export")
        result.raise_for_status()
        token=result.headers["X-Mango-Export"]
        with s.db(True) as db:
            db.execute("DELETE FROM projects WHERE id=?",(self.id,))
        receipt=retention.coverage(24,0)
        self.assertEqual(receipt["manual"],1)
        self.assertEqual(receipt["issued"][0]["ref"],token)

    def test_expiry_during_backup(self):
        before=s.now()
        with s.db(True) as db:
            db.execute("INSERT INTO expiry VALUES(?,?)",(self.id,before+1))
        actual=manage.write_backup
        def advance(path):
            actual(path)
            now.return_value=before+2
        with patch.object(s,"now",return_value=before) as now,patch.object(manage,"write_backup",advance):
            saved=manage.backup()
            self.assertEqual(json.loads(saved.with_suffix(".json").read_text())["expired"],1)
            with patch.object(s,"HOME",s.HOME/"restored"):
                self.assertEqual(manage.restore(saved)["removed"],1)
