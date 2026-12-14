from pathlib import Path
import tempfile
import unittest
import subprocess
from unittest.mock import AsyncMock
from openremote_agent.config import Config, Workspace
from openremote_agent.engine import Agent

class BatchAndDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.repo=self.base/"repo"
        self.repo.mkdir()
        (self.repo/"a.txt").write_text("one")
        (self.repo/"b.txt").write_text("two")
        self.agent=Agent(Config("test",self.base/"sandbox",self.base/"state",
            role="admin",ad_hoc_enabled=True,git_write_enabled=True,
            user_service_units=("demo.service",),
            workspaces={"repo":Workspace(self.repo,"write")}))
    def tearDown(self):
        self.agent.close()
        self.temp.cleanup()
    async def test_batch_preflight_and_apply(self):
        a=self.agent
        r=a.batch_read(["a.txt","b.txt","missing"],workspace="repo")
        self.assertEqual([x["status"] for x in r["items"]],["ok","ok","unavailable"])
        h=r["items"][0]["sha256"]
        edits=[{"path":"a.txt","content":"new","expected_sha256":h},
               {"path":"b.txt","content":"changed","expected_sha256":"0"*64}]
        r=a.batch_edit(edits,False,workspace="repo")
        self.assertEqual(r["phase"],"preflight_failed")
        self.assertEqual((self.repo/"a.txt").read_text(),"one")
        edits[1]={"path":"c.txt","content":"created","expected_sha256":None}
        self.assertEqual(a.batch_edit(edits,workspace="repo")["phase"],"dry_run")
        self.assertFalse((self.repo/"c.txt").exists())
        self.assertEqual(a.batch_edit(edits,False,workspace="repo")["applied"],2)
        self.assertEqual((self.repo/"a.txt").read_text(),"new")
        self.assertEqual((self.repo/"c.txt").read_text(),"created")
        self.assertEqual(a.batch_edit(edits,False,workspace="repo")["applied"],0)
    async def test_directory_and_symlink(self):
        a=self.agent
        self.assertTrue(a.make_directory("sub",workspace="repo")["created"])
        (self.repo/"link").symlink_to(self.base,target_is_directory=True)
        for path in ["../escape","link/escape","/tmp/escape"]:
            with self.assertRaises((ValueError,OSError)):
                a.make_directory(path,workspace="repo")
        r=a.batch_edit([{"path":"link/escape","content":"x","expected_sha256":None}],
                       False,workspace="repo")
        self.assertEqual(r["applied"],0)
        self.assertFalse((self.base/"escape").exists())
        with self.assertRaises(ValueError):
            a.batch_edit([{"path":"a.txt","content":"x","expected_sha256":None},
                          {"path":"./a.txt","content":"y","expected_sha256":None}],workspace="repo")
    async def test_git_mutations(self):
        a=self.agent
        subprocess.run(["git","init","-q",str(self.repo)],check=True)
        for key,val in [("user.name","Test"),("user.email","test@example.invalid"),("commit.gpgsign","false")]:
            subprocess.run(["git","-C",str(self.repo),"config",key,val],check=True)
        r=await a.git_change("stage",files=["a.txt"],workspace="repo")
        self.assertEqual(r["exit_code"],0,r)
        r=await a.git_change("commit",message="test commit",workspace="repo")
        self.assertEqual(r["exit_code"],0,r)
        r=await a.git_change("branch_create",branch="feature/test",workspace="repo")
        self.assertEqual(r["exit_code"],0,r)
        r=await a.git_change("switch",branch="feature/test",workspace="repo")
        self.assertEqual(r["exit_code"],0,r)
        r=await a.git_inspect(mode="head",workspace="repo")
        self.assertEqual(r["exit_code"],0,r)
        for action,kwargs in [("push",{}),("stage",{"files":["../a"]}),("switch",{"branch":"--force"})]:
            with self.assertRaises(ValueError):
                await a.git_change(action,workspace="repo",**kwargs)
        (self.repo/"sub").mkdir()
        with self.assertRaises(ValueError):
            await a.git_change("commit",path="sub",message="not root",workspace="repo")
    async def test_service_allowlist(self):
        a=self.agent
        a.run_argv=AsyncMock(return_value={"exit_code":0})
        await a.service_control("demo.service","restart")
        self.assertEqual(a.run_argv.await_args.args[0][-2:],["restart","demo.service"])
        with self.assertRaises(PermissionError):
            await a.service_control("openremote-agent-tunnel.service","stop")
        with self.assertRaises(ValueError):
            await a.service_control("demo.service","disable")
    async def test_viewer_diagnostics_and_denials(self):
        a=Agent(Config("viewer",self.base/"view",self.base/"view-state",role="viewer"))
        try:
            self.assertIsInstance(a.network_inventory()["interfaces"],list)
            self.assertIsInstance(a.gpu_metrics()["nvidia"],list)
            with self.assertRaises(PermissionError):
                a.batch_edit([])
            with self.assertRaises(PermissionError):
                await a.git_change("commit",message="no")
            with self.assertRaises(PermissionError):
                await a.service_control("demo.service","start")
        finally:a.close()
