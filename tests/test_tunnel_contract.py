from pathlib import Path
import tempfile
import unittest
import json
from openremote_agent.config import Config
from openremote_agent.engine import Agent
from openremote_agent.server import Server

class TunnelContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_structured_discovery(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            a=Agent(Config("test",base/"sandbox",base/"state"))
            try:
                tools=await Server(a).mcp.list_tools()
                names={t.name for t in tools}
                self.assertEqual(len(names),len(tools))
                self.assertGreaterEqual(len(tools),72)
                encoded=json.dumps([t.model_dump(mode="json",by_alias=True,exclude_none=True)
                                    for t in tools],ensure_ascii=False).encode()
                self.assertLess(len(encoded),1024*1024)
                for t in tools:
                    self.assertIsNotNone(t.outputSchema,t.name)
                    self.assertIsNotNone(t.annotations,t.name)
                for t in tools:
                    if t.name in {"privileged_request","run_argv","terminal_write"}:
                        self.assertFalse(t.annotations.readOnlyHint,t.name)
                        self.assertTrue(t.annotations.destructiveHint,t.name)
                print("MCP schema:",len(tools),"tools,",len(encoded),"bytes")
            finally:a.close()
