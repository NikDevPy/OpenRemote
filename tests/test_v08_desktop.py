from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from openremote_agent.config import Config
from openremote_agent.engine import Agent
from openremote_agent.desktop import DesktopPortal
from openremote_agent.desktop_ipc import DesktopClient

class DesktopExtensionsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
    def tearDown(self):
        self.temp.cleanup()
    def agent(self,**flags):
        return Agent(Config("test",self.base/"sandbox",self.base/"state",
                           role="admin",desktop_enabled=True,**flags))
    def test_profile_sockets(self):
        self.assertNotEqual(DesktopClient(self.base/"a").sock, DesktopClient(self.base/"b").sock)
        self.assertEqual(DesktopClient(self.base/"a").sock, DesktopClient(self.base/"a").sock)
    def test_clipboard_owner_and_portal_consent(self):
        a=self.agent(desktop_input_enabled=True)
        try:
            with patch.object(a.desktop,"connect") as m:
                with self.assertRaises(PermissionError):a.desktop_connect(clipboard=True)
                m.assert_not_called()
            with patch.object(a.desktop,"clipboard_read") as m:
                with self.assertRaises(PermissionError):a.desktop_clipboard_read()
                m.assert_not_called()
        finally:a.close()
        p=DesktopPortal()
        for f,args in [(p.clipboard_read,()),(p.clipboard_write,("text",)),(p.window_action,("close",))]:
            with self.assertRaises(PermissionError):f(*args)
        self.assertFalse(p.status()["clipboard_granted"])
    def test_explicit_clipboard_and_window_request(self):
        a=self.agent(desktop_input_enabled=True,desktop_clipboard_enabled=True)
        try:
            with patch.object(a.desktop,"connect",return_value={"connected":True,"clipboard_granted":True,"source":"window"}) as m:
                result=a.desktop_connect(clipboard=True,source="window")
                self.assertTrue(result["clipboard_granted"])
                m.assert_called_once_with(True,clipboard=True,source="window")
            with patch.object(a.desktop,"clipboard_write",return_value={"written":4}) as m:
                self.assertEqual(a.desktop_clipboard_write("test")["written"],4)
                m.assert_called_once_with("test")
            with patch.object(a.desktop,"window_action",return_value={"action":"cycle","sent":True}) as m:
                self.assertTrue(a.desktop_window_action("cycle")["sent"])
                m.assert_called_once_with("cycle")
        finally:a.close()
    def test_portal_clipboard_limits_and_window_shortcut(self):
        import time
        p=DesktopPortal()
        p.session="/test"
        p.stream=1
        p.last_use=time.monotonic()
        p.clipboard_granted=True
        p.input_granted=True
        dbus=Mock()
        dbus.ObjectPath.side_effect=lambda x:x
        dbus.Dictionary.side_effect=lambda x,**kw:x
        dbus.Array.side_effect=lambda x,**kw:x
        dbus.Int32.side_effect=lambda x:x
        dbus.UInt32.side_effect=lambda x:x
        p.clipboard=Mock()
        p.remote=Mock()
        with patch("openremote_agent.desktop._system_dbus_gi",return_value=(dbus,Mock())):
            self.assertEqual(p.clipboard_write("test")["written"],4)
            self.assertEqual(p.clipboard_read()["text"],"test")
            with self.assertRaises(ValueError):p.clipboard_write("x"*4097)
            with self.assertRaises(ValueError):p.window_action("unsupported")
            with patch.object(p,"_keysym") as key:
                self.assertTrue(p.window_action("cycle")["sent"])
                key.assert_called_once_with(0xff09)
                self.assertEqual(p.remote.NotifyKeyboardKeysym.call_count,2)
            p.input_granted=False
            with self.assertRaises(PermissionError):p.clipboard_write("no")
            p.clipboard_granted=False
            with self.assertRaises(PermissionError):p.clipboard_read()

    def test_portal_clipboard_fd_read_and_transfer(self):
        import os
        import time
        p=DesktopPortal()
        p.session="/test"
        p.stream=1
        p.last_use=time.monotonic()
        p.clipboard_granted=True
        p.input_granted=True
        p.clipboard_mimes=["text/plain"]
        p.clipboard=Mock()
        p.bus=Mock()
        dbus=Mock()
        dbus.ObjectPath.side_effect=lambda x:x
        dbus.Dictionary.side_effect=lambda x,**kw:x
        r,w=os.pipe()
        os.write(w,b"external text")
        os.close(w)
        p.clipboard.SelectionRead.return_value.take.return_value=r
        with patch("openremote_agent.desktop._system_dbus_gi",return_value=(dbus,Mock())), patch.object(p,"pump_events"):
            self.assertEqual(p.clipboard_read()["text"],"external text")
            p._watch_clipboard()
            callbacks={c.kwargs["signal_name"]:c.args[0] for c in p.bus.add_signal_receiver.call_args_list}
            p.clipboard_payload=b"outgoing"
            r,w=os.pipe()
            p.clipboard.SelectionWrite.return_value.take.return_value=w
            try:
                callbacks["SelectionTransfer"]("/test","text/plain",123)
                self.assertEqual(os.read(r,100),b"outgoing")
                p.clipboard.SelectionWriteDone.assert_called_with("/test",123,True,timeout=3)
            finally:os.close(r)
            callbacks["SelectionOwnerChanged"]("/other",{"mime_types":["text/plain"]})
            self.assertEqual(p.clipboard_payload,b"outgoing")
            callbacks["SelectionOwnerChanged"]("/test",{"mime_types":["text/plain"],"session_is_owner":False})
            self.assertIsNone(p.clipboard_payload)
