from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock
from openremote_agent.config import Config, Workspace
from openremote_agent.engine import Agent
from openremote_agent.server import Server

class RemoteToolsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("needle outside")
        (self.repo / "src").mkdir()
        (self.repo / "src/main.py").write_text("NEEDLE\nneedle second\n")
        (self.repo / "binary.txt").write_bytes(b"needle\x00")
        (self.repo / "outside").symlink_to(self.outside, target_is_directory=True)
        (self.repo / "leak.txt").symlink_to(self.outside / "secret.txt")
        self.agent = Agent(Config("test", self.base/"sandbox", self.base/"state",
                           role="admin", ad_hoc_enabled=True,
                           workspaces={"repo": Workspace(self.repo, "write")}))
    def tearDown(self):
        self.agent.close()
        self.temp.cleanup()
    async def test_content_and_name_search(self):
        r = self.agent.search_files("needle", workspace="repo")
        self.assertEqual([(x["path"],x["line"]) for x in r["matches"]],
                         [("src/main.py",1),("src/main.py",2)])
        self.assertEqual(len(self.agent.search_files("needle", case_sensitive=True, workspace="repo")["matches"]),1)
        self.assertEqual(self.agent.search_files("main", mode="name", workspace="repo")["matches"], [{"path":"src/main.py"}])
        self.assertTrue(self.agent.search_files("needle", limit=1, workspace="repo")["truncated"])
        for path in ["../outside", "/etc", "outside"]:
            with self.assertRaises(ValueError):
                self.agent.search_files("needle", path=path, workspace="repo")
    async def test_metrics_and_git(self):
        r = self.agent.host_metrics(workspace="repo")
        self.assertGreater(r["cpu_count"],0)
        self.assertGreater(r["memory_bytes"]["MemTotal"],0)
        subprocess.run(["git","init","-q",str(self.repo)],check=True)
        r = await self.agent.git_inspect(workspace="repo")
        self.assertEqual(r["exit_code"],0)
        self.assertIn("src/", r["stdout"])
        with self.assertRaises(ValueError):
            await self.agent.git_inspect(path="outside",workspace="repo")
    async def test_service_no_untrusted_options(self):
        self.agent.run_argv = AsyncMock(return_value={"exit_code":0})
        await self.agent.service_status("test.service",workspace="repo")
        args = self.agent.run_argv.await_args.args[0]
        self.assertEqual(args[-1],"test.service")
        self.assertIn("--user",args)
        with self.assertRaises(ValueError):
            await self.agent.service_status("--help",workspace="repo")
    async def test_viewer_cannot_execute(self):
        a = Agent(Config("viewer", self.base/"other", self.base/"other-state",
                         role="viewer"))
        try:
            self.assertEqual(a.search_files("needle")["matches"],[])
            for call in [a.git_inspect(), a.service_status("x.service")]:
                with self.assertRaises(PermissionError):
                    await call
        finally:
            a.close()
    async def test_mcp_registration(self):
        server = Server(self.agent)
        names = {t.name for t in await server.mcp.list_tools()}
        self.assertTrue({"search_files","git_inspect","host_metrics","service_status",
                         "job_snapshot","task_checkpoint","task_resume"} <= names)
