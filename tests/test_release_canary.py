"""Release canary: real MCP stdio connections, independent disposable profiles."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path
import unittest
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

class ReleaseCanary(unittest.IsolatedAsyncioTestCase):
    async def test_two_profiles_and_reconnect(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            def config(name,role):
                path=base/(name+".json")
                path.write_text(json.dumps({"device_id":name,
                    "root":str(base/(name+"-root")),"state":str(base/(name+"-state")),
                    "role":role,"ad_hoc_enabled":role=="admin","terminal_enabled":role=="admin"}))
                path.chmod(0o600)
                return StdioServerParameters(command=sys.executable,
                    args=["-m","openremote_agent.server","--config",str(path)],
                    env={"PYTHONPATH":str(Path(__file__).resolve().parents[1])})
            primary=config("primary-canary","admin")
            secondary=config("secondary-canary","viewer")
            job=None
            try:
                async with stdio_client(primary) as (r,w):
                    async with ClientSession(r,w) as s:
                        await s.initialize()
                        self.assertEqual(len((await s.list_tools()).tools),92)
                        result=await s.call_tool("write_text",{"path":"private.txt","content":"canary"})
                        self.assertFalse(result.isError,str(result.content))
                        started=await s.call_tool("start_job",{"argv":["/usr/bin/python3","-u","-c","import time;print('CANARY',flush=True);time.sleep(2)"],"timeout_seconds":15})
                        self.assertFalse(started.isError,str(started.content))
                        job=started.structuredContent["job_id"]
                async with stdio_client(secondary) as (r,w):
                    async with ClientSession(r,w) as s:
                        await s.initialize()
                        cap=await s.call_tool("capabilities",{})
                        self.assertEqual(cap.structuredContent["role"],"viewer")
                        self.assertFalse(cap.structuredContent["features"]["terminal"])
                        for name,args in [
                            ("read_text",{"path":"private.txt"}),
                            ("write_text",{"path":"unauthorized.txt","content":"x"}),
                            ("run_argv",{"argv":["/usr/bin/true"]}),
                            ("terminal_list",{}),
                            ("privileged_request",{"action":"diagnostic"}),
                            ("job_status",{"job_id":job})]:
                            result=await s.call_tool(name,args)
                            self.assertTrue(result.isError,name)
                async with stdio_client(primary) as (r,w):
                    async with ClientSession(r,w) as s:
                        await s.initialize()
                        result=await s.call_tool("read_text",{"path":"private.txt"})
                        self.assertEqual(result.structuredContent["content"],"canary")
                        for _ in range(50):
                            result=await s.call_tool("job_snapshot",{"job_id":job})
                            self.assertFalse(result.isError,str(result.content))
                            if result.structuredContent["status"]=="completed":break
                            await asyncio.sleep(.1)
                        self.assertEqual(result.structuredContent["status"],"completed")
                        self.assertIn("CANARY",result.structuredContent["stdout_tail"])
            finally:
                # The command is bounded even if the test fails.
                if job:
                    from openremote_agent.config import load_config
                    from openremote_agent.engine import Agent
                    a=Agent(load_config(base/"primary-canary.json"))
                    try:
                        if a.job_status(job)["status"] in {"starting","running"}:
                            a.cancel_job(job)
                            for _ in range(50):
                                if a.job_status(job)["status"] not in {"starting","running"}:break
                                await asyncio.sleep(.1)
                    finally:a.close()
