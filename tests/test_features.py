"""Synthetic-only tests, with no provider, Docker daemon or project command."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_workspace as base
import assist
import worker


class Isolation(unittest.TestCase):
    def test_shell_cgroup_guards(self):
        # The very same check runs before the container reads its input.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cpu.max").write_text("50000 100000")
            for memory, procs, ok in [
                ("max", "12", False), ("201326592", "max", False),
                ("201326592", "13", False), ("201326593", "12", False),
                ("201326592", "12", True),
            ]:
                (root / "memory.max").write_text(memory)
                (root / "pids.max").write_text(procs)
                self.assertEqual(worker.limits(root), ok)
        self.assertFalse(worker.limits(root))
        self.assertLess(worker.BOOT.index("if not limits("), worker.BOOT.index("json.load"))
        with patch.object(worker.subprocess, "run", return_value=type("R", (), {"returncode": 78})()):
            with self.assertRaisesRegex(RuntimeError, "cgroup"):
                worker.preflight()

    def test_only_dedicated_gateway(self):
        import gateway
        for profile, host in gateway.HOSTS.items():
            args = worker.build("test", profile, {profile: "model"})
            self.assertIn("--network=maw-" + profile, args)
            self.assertNotIn("--network=bridge", args)
            self.assertIn("HTTPS_PROXY=http://maw-egress-" + profile + ":8080", args)
            self.assertTrue(gateway.allowed(profile, "CONNECT " + host + ":443 HTTP/1.1"))
            for bad in ("unlisted.invalid", host + ".bad", "127.0.0.1", host + "@example.com"):
                self.assertFalse(gateway.allowed(profile, "CONNECT " + bad + ":443 HTTP/1.1"))
            net = dict(Internal=True, Driver="bridge", Options={"com.docker.network.bridge.gateway_mode_ipv4":"isolated"}, Containers={"1": {"Name": "maw-egress-" + profile}})
            self.assertTrue(worker.isolated(profile, net))
            self.assertFalse(worker.isolated(profile, dict(net, Internal=False)))
            self.assertFalse(worker.isolated(profile, dict(net, Containers={})))

    def test_stop_signals(self):
        for profile, data in (
            ("claude", {"result": "partial", "stop_reason": "max_tokens"}),
            ("gemini", {"response": "partial", "finishReason": "MAX_TOKENS"}),
            ("codex", {"type": "turn.completed", "finish_reason": "length"}),
        ):
            self.assertEqual(worker.parse(profile, json.dumps(data))[4]["truncated"], True)


class Features(unittest.TestCase):
    setUp = base.Workspace.setUp
    ask = base.Workspace.ask

    def test_truncated_history(self):
        with patch.dict(os.environ, OLLAMA_URL="http://localhost"), patch.object(
            assist, "ollama", return_value=("partial", 2, 3, None, dict(truncated=True))
        ):
            self.ask("ollama").raise_for_status()
        entry = self.a.get(self.u + "/jobs").json()[0]
        self.assertTrue(entry["details"]["truncated"])
        self.assertEqual(entry["answer"], "partial")

    def test_json_integrity(self):
        body = '{"x":1,\n "\\u0078":2}'
        with self.assertRaisesRegex(ValueError, "1:2.*2:2"):
            assist.tool("json", "a.json", body)
        self.assertIn("2:2", assist.review("a.json", body))
        body = '{"a":1.2300000000000000010,"b":[-0,2E+03,{"a":2}]}'
        pretty = assist.tool("json", "a.json", body)[1]
        for lexeme in ("1.2300000000000000010", "-0", "2E+03"):
            self.assertIn(lexeme, pretty)
        for invalid in ("NaN", "Infinity", "[1,]"):
            with self.assertRaises(ValueError):
                assist.tool("json", "a.json", invalid)

    def test_isolated_checks(self):
        fixtures = {
            "a.py": "import b\ndef f(n: int):\n    return n\nf('x')\n",
            "b.py": "import c\n", "c.py": "import a\n",
            "x.py": "if True:\n \tx=1\n", "p.toml": "x=\n",
            "r.md": "# Test\n[X](#wrong) [ok](#test)\n[bad](missing.txt)\n",
        }
        import analysis
        issues = analysis.analyze("check", fixtures)
        self.assertTrue(any(x["line"] == 4 and "int" in x["message"] for x in issues))
        self.assertTrue(any("a.py → b.py → c.py → a.py" in x["message"] for x in issues))
        self.assertTrue(any(x["line"] == 2 and x["path"] == "x.py" for x in issues))
        self.assertTrue(any(x["line"] == 1 and x["path"] == "p.toml" for x in issues))
        self.assertEqual([x["line"] for x in issues if x["path"] == "r.md"], [2, 3])
        self.a.put(self.u + "/files", json=dict(rev=1, path="p.toml", text="a=")).raise_for_status()
        self.a.put(self.u + "/files", json=dict(rev=2, path="b.py", text="x=(")).raise_for_status()
        req = self.u + "/checks"
        self.assertEqual(len(self.a.post(req, json={"rev":3}).json()["issues"]), 2)
        self.assertEqual(self.a.post(req, json={"rev":3,"target":2}).json()["issues"][0]["path"], "b.py")
        with patch.object(analysis.subprocess, "run", side_effect=analysis.subprocess.TimeoutExpired("analyzer", 3)):
            self.assertEqual(self.a.post(req, json={"rev":3}).status_code, 400)
        self.assertEqual(self.a.get(self.u).status_code, 200)

    def test_terminal_input_subset_and_output(self):
        import manage
        manage.take({})
        req = dict(rev=1, provider="shell", path="main.py", confirm=True, question="synthetic",
                   paths=["main.py", "settings.json"], stdin="one\ntwo\n")
        self.a.post(self.u + "/ask", json=req).raise_for_status()
        job = manage.take({})
        self.assertEqual(set(job["payload"]["files"]), {"main.py","settings.json"})
        self.assertEqual(job["payload"]["stdin"], "one\ntwo\n")
        result = worker.parse("shell", json.dumps([1,"stdout","stderr",True,"3.12.0"]))
        self.assertTrue(manage.finish(dict(job, result=result)))
        details = self.a.get(self.u + "/jobs").json()[0]["details"]
        self.assertEqual(details["stdout"], "stdout")
        self.assertEqual(details["stderr"], "stderr")
        self.assertEqual(details["image"], worker.PYTHON)
        self.assertEqual(details["python"],"3.12.0")
        self.assertIn("сокращ", result[0])

    def test_context_preview_dispatch(self):
        import manage
        cfg={"claude": "model"}
        manage.take(worker.privacy.announce(cfg))
        task=dict(rev=1, provider="claude", recipient="Anthropic", model="model", path="main.py", question="Mango email@sample.com",
                  confirm=True, paths=["main.py", "settings.json"], start=1, end=2, alias=True, mask=True,
                  names=["Mango"], language="en", hints=True)
        with patch.dict(os.environ, CLOUD_USERS="anna"):
            for paths in (task["paths"], []):
                req = dict(task, paths=paths)
                preview=self.a.post(self.u + "/preview", json=req).json()
                self.assertEqual(self.a.get(self.u).json()["today"],int(not paths))
                self.assertEqual(self.a.post(self.u + "/ask", json=req).status_code, 409)
                req["previewHash"]=preview["hash"]
                self.a.post(self.u + "/ask", json=req).raise_for_status()
                job=manage.take(worker.privacy.announce(cfg))
                import privacy
                privacy.check_dispatch(job)
                self.assertEqual(preview["payload"],job["payload"])
                self.assertNotIn("Mango",job["payload"])
                self.assertNotIn("main.py",job["payload"])
                self.assertNotIn("README.md",job["payload"])
                self.assertNotIn("return",job["payload"])
                self.assertNotIn("email@",job["payload"])
                self.assertIn("English",job["payload"])
                if paths:
                    self.assertIn("sample.py",job["payload"])
                    self.assertIn("1: def greet",job["payload"])
                    self.assertIn("sample2.json",job["payload"])
                else:
                    self.assertNotIn("greet",job["payload"])
                manage.finish(dict(job,result=["answer",2,2,0]))

    def test_advanced_consent_is_bound_to_sources_and_recipient(self):
        import manage
        import privacy
        cfg = {"claude": "demo"}
        manage.take(worker.privacy.announce(cfg))
        task = dict(rev=1, provider="claude", model="demo", recipient="Anthropic",
                    path="main.py", question="Проверить @example", confirm=True,
                    paths=["main.py", "settings.json"], alias=True, mask=True)
        with patch.dict(os.environ, CLOUD_USERS="anna"):
            preview = self.a.post(self.u + "/preview", json=task).json()
            self.assertNotIn("@example", preview["payload"])
            task["previewHash"] = preview["hash"]
            for change in (dict(recipient="other"), dict(mask=False), dict(paths=["main.py"]),
                           dict(question="Проверить @another"), dict(output=42)):
                self.assertEqual(self.a.post(self.u + "/ask", json=task | change).status_code, 409)
            self.assertEqual(self.a.get(self.u).json()["today"], 0)
            self.a.post(self.u + "/ask", json=task).raise_for_status()
            with patch.dict(os.environ, WORKSPACE_LOCAL_ONLY_PATHS="settings.json"):
                self.assertIsNone(manage.take(worker.privacy.announce(cfg)))
                self.assertEqual(self.a.post(self.u + "/preview", json=task).status_code, 403)
            manage.take(worker.privacy.announce(cfg))
            self.a.post(self.u + "/ask", json=task).raise_for_status()
            job = manage.take(worker.privacy.announce(cfg))
            privacy.check_dispatch(job)
            self.assertNotIn("settings.json", job["payload"])
            with patch.dict(os.environ, WORKSPACE_LOCAL_ONLY_PATHS="settings.json"):
                with self.assertRaises(ValueError):
                    privacy.check_dispatch(job)
            with self.assertRaises(ValueError):
                privacy.check_dispatch(dict(job, source_paths=["main.py", "unrelated.txt"]))

    def test_signatures_diff(self):
        self.a.put(self.u + "/files",json=dict(rev=1,path="main.py",text="class T:\n    def run(self, x: int) -> str:\n        return 'secret'\n")).raise_for_status()
        self.a.put(self.u + "/files",json=dict(rev=2,path="main.py",text="class T:\n    def run(self, x: int) -> str:\n        return 'other'\n")).raise_for_status()
        task=dict(rev=3,provider="ollama", recipient="http://localhost", model="small",path="main.py",question="test")
        with patch.dict(os.environ, OLLAMA_URL="http://localhost",OLLAMA_MODEL="small"):
            sig=self.a.post(self.u+"/preview",json=dict(task, signatures=True)).json()["payload"]
            self.assertIn("x: int",sig)
            self.assertIn("class T",sig)
            self.assertNotIn("other",sig)
            delta=self.a.post(self.u+"/preview",json=dict(task, base=2, context=0)).json()["payload"]
            self.assertIn("other",delta)
            self.assertIn("secret",delta)
            self.assertNotIn("class T",delta)

    def test_privacy_erase_and_expire(self):
        import store
        self.a.post(self.u + "/members",json=dict(name="boris",role="edit")).raise_for_status()
        task=dict(rev=1,provider="local",path="main.py",question="private text")
        key=self.a.post(self.u+"/ask",json=dict(task, visibility="private")).json()["id"]
        self.assertNotIn("private text",self.b.get(self.u+"/jobs").text)
        self.assertEqual(self.b.get(self.u+"/ai-activity").json(), [])
        self.assertEqual(self.b.get(self.u).json()["usage"][0]["requests"],1)
        self.assertEqual(self.b.post(self.u+"/jobs/"+key+"/erase").status_code,403)
        self.a.post(self.u+"/jobs/"+key+"/erase").raise_for_status()
        self.assertNotIn("private text",self.a.get(self.u+"/jobs").text)
        self.a.post(self.u+"/policy",json=dict(days=1)).raise_for_status()
        self.a.post(self.u+"/ask",json=task).raise_for_status()
        with patch.object(store, "now",return_value=store.now()+86405),store.db(True) as c:
            assist.expire(c)
            self.assertFalse(c.execute("SELECT 1 FROM jobs WHERE prompt<>'' OR answer<>''").fetchone())
            self.assertEqual(c.execute("SELECT count(*) FROM usage").fetchone()[0],2)

    def test_ephemeral_ollama(self):
        import store
        task=dict(rev=1, provider="ollama",recipient="http://localhost",model="small", confirm=True,path="main.py", question="unique-question",
                  visibility="once", output=120)
        with patch.dict(os.environ, OLLAMA_URL="http://localhost", OLLAMA_MODEL="small"),patch.object(
            assist,"ollama",return_value=("unique-answer",1,2,None)
        ) as called:
            result=self.a.post(self.u+"/ask",json=task)
            self.assertEqual(result.json()["answer"],"unique-answer")
            self.assertIn(120, called.call_args.args)
            with store.db() as c:
                self.assertEqual(tuple(c.execute("SELECT prompt,answer FROM jobs").fetchone()),("",""))
                self.assertEqual(c.execute("SELECT output FROM usage").fetchone()[0],2)

    def test_permissions(self):
        import manage
        manage.take(worker.privacy.announce({"claude":"small"}))
        self.a.post(self.u+"/members",json=dict(name="boris",role="edit",shell=False,ollama=False,
             folder="docs",archive=False,tools=True,future=True)).raise_for_status()
        self.assertEqual(self.ask("shell",self.b).status_code,403)
        with patch.dict(os.environ, OLLAMA_URL="http://localhost"):
            self.assertEqual(self.ask("ollama",self.b).status_code,403)
        self.ask("local",self.b).raise_for_status()
        self.assertEqual(self.b.get(self.u+"/export").status_code,403)
        self.b.post(self.u+"/plugins",json={"key":"stats","enabled":True}).raise_for_status()
        self.assertEqual(self.b.post(self.u+"/members",json=dict(name="boris",role="edit")).status_code,403)
        self.assertEqual(self.b.put(self.u+"/files",json=self.file).status_code,403)
        self.b.put(self.u+"/files",json=dict(self.file,path="docs/note.md")).raise_for_status()
        self.a.post(self.u+"/policy",json=dict(blocked=["docs"],cloud=False)).raise_for_status()
        with patch.dict(os.environ,CLOUD_USERS="anna",OLLAMA_URL="http://localhost"):
            for provider in ("claude","ollama"):
                task=dict(rev=2,path="docs/note.md",provider=provider,model=self.a.get("/api/me").json()["providers"][provider],question="q",confirm=True)
                self.assertEqual(self.a.post(self.u+"/ask",json=task).status_code,403)
        self.assertEqual(self.a.get(self.u).json()["today"],1)
        self.b.post(self.u+"/leave").raise_for_status()
        self.assertEqual(self.b.get(self.u).status_code,404)

    def test_snapshot_and_future(self):
        self.ask("local",question="hidden").raise_for_status()
        self.a.post(self.u+"/members",json=dict(name="boris",role="read",snapshot=True)).raise_for_status()
        self.assertIn("main.py",self.b.get(self.u).json()["files"])
        for suffix in ("/jobs","/versions/1","/export?rev=1"):
            self.assertEqual(self.b.get(self.u+suffix).status_code,403)
        self.a.post(self.u+"/members",json=dict(name="boris",role="read",future=True)).raise_for_status()
        self.ask("local",question="shown").raise_for_status()
        self.assertNotIn("hidden",self.b.get(self.u+"/jobs").text)
        self.assertIn("shown",self.b.get(self.u+"/jobs").text)

    def test_idempotent_queue_and_cancel(self):
        import manage
        manage.take({})
        task=dict(rev=1,path="main.py",provider="shell",confirm=True,question="test",requestId="0"*32)
        a,b=[self.a.post(self.u+"/ask",json=task).json() for _ in range(2)]
        self.assertEqual(a["id"],b["id"])
        self.assertEqual(self.a.get(self.u).json()["today"],1)
        self.a.put(self.u+"/files",json=self.file).raise_for_status()
        self.assertIn("2",self.a.get(self.u+"/jobs").json()[0]["answer"])

    def test_settings_fork_and_favorites(self):
        self.a.post(self.u+"/members",json=dict(name="boris",role="edit")).raise_for_status()
        self.a.post(self.u+"/personal",json=dict(note="secret note",pin=True)).raise_for_status()
        self.a.post(self.u+"/settings",json=dict(title="Renamed",start="README.md")).raise_for_status()
        p=self.b.get(self.u).json()
        self.assertEqual(p["title"],"Renamed")
        self.assertEqual(p["policy"]["start"],"README.md")
        self.assertNotIn("secret note",str(p))
        self.assertTrue(self.a.get("/api/me").json()["projects"][0]["pin"])
        self.assertFalse(self.b.get("/api/me").json()["projects"][0]["pin"])
        self.a.put(self.u+"/files",json=self.file).raise_for_status()
        fork=self.a.post(self.u+"/fork",json=dict(target=1,title="Fork")).json()["id"]
        data=self.a.get("/api/projects/"+fork).json()
        self.assertEqual(data["members"],[])
        self.assertNotIn("note.txt",data["files"])
        self.assertEqual(self.b.get("/api/projects/"+fork).status_code,404)
        self.a.post(self.u+"/settings",json=dict(archived=True)).raise_for_status()
        self.assertEqual(self.b.put(self.u+"/files",json=dict(self.file,rev=2,text="new")).status_code,403)
        self.assertEqual(self.a.post(self.u+"/ask",json=dict(rev=2,path="main.py",question="test")).status_code,403)
        self.a.post(self.u+"/settings",json=dict(archived=False)).raise_for_status()
        self.b.put(self.u+"/files",json=dict(self.file,rev=2,text="new")).raise_for_status()

    def test_version_operations(self):
        import files
        self.a.put(self.u+"/files",json=dict(self.file,note="Why")).raise_for_status()
        self.a.post(self.u+"/mark",json=dict(target=2,label="Release")).raise_for_status()
        move=dict(rev=2,path="note.txt",dest="main.py")
        self.assertEqual(self.a.post(self.u+"/move",json=move).status_code,409)
        self.a.post(self.u+"/move",json=dict(move,dest="docs/a.md")).raise_for_status()
        self.assertEqual(self.a.get(self.u).json()["files"]["docs/a.md"],"hello")
        old=self.a.get(self.u+"/export?rev=2")
        self.assertEqual(old.content,files.pack(dict(files.SAMPLE,**{"note.txt":"hello"})))
        self.assertEqual(files.unpack(self.a.get(self.u+"/export?rev=2&paths=note.txt").content),{"note.txt":"hello"})
        delta=self.a.post(self.u+"/compare",json=dict(rev=3,base=1,target=2)).json()["diff"]
        self.assertIn("note.txt",delta)
        self.assertNotIn("docs/",delta)
        self.a.post(self.u+"/restore",json=dict(rev=3,target=2,path="note.txt")).raise_for_status()
        self.assertIn("docs/a.md",self.a.get(self.u).json()["files"])
        self.assertIn("note.txt",self.a.get(self.u).json()["files"])
        self.assertIn("Why",str(self.a.get(self.u).json()["versions"]))
        self.assertEqual(self.a.get(self.u+"/history?path=note.txt").json()["revs"],[4,3,2])
        for rev in range(4,40):
            self.a.put(self.u+"/files",json=dict(rev=rev,path="a",text=str(rev))).raise_for_status()
        self.assertIn("Release",str(self.a.get(self.u).json()["versions"]))
        self.assertEqual(self.a.get(self.u+"/versions/2").status_code,200)
        self.assertEqual(self.a.get(self.u+"/versions/3").status_code,404)

    def test_consistent_archive_and_import(self):
        import files
        from io import BytesIO
        from zipfile import ZipFile
        one=files.pack({"b":"world","a":"hello"})
        self.assertEqual(one,files.pack({"a":"hello","b":"world"}))
        with ZipFile(BytesIO(one)) as archive:
            self.assertEqual(archive.infolist()[0].date_time[0],1980)
        with patch.object(files.urllib.request,"build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=files.pack({"repo/main.py":"ok"})
            for branch in ("feature/docs","a"*40):
                self.assertEqual(files.github("org/repo",branch),{"main.py":"ok"})
                address=opener.return_value.open.call_args.args[0]
                self.assertTrue(address.endswith(("/zip/refs/heads/feature/docs","/zip/"+"a"*40)))
            for bad in ("a//b","a/../b","a/?test","a/%2E","/a","a/"):
                with self.assertRaises(ValueError):
                    files.github("org/repo",bad)

    def test_multi_file_atomicity(self):
        changed={"a":"1","b":"2"}
        for code, edits in [(400,dict(changed,**{".env":"bad"})),(200,changed)]:
            r=self.a.post(self.u+"/batch",json=dict(rev=1,edits=edits))
            self.assertEqual(r.status_code,code,r.text)
        data=self.a.get(self.u).json()
        self.assertEqual(data["rev"],2)
        self.assertEqual(data["files"]["a"],"1")
        self.assertEqual(data["files"]["b"],"2")
        r=self.a.post(self.u+"/batch",json=dict(rev=2,edits={"a":"new"},createOnly=True))
        self.assertEqual(r.status_code,409)

    def test_syntax_and_proposal(self):
        import manage
        manage.take(worker.privacy.announce({"claude":"test"}))
        with patch.dict(os.environ,CLOUD_USERS="anna"):
            self.ask("claude").raise_for_status()
            job=manage.take(worker.privacy.announce({"claude":"test"}))
            manage.finish(dict(job,result=["answer",1,1,0,{"truncated":True}]))
        req=dict(rev=1,path="main.py",text="x=0",job=job["id"])
        self.assertEqual(self.a.put(self.u+"/files",json=req).status_code,409)
        req.pop("job")
        result=self.a.post(self.u+"/inspect",json=req).json()
        self.assertIn("greet",result["removed"])
        self.assertIn("1",self.a.post(self.u+"/inspect",json=dict(req,text="x=(")).json()["syntax"])
        result=self.a.post(self.u+"/inspect",json=dict(req,text="def greet(): return 1",single=True)).json()
        self.assertIn('if __name__',result["text"])
        self.assertIn("return 1",result["text"])

    def test_quota_and_reserve(self):
        import manage
        manage.take({})
        self.a.post(self.u+"/members",json=dict(name="boris",role="edit",limit=1)).raise_for_status()
        self.a.post(self.u+"/policy",json=dict(reserve=1)).raise_for_status()
        with patch.dict(os.environ,DAILY_TASKS="3"):
            self.ask("local",self.b).raise_for_status()
            self.assertEqual(self.ask("local",self.b).status_code,429)
            self.ask("local").raise_for_status()
            self.assertEqual(self.ask("local").status_code,429)
            self.ask("shell").raise_for_status()
            self.assertEqual(sum(v["requests"] for v in self.a.get(self.u).json()["byProject"]),3)

    def test_ollama_transport(self):
        task=dict(rev=1,path="main.py",question="question",provider="ollama",recipient="http://localhost",confirm=True,model="test",output=99)
        with patch.dict(os.environ,OLLAMA_URL="http://localhost",OLLAMA_MODEL="test",OLLAMA_KEEP_SECONDS="0",
              OLLAMA_LOCATION="research",OLLAMA_RETENTION="7 days",OLLAMA_REVIEWED="2026-02-20"),patch.object(assist.urllib.request,"build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"message":{"content":"result"},"done_reason":"length"}'
            preview=self.a.post(self.u+"/preview",json=task).json()
            self.a.post(self.u+"/ask",json=dict(task,previewHash=preview["hash"])).raise_for_status()
            sent=json.loads(opener.return_value.open.call_args.args[0].data)
            policy,content=preview["payload"].split("\n",1)
            self.assertEqual(sent["messages"],[{"role":"system","content":policy},{"role":"user","content":content}])
            self.assertEqual(sent["options"]["num_predict"],99)
            self.assertEqual(sent["keep_alive"],0)
            self.assertTrue(self.a.get(self.u+"/jobs").json()[0]["details"]["truncated"])
            me=self.a.get("/api/me").json()
            self.assertEqual(me["site"],"research")
            self.assertIn("2026-02-20",me["retention"]["ollama"])
            self.assertEqual(self.a.post(self.u+"/ask",json=dict(task,question="changed",previewHash=preview["hash"])).status_code,409)

    def test_bridge_report(self):
        import files
        import bridge
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"src"
            source.mkdir()
            (source/"test.txt").write_text("before\n")
            (source/"pointer").write_text("version https://git-lfs.github.com/spec/v1\noid sha256:"+"a"*64+"\nsize 99\n")
            (source/".git").mkdir()
            (source/".env").write_text("ignored")
            report=bridge.report(source)
            self.assertEqual(report["files"],2)
            self.assertEqual(report["skipped"],{"служебные":1,"настройки":1})
            self.assertEqual(report["pointers"],["pointer"])
            self.assertFalse(list(root.glob("*.zip")))
            (source/"TEST.txt").write_text("conflict")
            with self.assertRaisesRegex(ValueError,"TEST.txt.*test.txt"):
                bridge.snapshot(source)
            old={"test.txt":"before\n"}
            new={"test.txt":"after\n"}
            self.assertIn("+after",bridge.lines(old,new,"test.txt"))
            self.assertIn("-before",bridge.lines(old,new,"test.txt"))
            self.assertEqual(bridge.verify(old,new),["test.txt"])
            self.assertEqual(bridge.long_paths(new,root,4),[str(root/"test.txt")])

    def test_old_secret_and_retention(self):
        import store
        self.ask("local").raise_for_status()
        with store.db(True) as c:
            c.execute("UPDATE jobs SET answer=?",("ghp_"+"X"*40,))
        self.assertNotIn("ghp_",self.a.get(self.u+"/jobs").text)
        self.assertIn("скрыто",self.a.get(self.u+"/jobs").text)
        self.a.post(self.u+"/policy",json=dict(days=1)).raise_for_status()
        with store.db(True) as c:
            c.execute("UPDATE jobs SET created=created-90000")
        import manage
        manage.maintenance()
        self.assertEqual(self.a.get(self.u+"/jobs").json(),[])

    def test_queue_positions_and_visibility(self):
        import manage
        manage.take({})
        self.ask().raise_for_status()
        other=self.a.post("/api/projects",json=dict(title="B")).json()["id"]
        url="/api/projects/"+other
        self.a.post(url+"/ask",json=dict(rev=1,path="main.py",provider="shell",question="test",confirm=True)).raise_for_status()
        current=self.a.get(url+"/jobs").json()[0]
        self.assertEqual(current["ahead"],1)
        manage.take({})
        updated=self.a.get(url+"/jobs?known="+current["id"]+".queued").json()
        self.assertEqual(updated[0]["ahead"],0)

    def test_runtime_and_scripts(self):
        import manage
        manage.take({})
        self.a.post(self.u+"/policy",json=dict(runtime="runsc",scripts={"tests":"python -m unittest"})).raise_for_status()
        self.assertEqual(self.ask().status_code,403)
        req=dict(provider="shell",question="tests",confirm=True,path="main.py",rev=1)
        self.assertEqual(self.a.post(self.u+"/ask",json=req).status_code,503)
        manage.take({"runtime":"runsc"})
        self.a.post(self.u+"/ask",json=req).raise_for_status()
        job=manage.take({"runtime":"runsc"})
        self.assertEqual(job["payload"]["command"],"python -m unittest")
        self.assertEqual(job["runtime"],"runsc")
        with patch.dict(os.environ,WORKSPACE_RUNTIME=""):
            with self.assertRaisesRegex(ValueError,"runtime"):
                worker.execute(job,{})

    def test_proposal_attribution(self):
        import manage
        manage.take(worker.privacy.announce({"claude":"test-profile"}))
        with patch.dict(os.environ,CLOUD_USERS="anna"):
            self.ask("claude").raise_for_status()
            job=manage.take(worker.privacy.announce({"claude":"test-profile"}))
            manage.finish(dict(job,result=["answer",1,1,0]))
        self.a.put(self.u+"/files",json=dict(rev=1,path="main.py",text="x=0",job=job["id"])).raise_for_status()
        self.a.post(self.u+"/jobs/"+job["id"]+"/erase").raise_for_status()
        note=self.a.get(self.u).json()["versions"][0]["note"]
        self.assertIn("test-profile",note)
        self.assertIn(job["id"],note)
        self.assertNotIn("answer",note)

    def test_capture_preserves_tail(self):
        from io import BytesIO
        namespace={}
        # Extract the fixed stream reader only. No shell or container execution.
        source=worker.BOOT[worker.BOOT.index("output ="):worker.BOOT.index("with tempfile.TemporaryFile")]
        exec(compile(source,"<reader>","exec"),namespace)
        namespace["collect"](BytesIO(b"head"+b"x"*100000+b"last-error"),1)
        text,truncated=namespace["output"][1]
        self.assertTrue(truncated)
        self.assertTrue(text.startswith("head"))
        self.assertTrue(text.endswith("last-error"))
        self.assertEqual(len(text),24000)

    def test_membership_boundary_survives_job_deletion(self):
        job=self.ask("local").json()
        self.a.post(self.u+"/members",json=dict(name="boris",role="read",future=True)).raise_for_status()
        self.a.post(self.u+"/jobs/"+job["id"]+"/erase").raise_for_status()
        self.ask("local",question="new-message").raise_for_status()
        self.assertIn("new-message",self.b.get(self.u+"/jobs").text)
