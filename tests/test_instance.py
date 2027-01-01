import asyncio
import json
import os
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
import test_workspace as base
import identity
import store as s
import manage
import operations
import nas_check


class Instance(unittest.TestCase):
    setUp=base.Workspace.setUp

    def test_identity(self):
        issuer,origin="https://id.test","https://portal.test"
        with patch.dict(os.environ,MANGO_CLIENT_ID="maw",MANGO_ISSUER=issuer,MANGO_ORIGIN=origin,MANGO_CLIENT_SECRET="example"),patch.object(s,"SECURE",True):
            s.account("remote",subject="remote1")
            s.account("other",subject="remote2")
            c=base.TestClient(base.main.app,base_url=origin,follow_redirects=False)
            def flow():
                loc=c.get("/auth/start").headers["location"]
                state=parse_qs(urlsplit(loc).query)["state"][0]
                return "/auth/callback?state="+state+"&code=test"
            first,second=flow(),flow()
            with patch.object(identity,"verify",side_effect=[("remote1","a"),("remote2","b")]):
                self.assertEqual(c.get(first).status_code,303)
                self.assertEqual(c.get(second).status_code,409)
            self.assertEqual(c.get("/api/me").json()["user"],"remote")
            self.assertEqual(operations.report()["sessions"],{"local":2,"portal":1})
            private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
            pub=dict(json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key())),kid="key")
            claims=dict(iss=issuer,iat=s.now(),aud="maw",sid="a",jti="test",events={identity.LOGOUT:{}})
            token=jwt.encode(claims,private,algorithm="RS256",headers={"kid":"key"})
            with patch.object(identity,"fetch",return_value={"keys":[pub]}):
                for _ in range(2):
                    c.post("/auth/logout",data={"logout_token":token}).raise_for_status()
            self.assertEqual(c.get("/api/me").status_code,401)
            self.a.get("/api/me").raise_for_status()
            old=flow()
            with patch.dict(os.environ,MANGO_ISSUER=issuer+"/new"),patch.object(identity,"fetch") as fetch:
                self.assertEqual(c.get(old).status_code,403)
                fetch.assert_not_called()
            def slow(*args):
                args[1]["expires"]=s.now()
                return "remote1","a"
            with patch.object(identity,"verify",side_effect=slow):
                self.assertEqual(c.get(flow()).status_code,403)
            self.assertIn("отмен",c.get(flow().replace("code=test","error=access_denied")).text)

    def test_early(self):
        response=self.a.post("/api/login",content=b"x"*1048577)
        self.assertEqual(response.status_code,413)
        self.assertEqual(response.headers.get("Cache-Control"),"no-store")

    def test_interrupted(self):
        with self.assertRaises(asyncio.CancelledError):
            with s.db(True) as c:
                s.save(c,self.id,"anna",1,{"a":"b"},"interrupted")
                raise asyncio.CancelledError()
        with s.db(True) as c:
            self.assertEqual(c.execute("SELECT rev FROM projects").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT max(rev) FROM versions").fetchone()[0],1)
            self.assertFalse(c.execute("SELECT 1 FROM events WHERE note='interrupted'").fetchone())
        self.assertEqual(operations.page_stats(100,70,100,4096),{"pending":30,"reclaimable":409600})
        with patch.object(s,"BUSY_SECONDS",0.02),s.db(True):
            response=self.a.put(self.u+"/files",json=dict(rev=1,path="main.py",text="retry"))
            self.assertEqual(response.status_code,503)
            self.assertIn("повтор",response.text)
        self.a.put(self.u+"/files",json=dict(rev=1,path="main.py",text="retry")).raise_for_status()

    def test_volume(self):
        with patch.object(s,"HOME",s.HOME/"gone"),patch.dict(os.environ,WORKSPACE_EXPECT_VOLUME="1"):
            with self.assertRaises(RuntimeError): s.setup()
            self.assertFalse(s.HOME.exists())
        service=dict(image="maw",ports=[dict(published=1,target=2)],volumes=[{"target":"/tmp"},{"target":"/state"}],mem_limit=1,pids_limit=1)
        self.assertEqual(nas_check.inventory(dict(services={"web":service}),{"volume":"/state"})[1],{})
        self.assertEqual(nas_check.storage(20,2,100,1,"ext4")["available"],2)
        self.assertFalse(nas_check.storage(20,2,100,1,"nfs")["ready"])
        self.assertFalse(nas_check.storage(20,2,0,1,"ext4")["ready"])

    def test_capacity(self):
        values=[1,2,3,4,6]+[None]*5
        measurement=operations.exercise([dict(users=10,bytes=500,requests={"read":values},memory=100,base=20)],500,100)
        self.assertEqual(measurement["stages"][0]["read"]["success"],.5)
        self.assertEqual(measurement["supported"],0)
        self.assertEqual(operations.duration([(0,10),(5,15)]),15)

    def test_operations(self):
        import site_check
        cfg={"apps":{"http":{"servers":{"s":{"routes":[{"match":[{"host":["old.test"]}],
          "handle":[{"handler":"request_body","max_size":2048}]}]}}}}}
        result=site_check.site("https://new.test",cfg,{"redirectUris":["https://new.test/wrong"]},"ok","trust")
        self.assertFalse(result["callback"])
        self.assertEqual(result["old"],["old.test"])
        self.assertFalse(result["import"])
        self.assertIn("довер",result["connection"])
        self.assertEqual(site_check.mapping([["a","c"],["b","c"]])["conflicts"],["c"])
        self.assertTrue(site_check.recovery_login(manage.backup(),"anna","just-for-tests-123"))
        self.assertFalse(site_check.recovery_login(manage.backup(),"anna","wrong-password"))
        s.availability("anna",s.now()+3600)
        self.assertFalse(site_check.recovery_login(manage.backup(),"anna","just-for-tests-123"))

    def test_storage_write_error(self):
        with patch.object(s,"storage_fault",None):
            exc=sqlite3.OperationalError("readonly")
            exc.sqlite_errorcode=sqlite3.SQLITE_READONLY
            with self.assertRaises(sqlite3.OperationalError):
                with s.db(True): raise exc
            self.assertTrue(s.storage_fault)
            self.assertEqual(self.a.get("/api/availability").json()["readOnly"],True)
            self.assertEqual(self.a.put(self.u+"/files",json=dict(rev=1,path="main.py",text="x")).status_code,503)
            self.a.get(self.u).raise_for_status()

    def test_stable_and_headroom(self):
        row=dict(users=30,bytes=500,requests={"read":[1,2,3,4,5]},memory=50,base=20,recovery=[[19,0],[20,0]])
        self.assertEqual(operations.exercise([row],500,100)["supported"],30)
        self.assertEqual(operations.exercise([row],500,25)["supported"],0)
        with self.assertRaises(ValueError):operations.exercise([row],501,100)

    def test_gateway_maintenance(self):
        import assist
        with s.db(True) as c:
            row=c.execute("SELECT * FROM projects WHERE id=?",(self.id,)).fetchone()
            assist.enqueue(c,row,"anna","chat","codex","main.py","synthetic","example")
        operations.hold_gateway("codex",True)
        self.assertIsNone(manage.take({}))
        with s.db() as c:
            self.assertEqual(c.execute("SELECT status FROM jobs").fetchone()[0],"queued")
        operations.hold_gateway("codex",False)
        with s.db() as c:
            self.assertNotIn("codex",operations.paused_providers(c))

    def test_restored_without_portal(self):
        # Trusted copy only. No browser state from the original instance.
        backup = manage.backup()
        with patch.object(s, "HOME", s.HOME/"rehearsal"), patch.dict(
                os.environ, MANGO_ISSUER="", MANGO_CLIENT_ID=""), patch.object(identity,"fetch") as network:
            manage.restore(backup)
            s.setup()
            operator = base.TestClient(base.main.app,headers={"X-Mango":"1"})
            self.assertEqual(operator.get("/auth/start").status_code,503)
            self.assertEqual(operator.get(self.u).status_code,401)
            operator.post("/api/login",json=dict(name="anna",password="just-for-tests-123")).raise_for_status()
            self.assertEqual(operator.get("/api/me").json()["user"],"anna")
            self.assertEqual(operator.get(self.u).json()["files"],base.files.SAMPLE)
            network.assert_not_called()

    def test_cancel_inflight_http_transaction(self):
        import httpx
        from fastapi import FastAPI
        fixture=FastAPI()
        async def cancel():
            entered=asyncio.Event()
            @fixture.post("/transaction")
            async def write():
                with s.db(True) as c:
                    s.save(c,self.id,"anna",1,{"temp.txt":"partial"},"pending")
                    entered.set()
                    await asyncio.Event().wait()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fixture),
                                         base_url="http://testserver") as client:
                request=asyncio.create_task(client.post("/transaction"))
                await asyncio.wait_for(entered.wait(),2)
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
        asyncio.run(cancel())
        with patch.object(s,"BUSY_SECONDS",0):
            self.a.put(self.u+"/files",json=self.file).raise_for_status()
        project=self.a.get(self.u).json()
        self.assertNotIn("temp.txt",project["files"])
        self.assertEqual(project["files"]["note.txt"],"hello")

    def test_analysis_waits_for_memory(self):
        from concurrent.futures import ThreadPoolExecutor
        import analysis
        import threading
        waiting=threading.Event()
        available=threading.Event()
        def read_free():
            waiting.set()
            return analysis.CHILD_BYTES + analysis.WEB_RESERVE if available.is_set() else 0
        with patch.object(analysis,"free_memory",side_effect=read_free), ThreadPoolExecutor(1) as pool:
            task=pool.submit(analysis.analyze,"check",{"file.py":"x = 1"})
            self.assertTrue(waiting.wait(2))
            self.assertFalse(task.done())
            self.assertEqual(analysis.running,0)
            available.set()
            self.assertIsInstance(task.result(timeout=7),list)
            self.assertEqual(analysis.running,0)
        with patch.object(analysis,"free_memory",return_value=0),self.assertRaisesRegex(ValueError,"память"):
            analysis.acquire(.01)
        root=s.HOME/"cgroup"
        root.mkdir()
        (root/"memory.max").write_text("1000")
        (root/"memory.current").write_text("400")
        self.assertEqual(analysis.free_memory(root),600)

    def test_nas_read_phases(self):
        def docker(*args,raw=None):
            if args[0]=="volume":
                return args[2]
            if raw==nas_check.PROBE:
                return "PASS prepared"
            self.assertEqual(raw,nas_check.RESTART)
            return json.dumps({"status":"PASS restart","first_read_ms":2.4,"repeat_read_ms":.12})
        with patch.object(nas_check,"docker",side_effect=docker),patch("time.sleep") as sleep:
            result=nas_check.smoke("mango-ai-workspace:test",3)
        sleep.assert_called_once_with(3)
        self.assertEqual([x["phase"] for x in result],["prepare","first","repeat"])
        self.assertEqual(result[1]["idle_seconds"],3)
        self.assertEqual(result[2]["idle_seconds"],0)
        for row in result[1:]:
            self.assertIn("ms",row)
            self.assertEqual(row["first_read_ms"],2.4)
            self.assertEqual(row["repeat_read_ms"],.12)
        with self.assertRaises(ValueError):
            nas_check.smoke("mango-ai-workspace:test",-1)
