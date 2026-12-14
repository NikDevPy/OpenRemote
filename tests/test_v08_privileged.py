from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from openremote_agent.config import Config
from openremote_agent.engine import Agent
from openremote_agent.privileged import PrivilegedQueue, command

class PrivilegedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        self.cfg=Config("test",self.base/"sandbox",self.base/"state",role="admin",
            privileged_enabled=True,privileged_system_units=("demo.service",),
            privileged_packages=("curl",),privileged_apt_update=True)
        self.q=PrivilegedQueue(self.cfg.state)
    def tearDown(self):
        self.temp.cleanup()
    def test_fixed_commands_and_allowlist(self):
        self.assertEqual(command(self.cfg,"service_restart","demo.service"),
            ["/usr/bin/systemctl","--system","restart","demo.service"])
        self.assertEqual(command(self.cfg,"apt_install","curl")[-1],"curl")
        for action,target in [("shell","bash"),("apt_install","--option"),("apt_update","extra"),("diagnostic","extra")]:
            with self.assertRaises((ValueError,PermissionError)):
                command(self.cfg,action,target)
        with self.assertRaises(PermissionError):
            command(self.cfg,"service_stop","unapproved.service")
        with self.assertRaises(ValueError):
            Config("bad",self.base/"x",self.base/"y",privileged_packages=("--bad",))
    def test_queue_and_cancel(self):
        r=self.q.request(self.cfg,"diagnostic","",launch=False)
        self.assertEqual(r["state"],"pending_review")
        self.assertNotIn("argv",r)
        self.assertEqual(self.q.list()["requests"][0]["request_id"],r["request_id"])
        with self.assertRaises(ValueError):
            self.q.request(self.cfg,"diagnostic","",launch=False)
        self.assertEqual(self.q.cancel(r["request_id"])["state"],"cancelled")
        self.assertFalse(self.q.review(r["request_id"]))
    def test_cancelled_dialog_never_executes(self):
        r=self.q.request(self.cfg,"diagnostic","",launch=False)
        with patch("openremote_agent.privileged.no_new_privileges",return_value=False), \
             patch("openremote_agent.privileged.root_binary",side_effect=lambda x:x), \
             patch("openremote_agent.privileged.subprocess.run",return_value=Mock(returncode=1)) as run:
            self.assertFalse(self.q.review(r["request_id"]))
            self.assertEqual(run.call_count,1)
            self.assertIn("--default-cancel",run.call_args.args[0])
        self.assertEqual(self.q.status(r["request_id"])["state"],"cancelled")
    def test_review_and_pkexec_result(self):
        r=self.q.request(self.cfg,"service_restart","demo.service",launch=False)
        with patch("openremote_agent.privileged.no_new_privileges",return_value=False), \
             patch("openremote_agent.privileged.root_binary",side_effect=lambda x:x), \
             patch("openremote_agent.privileged.subprocess.run",side_effect=[Mock(returncode=0),Mock(returncode=0)]) as run:
            self.assertTrue(self.q.review(r["request_id"]))
            review=run.call_args_list[0].args[0]
            args=run.call_args_list[1].args[0]
            self.assertTrue(any("restart demo.service" in x for x in review))
            self.assertEqual(args,["/usr/bin/pkexec","--disable-internal-agent","/usr/bin/systemctl","--system","restart","demo.service"])
            import subprocess
            for call in run.call_args_list:
                self.assertEqual(call.kwargs["stdin"],subprocess.DEVNULL)
                self.assertEqual(call.kwargs["stdout"],subprocess.DEVNULL)
            self.assertFalse(self.q.review(r["request_id"]))
        self.assertEqual(self.q.status(r["request_id"])["state"],"completed")
    def test_denial_and_tamper(self):
        r=self.q.request(self.cfg,"diagnostic","",launch=False)
        with patch("openremote_agent.privileged.no_new_privileges",return_value=False), \
             patch("openremote_agent.privileged.root_binary",side_effect=lambda x:x), \
             patch("openremote_agent.privileged.subprocess.run",side_effect=[Mock(returncode=0),Mock(returncode=126)]):
            self.assertFalse(self.q.review(r["request_id"]))
        self.assertEqual(self.q.status(r["request_id"])["state"],"denied_or_cancelled")
        r=self.q.request(self.cfg,"diagnostic","",launch=False)
        import json
        p=self.q.path(r["request_id"])
        data=json.loads(p.read_text());data["argv"]=["/usr/bin/bash"];p.write_text(json.dumps(data))
        with patch("openremote_agent.privileged.subprocess.run") as run:
            self.assertFalse(self.q.review(r["request_id"]))
            run.assert_not_called()
        self.assertEqual(self.q.status(r["request_id"])["state"],"failed")
    def test_agent_defaults_and_capabilities(self):
        a=Agent(Config("viewer",self.base/"v",self.base/"vs",role="viewer"))
        try:
            cap=a.capabilities()
            self.assertFalse(cap["features"]["privileged"])
            self.assertEqual(cap["tunnel_reference"]["request_deadline_seconds"],120)
            self.assertLess(cap["agent_budgets"]["direct_command_seconds"],120)
            with self.assertRaises(PermissionError):
                a.privileged_request("diagnostic")
        finally:a.close()
        a=Agent(Config("admin",self.base/"a",self.base/"as",role="admin"))
        try:
            with self.assertRaises(PermissionError):
                a.privileged_request("diagnostic")
        finally:a.close()

class PrivilegedInterlockTests(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_interlocked(self):
        from openremote_agent.router import Router
        from openremote_agent.resources import shared_lease
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            a=Agent(Config("test",base/"sandbox",base/"state",role="admin",desktop_enabled=True))
            try:
                with patch.object(a.desktop,"screenshot") as shot, shared_lease("privileged-operation"):
                    with self.assertRaises(PermissionError):
                        await Router(a).call("desktop_screenshot",{})
                    shot.assert_not_called()
            finally:a.close()
