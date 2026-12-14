from pathlib import Path
import tempfile
import unittest
from openremote_agent.config import Config
from openremote_agent.engine import Agent
from openremote_agent.router import Router
from openremote_agent.gateway_ops import GatewayOperations

class Diagnostic081Tests(unittest.IsolatedAsyncioTestCase):
    async def test_viewer_diagnostics_and_access(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            a=Agent(Config("test",base/"root",base/"state",role="viewer"))
            try:
                ws=a.list_workspaces()["workspaces"][0]
                self.assertEqual(ws["access"],"read")
                self.assertEqual(ws["configured_access"],"write")
                with self.assertRaisesRegex(PermissionError,r"PERMISSION_DENIED:.*operation_id="):
                    a.write_text("test","no")
                self.assertFalse((base/"root/test").exists())
                router=Router(a)
                for name in ("cpu_inventory","disk_inventory","thermal_metrics",
                             "memory_inventory","list_commands","tunnel_metrics","privileged_diagnostics"):
                    r=await router.call(name,{})
                    self.assertIsInstance(r["data"],dict)
                    self.assertTrue(r["operation_id"])
                with self.assertRaises(ValueError):
                    await router.call("disk_health",{"device":"../bad"})
                r=await GatewayOperations(router).batch_query([{"tool":"cpu_inventory"},{"tool":"memory_inventory"}])
                self.assertEqual([x["status"] for x in r["items"]],["ok","ok"])
                self.assertGreaterEqual(r["duration_ms"],0)
                self.assertTrue(all(x["duration_ms"]>=0 for x in r["items"]))
                self.assertEqual(a.capabilities()["version"],"0.8.1")
            finally:a.close()
