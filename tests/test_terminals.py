from pathlib import Path
import tempfile
import time
import unittest
import uuid
from openremote_agent.config import Config, load_config
from openremote_agent.engine import Agent

class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.config = Config("test", self.base/"sandbox", self.base/"state",
                             role="admin",ad_hoc_enabled=True,terminal_enabled=True)
        self.agent = Agent(self.config)
        self.agents = [self.agent]
    def tearDown(self):
        for a in self.agents:
            try:
                for t in a.terminal_list()["terminals"]:
                    if t["state"] in {"running","starting","closing"}:
                        a.terminal_close(t["terminal_id"])
                        self.wait_state(a,t["terminal_id"],{"closed","exited","failed","lost"})
            except PermissionError:
                pass
            finally:
                a.close()
        self.temp.cleanup()
    def wait_state(self,a,tid,states):
        deadline = time.monotonic()+6
        while time.monotonic()<deadline:
            s=a.terminal_status(tid)
            if s["state"] in states: return s
            time.sleep(.05)
        self.fail(f"Terminal did not reach expected state: {s}")
    def wait_output(self,a,tid,needle):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            r=a.terminal_read(tid,offset=0,limit=16384)
            if needle in r["text"]: return r
            time.sleep(.05)
        self.fail(f"Missing terminal output: {r['text']!r}")
    def test_interactive_persistence_resize_and_exit(self):
        a=self.agent
        s=a.terminal_start(["/usr/bin/python3","-u","-i"],timeout=30)
        self.assertEqual(s["state"],"running",s)
        tid=s["terminal_id"]
        self.wait_output(a,tid,">>>")
        b=Agent(self.config)
        self.agents.append(b)
        self.assertIn(tid,[x["terminal_id"] for x in b.terminal_list()["terminals"]])
        self.assertEqual(b.terminal_resize(tid,40,120)["cols"],120)
        b.terminal_write(tid,"print('VALUE', 6*7)\n")
        out=self.wait_output(a,tid,"VALUE 42")
        self.assertGreater(out["next_offset"],0)
        self.assertEqual(a.terminal_read(tid,offset=out["next_offset"])["text"],"")
        with self.assertRaises(ValueError):
            a.terminal_purge(tid)
        b.terminal_write(tid,"exit()\n")
        self.assertEqual(self.wait_state(a,tid,{"exited"})["exit_code"],0)
        self.assertIn("VALUE 42",b.terminal_read(tid,0)["text"])
        self.assertTrue(b.terminal_purge(tid)["purged"])
    def test_resource_conflict_and_release(self):
        a=self.agent
        b=Agent(Config("other",self.base/"other-root",self.base/"other-state",
                      role="admin",ad_hoc_enabled=True,terminal_enabled=True))
        self.agents.append(b)
        resource="test:"+uuid.uuid4().hex
        s=a.terminal_start(["/usr/bin/sleep","30"],resource=resource,timeout=40)
        self.assertEqual(s["state"],"running",s)
        busy=b.terminal_start(["/usr/bin/sleep","30"],resource=resource,timeout=40)
        self.assertEqual(busy["state"],"failed",busy)
        self.assertEqual(busy["error"],"resource_busy")
        a.terminal_close(s["terminal_id"])
        self.wait_state(a,s["terminal_id"],{"closed","exited"})
        ok=b.terminal_start(["/usr/bin/sleep","30"],resource=resource,timeout=40)
        self.assertEqual(ok["state"],"running",ok)
    def test_jobs_and_terminal_share_resource(self):
        a=self.agent
        b=Agent(Config("other",self.base/"other-root",self.base/"other-state",
                      role="admin",ad_hoc_enabled=True,terminal_enabled=True))
        self.agents.append(b)
        resource="test:"+uuid.uuid4().hex
        s=a.terminal_start(["/usr/bin/sleep","30"],resource=resource,timeout=40)
        j=b.start_job(["/usr/bin/true"],resource=resource)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            info=b.job_status(j["job_id"])
            if info["status"]=="resource_busy": break
            time.sleep(.05)
        self.assertEqual(info["status"],"resource_busy",info)
        a.terminal_close(s["terminal_id"])
        self.wait_state(a,s["terminal_id"],{"closed","exited"})
        j=b.start_job(["/usr/bin/sleep","2"],resource=resource)
        # Wait until child actually holds the lease (not just admission).
        from openremote_agent.resources import shared_lease
        deadline=time.monotonic()+1.5
        while time.monotonic()<deadline:
            try:
                with shared_lease(resource): pass
            except TimeoutError:
                break
            time.sleep(.03)
        else:
            self.fail("Job did not acquire lease")
        s=a.terminal_start(["/usr/bin/true"],resource=resource)
        self.assertEqual(s["state"],"failed",s)
        self.assertEqual(s["error"],"resource_busy")
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            info=b.job_status(j["job_id"])
            if info["status"]=="completed": break
            time.sleep(.05)
        self.assertEqual(info["status"],"completed",info)
        s=a.terminal_start(["/usr/bin/true"],resource=resource)
        self.wait_state(a,s["terminal_id"],{"exited"})

    def test_permission_and_invalid_inputs(self):
        viewer=Agent(Config("viewer",self.base/"viewer",self.base/"viewer-state",role="viewer"))
        self.agents.append(viewer)
        with self.assertRaises(PermissionError):
            viewer.terminal_list()
        disabled=Agent(Config("disabled",self.base/"disabled",self.base/"disabled-state",
                              role="admin",ad_hoc_enabled=True))
        self.agents.append(disabled)
        with self.assertRaises(PermissionError):
            disabled.terminal_start(["/usr/bin/true"])
        for args in [["relative"],[],["/usr/bin/true",""]]:
            with self.assertRaises(ValueError):
                self.agent.terminal_start(args)
        with self.assertRaises(ValueError):
            self.agent.terminal_status("../bad")
        self.assertIn("serial",viewer.hardware_inventory())
    def test_ring_bounded_and_offset(self):
        a=self.agent
        s=a.terminal_start(["/usr/bin/python3","-c","print('A'*700000, end='MARKER')"],timeout=20)
        tid=s["terminal_id"]
        self.wait_state(a,tid,{"exited"})
        r=a.terminal_read(tid,offset=0)
        self.assertTrue(r["truncated"])
        self.assertGreater(r["offset"],0)
        self.assertTrue(a.terminal_read(tid,-1)["text"].endswith("MARKER"))


class TerminalMcpTests(unittest.IsolatedAsyncioTestCase):
    async def test_terminal_survives_mcp_disconnect(self):
        import asyncio
        import json
        import os
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            cfg=base/"agent.json"
            cfg.write_text(json.dumps({"device_id":"test","root":str(base/"sandbox"),
                "state":str(base/"state"),"role":"admin","ad_hoc_enabled":True,
                "terminal_enabled":True}))
            cfg.chmod(0o600)
            params=StdioServerParameters(command=sys.executable,
                args=["-m","openremote_agent.server","--config",str(cfg)],
                env={"PYTHONPATH":str(Path(__file__).resolve().parents[1])})
            tid=None
            try:
                async with stdio_client(params) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        r=await session.call_tool("terminal_start",{"argv":["/usr/bin/python3","-u","-i"],"timeout":30})
                        self.assertFalse(r.isError,str(r.content))
                        tid=r.structuredContent["terminal_id"]
                        self.assertEqual(r.structuredContent["state"],"running")
                async with stdio_client(params) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        r=await session.call_tool("terminal_write",{"terminal_id":tid,"text":"print('MCP', 9*9)\n"})
                        self.assertFalse(r.isError,str(r.content))
                        for _ in range(50):
                            r=await session.call_tool("terminal_read",{"terminal_id":tid,"offset":0})
                            self.assertFalse(r.isError,str(r.content))
                            if "MCP 81" in r.structuredContent["text"]: break
                            await asyncio.sleep(.05)
                        else: self.fail("PTY output did not arrive across MCP connections")
                        r=await session.call_tool("terminal_close",{"terminal_id":tid})
                        self.assertFalse(r.isError,str(r.content))
            finally:
                if tid:
                    a=Agent(load_config(cfg))
                    try:
                        if a.terminal_status(tid)["state"] in {"running","starting","closing"}:
                            a.terminal_close(tid)
                        for _ in range(60):
                            if a.terminal_status(tid)["state"] not in {"running","starting","closing"}: break
                            await asyncio.sleep(.05)
                    finally: a.close()
