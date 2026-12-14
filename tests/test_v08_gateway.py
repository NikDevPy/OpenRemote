from pathlib import Path
import tempfile
import hashlib
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from openremote_agent.config import Config, SSHPeer
from openremote_agent.engine import Agent
from openremote_agent.router import Router
from openremote_agent.gateway_ops import GatewayOperations, MAX_COPY

class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.a=Agent(Config("local", self.base/"a",self.base/"as",role="operator"))
        self.b=Agent(Config("peer", self.base/"b",self.base/"bs",role="operator"))
        self.router=Router(self.a)
        self.ops=GatewayOperations(self.router)
        self.a.config.peers["peer"]=SSHPeer(target="test",host_name="localhost",
                                     python="/usr/bin/python3",config_path="/tmp/agent.json")
    def tearDown(self):
        self.a.close()
        self.b.close()
        self.temp.cleanup()
    async def test_local_copy_replace_and_empty(self):
        data=bytes(range(256))*1800
        (self.a.config.root/"src.bin").write_bytes(data)
        r=await self.ops.copy_file(None,"sandbox","src.bin",None,"sandbox","dst.bin")
        self.assertEqual(r["sha256"],hashlib.sha256(data).hexdigest())
        self.assertEqual((self.a.config.root/"dst.bin").read_bytes(),data)
        with self.assertRaises(ValueError):
            await self.ops.copy_file(None,"sandbox","src.bin",None,"sandbox","dst.bin")
        (self.a.config.root/"src.bin").write_bytes(b"")
        r=await self.ops.copy_file(None,"sandbox","src.bin",None,"sandbox","dst.bin",r["sha256"])
        self.assertEqual(r["size"],0)
        self.assertEqual((self.a.config.root/"dst.bin").read_bytes(),b"")
    async def test_remote_endpoint_and_integrity_failure(self):
        # Exercise the relay with a distinct real Agent and mock only SSH transport.
        data=b"payload"*30000
        (self.a.config.root/"src").write_bytes(data)
        original=self.ops.endpoint
        async def endpoint(stack, device):
            if device=="peer":
                async def remote(tool,args):
                    return await Router(self.b).call(tool,args,"peer")
                return remote
            return await original(stack,device)
        self.ops.endpoint=endpoint
        r=await self.ops.copy_file("local","sandbox","src","peer","sandbox","dest")
        self.assertEqual(r["target_device"],"peer")
        self.assertEqual((self.b.config.root/"dest").read_bytes(),data)
        before=self.a.read_binary_chunk
        def corrupt(*args,**kwargs):
            result=before(*args,**kwargs)
            import base64
            raw=base64.b64decode(result["data_base64"])
            result["data_base64"]=base64.b64encode(b"X"+raw[1:]).decode()
            return result
        self.a.read_binary_chunk=corrupt
        with self.assertRaises(ValueError):
            await self.ops.copy_file("local","sandbox","src","peer","sandbox","bad")
        self.assertFalse((self.b.config.root/"bad").exists())
        self.assertFalse(list(self.b.config.root.glob(".openremote-upload-*")))
    async def test_limits_and_permissions(self):
        (self.a.config.root/"big").write_bytes(b"x"*(MAX_COPY+1))
        for source,target,dst in [("local","local","dest"),("local","unknown","dest")]:
            with self.assertRaises(ValueError):
                await self.ops.copy_file(source,"sandbox","big",target,"sandbox",dst)
        viewer=Agent(Config("viewer",self.base/"v",self.base/"vs",role="viewer"))
        try:
            with self.assertRaises(PermissionError):
                await GatewayOperations(Router(viewer)).copy_file(None,"sandbox","big",None,"sandbox","dest")
        finally:viewer.close()
    async def test_batch(self):
        (self.a.config.root/"test").write_text("works")
        r=await self.ops.batch_query([{"tool":"system_info"},{"tool":"read_text","arguments":{"path":"test"}},
                                     {"tool":"read_text","arguments":{"path":"missing"}}])
        self.assertEqual([x["status"] for x in r["items"]],["ok","ok","failed"])
        self.assertEqual(r["items"][1]["result"]["content"],"works")
        for q in [{"tool":"run_argv"},{"tool":"read_text","arguments":{"path":"test","device_id":"peer"}},
                  {"tool":"system_info","device_id":"unknown"},{"tool":"batch_query"}]:
            with self.assertRaises(ValueError):
                await self.ops.batch_query([q])

    async def test_real_stdio_peer_relay(self):
        import json
        import sys
        from mcp import StdioServerParameters
        cfg=self.base/"peer.json"
        cfg.write_text(json.dumps({"device_id":"peer","root":str(self.b.config.root),
                                  "state":str(self.b.config.state),"role":"operator"}))
        cfg.chmod(0o600)
        # Real MCP handshake and structured binary responses; SSH transport
        # replaced with a local stdio process, no actual remote host required.
        self.router.ssh_params=lambda peer: StdioServerParameters(
            command=sys.executable,args=["-m","openremote_agent.server","--config",str(cfg)],
            env={"PYTHONPATH":str(Path(__file__).resolve().parents[1])})
        data=bytes(range(256))*1300
        (self.a.config.root/"src.bin").write_bytes(data)
        r=await self.ops.copy_file("local","sandbox","src.bin","peer","sandbox","dest.bin")
        self.assertEqual(r["sha256"],hashlib.sha256(data).hexdigest())
        self.assertEqual((self.b.config.root/"dest.bin").read_bytes(),data)
        await self.ops.copy_file("peer","sandbox","dest.bin","local","sandbox","returned.bin")
        self.assertEqual((self.a.config.root/"returned.bin").read_bytes(),data)
