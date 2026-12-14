from pathlib import Path
import tempfile
import unittest
import asyncio
import hashlib
import json
import os
import pty
import select
import subprocess
import sys
import time
from unittest.mock import AsyncMock, patch
from openremote_agent.config import Config, CommandSpec, load_config
from openremote_agent.engine import Agent

class EngineeringTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.cfg=self.base/"agent.json"
        self.root=self.base/"sandbox"
        self.state=self.base/"state"
        self.cfg.write_text(json.dumps({"device_id":"test","root":str(self.root),"state":str(self.state),
            "role":"admin","ad_hoc_enabled":True,"terminal_enabled":True,
            "docker_enabled":True,"docker_containers":["demo"],"journal_units":["demo.service"],
            "commands":{"debug":{"argv":["/usr/bin/python3","-i"],"summary":"debugger test"}},
            "debug_commands":["debug"],"serial_ports":["/dev/ttyACM0"]}))
        self.cfg.chmod(0o600)
        self.a=Agent(load_config(self.cfg),self.cfg)
    def tearDown(self):
        self.a.close()
        self.temp.cleanup()
    async def test_tree_copy_move_and_stat(self):
        a=self.a
        (self.root/"src/sub").mkdir(parents=True)
        (self.root/"src/sub/data").write_bytes(b"abc\x00")
        self.assertEqual(a.file_stat("src/sub/data")["size"],4)
        self.assertEqual(a.tree_change("src","dst","copy")["phase"],"dry_run")
        self.assertFalse((self.root/"dst").exists())
        self.assertEqual(a.tree_change("src","dst","copy",False)["phase"],"copied")
        self.assertEqual((self.root/"dst/sub/data").read_bytes(),b"abc\x00")
        self.assertEqual(a.tree_change("dst","renamed","move",False)["phase"],"moved")
        self.assertFalse((self.root/"dst").exists())
        for s,t in [("src","src/sub/x"),("src","renamed"),("src","../bad")]:
            with self.assertRaises((ValueError,OSError)):
                a.tree_change(s,t,"copy",False)
        (self.root/"src/link").symlink_to(self.base)
        with self.assertRaises(ValueError):
            a.tree_change("src","unsafe","copy",False)
        self.assertFalse((self.root/"unsafe").exists())
    async def test_background_copy(self):
        data=os.urandom(5*1024*1024+777)
        (self.root/"big").write_bytes(data)
        r=self.a.copy_file_start("big","out",timeout=60,idempotency_key="copy-test-01")
        jid=r["job_id"]
        r2=self.a.copy_file_start("big","out",timeout=60,idempotency_key="copy-test-01")
        self.assertEqual(r2["job_id"],jid)
        for _ in range(160):
            snap=self.a.job_snapshot(jid)
            if snap["status"] not in {"starting","running"}:break
            await asyncio.sleep(.05)
        self.assertEqual(snap["status"],"completed",snap)
        self.assertEqual(hashlib.sha256((self.root/"out").read_bytes()).digest(),hashlib.sha256(data).digest())
        self.assertIn("completed",snap["stdout_tail"])
    async def test_job_incremental_output(self):
        a=self.a
        r=a.start_job(["/usr/bin/python3","-u","-c","import time; print('LIVE_MARKER',flush=True); time.sleep(8)"],timeout_seconds=15)
        jid=r["job_id"]
        try:
            for _ in range(60):
                snap=a.job_snapshot(jid)
                if "LIVE_MARKER" in snap["stdout_tail"]:break
                await asyncio.sleep(.05)
            self.assertEqual(snap["status"],"running")
            self.assertIn("LIVE_MARKER",snap["stdout_tail"])
        finally:
            a.cancel_job(jid)
            for _ in range(80):
                if a.job_status(jid)["status"] not in {"starting","running"}:break
                await asyncio.sleep(.05)

    async def test_policy_and_diagnostics(self):
        a=self.a
        self.assertGreater(a.process_list()["total"],0)
        self.assertEqual(a.debug_profiles()["profiles"][0]["name"],"debug")
        with patch.object(a,"run_argv",new_callable=AsyncMock,return_value={"exit_code":0}) as cmd:
            await a.docker_control("restart","demo")
            self.assertEqual(cmd.call_args.args[0][-2:],["--","demo"])
            with self.assertRaises(ValueError):await a.docker_control("exec","demo")
            with self.assertRaises(ValueError):await a.docker_control("stop","unknown")
            await a.docker_diagnostics("logs","demo",lines=5)
            self.assertIn("--tail",cmd.call_args.args[0])
            await a.journal_tail("demo.service")
            self.assertIn("--user",cmd.call_args.args[0])
            with self.assertRaises(PermissionError):await a.journal_tail("other.service")
        with patch.object(a,"start_job",return_value={"job_id":"test"}) as job:
            self.assertEqual(a.journal_follow("demo.service")["job_id"],"test")
            self.assertIn("--follow",job.call_args.args[0])
            with self.assertRaises(PermissionError):a.journal_follow("unknown.service")
        with self.assertRaises(PermissionError):a.serial_start("/dev/ttyUSB99")
        with self.assertRaises(PermissionError):a.debug_start("other")
        v=Agent(Config("viewer",self.base/"v",self.base/"vs"))
        try:
            self.assertIn("processes",v.process_list())
            with self.assertRaises(PermissionError):v.tree_change("a","b","move")
            with self.assertRaises(PermissionError):await v.docker_control("list")
        finally:v.close()
    async def test_debug_profile_pty(self):
        a=self.a
        r=a.debug_start("debug",timeout=20)
        tid=r["terminal_id"]
        try:
            for _ in range(80):
                if ">>>" in a.terminal_read(tid,offset=0)["text"]:break
                await asyncio.sleep(.05)
            import base64
            self.assertGreater(a.terminal_write_bytes(tid,base64.b64encode(b"print(6*7)\n").decode())["written"],0)
            for _ in range(80):
                if "42" in a.terminal_read(tid,offset=0)["text"]:break
                await asyncio.sleep(.05)
            else:self.fail("debug PTY missing result")
        finally:
            a.terminal_close(tid)
            for _ in range(80):
                if a.terminal_status(tid)["state"] not in {"running","starting","closing"}:break
                await asyncio.sleep(.05)

class SerialBridgeTests(unittest.TestCase):
    def test_virtual_serial_binary_both_directions(self):
        import termios
        sm,ss=pty.openpty()
        tm,ts=pty.openpty()
        path=os.ttyname(ss)
        script=Path(__file__).resolve().parents[1]/"openremote_agent/serial_bridge.py"
        proc=subprocess.Popen([sys.executable,str(script),path,"115200"],stdin=ts,stdout=ts,
                             stderr=subprocess.PIPE)
        try:
            for _ in range(80):
                if not termios.tcgetattr(ss)[3]&termios.ICANON:break
                time.sleep(.025)
            else:self.fail("Serial bridge not ready")
            os.write(sm,b"\x00\xffABC")
            self.assertTrue(select.select([tm],[],[],3)[0])
            self.assertEqual(os.read(tm,64),b"\x00\xffABC")
            os.write(tm,b"\x01\x80XYZ")
            self.assertTrue(select.select([sm],[],[],3)[0])
            self.assertEqual(os.read(sm,64),b"\x01\x80XYZ")
        finally:
            proc.terminate()
            proc.communicate(timeout=4)
            for fd in (sm,ss,tm,ts):os.close(fd)
