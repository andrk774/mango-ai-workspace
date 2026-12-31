import os
import unittest
from unittest.mock import patch
import test_workspace as base
from test_workspace import manage, privacy


class Protection(unittest.TestCase):
    setUp = base.Workspace.setUp

    def test_local_move_is_atomic_and_repeatable(self):
        self.a.put(self.u+"/files", json=dict(self.file,path="local-only/raw.txt")).raise_for_status()
        for rev,src,dst in [(2,"local-only/raw.txt","src/file.txt"),(3,"src/file.txt","moved.txt")]:
            self.a.post(self.u+"/move", json=dict(path=src,dest=dst,rev=rev)).raise_for_status()
            self.assertIn(dst, self.a.get(self.u).json()["local_only"])
            with patch.dict(os.environ, OLLAMA_URL="http://localhost"):
                response = self.a.post(self.u+"/ask-preview",json=dict(
                    provider="ollama",rev=rev+1,path=dst,question="explain"))
                self.assertEqual(response.status_code,403)
        stale=dict(blocked=[],previous_blocked=["src/file.txt"])
        self.assertEqual(self.a.post(self.u+"/policy",json=stale).status_code,409)
        stale["previous_blocked"].append("moved.txt")
        self.a.post(self.u+"/policy",json=stale).raise_for_status()
        self.assertNotIn("moved.txt", self.a.get(self.u).json()["local_only"])

    def test_host_and_server_must_agree(self):
        cfg = {"claude":"model"}
        with patch.dict(os.environ,CLOUD_USERS="anna"):
            def available():
                return self.a.get("/api/me").json()["providers"]
            manage.take(cfg)
            self.assertNotIn("claude",available())
            manage.take(privacy.announce(cfg))
            self.assertIn("claude",available())
            req=dict(rev=1, provider="claude",recipient="Anthropic",model="model",path="main.py",
                     paths=["main.py"],question="test", confirm=True)
            req["previewHash"]=self.a.post(self.u+"/preview",json=req).json()["hash"]
            self.a.post(self.u+"/ask",json=req).raise_for_status()
            with patch.dict(os.environ,WORKSPACE_LOCAL_ONLY_PATHS="extra/path"):
                different=privacy.announce(cfg)
                self.assertNotIn("claude",available())
            self.assertIsNone(manage.take(different))
            self.assertNotIn("claude",available())
