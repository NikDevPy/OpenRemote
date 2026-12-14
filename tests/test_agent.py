import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from openremote_agent.config import Config, CommandSpec, load_config
from openremote_agent.engine import Agent


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "sandbox"
        self.state = base / "state"
        self.config = Config(
            device_id="terra", root=self.root, state=self.state,
            role="operator", commands={"python-version": CommandSpec(("/usr/bin/python3", "--version"), 3)}
        )
        self.agent = Agent(self.config)

    def tearDown(self):
        self.agent.close()
        self.tmp.cleanup()

    async def test_roles_and_devices(self):
        self.assertEqual(self.agent.system_info()["device_id"], "terra")
        self.assertEqual(self.agent.list_devices()["devices"][0]["status"], "online")
        with self.assertRaises(ValueError):
            self.agent.system_info("rock")
        with self.assertRaises(PermissionError):
            self.agent.audit_tail()
        viewer = Agent(Config("viewer1", self.root, self.state, "viewer"))
        try:
            with self.assertRaises(PermissionError):
                viewer.write_text("denied.txt", "not allowed")
            with self.assertRaises(PermissionError):
                await viewer.execute_command("python-version")
        finally:
            viewer.close()

    async def test_files_and_no_overwrite(self):
        self.assertTrue(self.agent.write_text("hello.txt", "Привет")["created"])
        self.assertEqual(self.agent.read_text("hello.txt")["content"], "Привет")
        self.assertEqual(self.agent.list_files()["entries"][0]["type"], "file")
        with self.assertRaises(ValueError):
            self.agent.write_text("hello.txt", "overwrite")
        with self.assertRaises(ValueError):
            self.agent.write_text("large.txt", "a" * 65537)
        self.assertEqual((self.root / "hello.txt").read_text(), "Привет")

    async def test_paths_symlinks_and_special_files(self):
        (self.root / "escape").symlink_to(self.tmp.name, target_is_directory=True)
        (self.root / "external").symlink_to(Path(self.tmp.name) / "outside")
        for path in ("../etc/passwd", "/etc/passwd", "escape/item", "external",
                     "a/../../etc/passwd", "a\\b"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.agent.read_text(path)
        with self.assertRaises(ValueError):
            self.agent.write_text("external", "x")
        self.assertFalse((Path(self.tmp.name) / "outside").exists())
        with self.assertRaises(ValueError):
            self.agent.read_text(".")
        os.mkfifo(self.root / "pipe")
        with self.assertRaises(ValueError):
            self.agent.read_text("pipe")

    async def test_allowlist_and_audit(self):
        with self.assertRaises(ValueError):
            await self.agent.execute_command("sh")
        result = await self.agent.execute_command("python-version")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("Python", result["stdout"])
        self.assertEqual(self.agent.audit.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 2)
        self.assertEqual(self.agent.audit.db.execute(
            "SELECT COUNT(*) FROM audit WHERE result='denied'").fetchone()[0], 1)
        self.assertFalse((self.root / "unwanted.txt").exists())

    async def test_admin_audit_persistence(self):
        self.agent.write_text("audit.txt", "top secret")
        self.agent.close()
        self.agent = Agent(Config("terra", self.root, self.state, "admin"))
        tail = self.agent.audit_tail()
        self.assertTrue(any(x["tool"] == "write_text" for x in tail["entries"]))
        self.assertNotIn("top secret", str(tail))
        self.assertNotIn("audit.txt", str(tail))

    async def test_config_validation(self):
        with self.assertRaises(ValueError):
            Config("terra", self.root, self.root / "state")
        with self.assertRaises(ValueError):
            Config("a/b", self.root, self.state)
        with self.assertRaises(ValueError):
            CommandSpec(("sh", "-c", "date"))
        cfg = Path(self.tmp.name) / "cfg.json"
        cfg.write_text(json.dumps({
            "device_id": "terra", "root": str(self.root), "state": str(self.state),
            "role": "viewer", "commands": {}
        }))
        os.chmod(cfg, 0o600)
        self.assertEqual(load_config(cfg).role, "viewer")
        os.chmod(cfg, 0o666)
        with self.assertRaises(ValueError):
            load_config(cfg)

    async def test_desktop_disabled_by_default(self):
        self.agent.close()
        self.agent = Agent(Config("terra", self.root, self.state, "admin"))
        state = self.agent.desktop_status()
        self.assertFalse(state["desktop_enabled"])
        self.assertFalse(state["connected"])
        with self.assertRaises(PermissionError):
            self.agent.desktop_connect()
        with self.assertRaises(PermissionError):
            self.agent.desktop_screenshot()
        with self.assertRaises(PermissionError):
            self.agent.desktop_click(1, 1)
        self.assertTrue(self.agent.desktop_disconnect()["disconnected"])

    async def test_desktop_config_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            Config("terra", self.root, self.state, "admin",
                   desktop_input_enabled=True)
        with self.assertRaises(ValueError):
            Config("terra", self.root, self.state, "admin",
                   desktop_enabled="true")
        self.agent.close()
        self.agent = Agent(Config("terra", self.root, self.state, "admin",
                                  desktop_enabled=True, desktop_input_enabled=False))
        self.assertTrue(self.agent.desktop_status()["desktop_enabled"])
        with self.assertRaises(PermissionError):
            self.agent.desktop_click(10, 10)

    async def test_stdio_mcp_roundtrip(self):
        cfg = Path(self.tmp.name) / "stdio.json"
        cfg.write_text(json.dumps({
            "device_id": "terra", "root": str(self.root), "state": str(self.state),
            "role": "operator", "commands": {
                "python-version": {"argv": ["/usr/bin/python3", "--version"]}
            }
        }))
        os.chmod(cfg, 0o600)
        params = StdioServerParameters(command=os.sys.executable, args=[
            "-m", "openremote_agent.server", "--config", str(cfg)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                self.assertEqual(set(tools), {
                    "system_info", "probe_device", "list_devices", "list_workspaces",
                    "cpu_inventory", "disk_inventory", "disk_health", "thermal_metrics",
                    "memory_inventory", "list_commands", "tunnel_metrics", "privileged_diagnostics",
                    "list_files", "read_text", "write_text", "replace_text",
                    "search_files", "host_metrics", "git_inspect", "service_status",
                    "copy_file", "batch_query",
                    "capabilities", "privileged_request", "privileged_status", "privileged_list", "privileged_cancel",
                    "file_stat", "tree_change", "process_list", "journal_tail", "journal_follow",
                    "docker_control", "docker_diagnostics", "serial_start", "debug_profiles",
                    "debug_start", "copy_file_start", "terminal_write_bytes",
                    "desktop_clipboard_read", "desktop_clipboard_write", "desktop_window_action",
                    "archive_list", "archive_create", "archive_extract",
                    "batch_read", "batch_edit", "make_directory", "git_change", "service_control",
                    "network_inventory", "gpu_metrics",
                    "hardware_inventory", "terminal_start", "terminal_list", "terminal_status",
                    "terminal_read", "terminal_write", "terminal_resize", "terminal_close", "terminal_purge",
                    "execute_command", "run_argv", "preview_command", "audit_tail",
                    "start_job", "job_status", "list_jobs", "job_output", "job_snapshot",
                    "task_checkpoint", "task_resume", "list_tasks", "cancel_job", "purge_job",
                    "binary_file_info", "read_binary_chunk", "begin_upload",
                    "upload_chunk", "upload_status", "finish_upload", "cancel_upload",
                    "desktop_status", "desktop_connect", "desktop_screenshot",
                    "desktop_click", "desktop_move", "desktop_drag", "desktop_scroll",
                    "desktop_key", "desktop_type_text", "desktop_disconnect"
                })
                self.assertFalse(tools["execute_command"].annotations.readOnlyHint)
                self.assertTrue(tools["execute_command"].annotations.destructiveHint)
                self.assertTrue(tools["preview_command"].annotations.readOnlyHint)
                self.assertTrue(tools["read_text"].annotations.readOnlyHint)
                self.assertTrue(tools["job_snapshot"].annotations.readOnlyHint)
                self.assertFalse(tools["task_checkpoint"].annotations.readOnlyHint)
                result = await session.call_tool("write_text", {
                    "path": "roundtrip.txt", "content": "works"
                })
                self.assertFalse(result.isError)
                result = await session.call_tool("read_text", {"path": "roundtrip.txt"})
                self.assertFalse(result.isError, str(result.content))
                self.assertIn("works", str(result.content))
                found = await session.call_tool("search_files", {"query": "works"})
                self.assertFalse(found.isError, str(found.content))
                self.assertEqual(found.structuredContent["matches"][0]["path"], "roundtrip.txt")
                metrics = await session.call_tool("host_metrics", {})
                self.assertFalse(metrics.isError)
                self.assertGreater(metrics.structuredContent["cpu_count"], 0)
                inventory = await session.call_tool("hardware_inventory", {})
                self.assertFalse(inventory.isError)
                self.assertIn("serial", inventory.structuredContent)
                batch = await session.call_tool("batch_read", {"paths": ["roundtrip.txt"]})
                self.assertFalse(batch.isError)
                self.assertEqual(batch.structuredContent["items"][0]["content"], "works")
                preview = await session.call_tool("batch_edit", {"edits": [{"path": "new.txt", "content": "ok", "expected_sha256": None}]})
                self.assertFalse(preview.isError)
                self.assertEqual(preview.structuredContent["phase"], "dry_run")
                packed = await session.call_tool("archive_create", {"path": "test.zip", "files": ["roundtrip.txt"]})
                self.assertFalse(packed.isError, str(packed.content))
                unpacked = await session.call_tool("archive_extract", {"path": "test.zip", "destination": "extracted", "dry_run": False})
                self.assertFalse(unpacked.isError, str(unpacked.content))
                self.assertEqual(unpacked.structuredContent["files_written"], 1)
                copied = await session.call_tool("copy_file", {"source_path": "roundtrip.txt", "target_path": "copied.txt"})
                self.assertFalse(copied.isError, str(copied.content))
                self.assertTrue(copied.structuredContent["completed"])
                queried = await session.call_tool("batch_query", {"queries": [{"tool": "system_info"}, {"tool": "read_text", "arguments": {"path": "copied.txt"}}]})
                self.assertFalse(queried.isError, str(queried.content))
                self.assertEqual(queried.structuredContent["items"][1]["result"]["content"], "works")
                cap = await session.call_tool("capabilities", {})
                self.assertFalse(cap.isError, str(cap.content))
                self.assertFalse(cap.structuredContent["features"]["privileged"])
                meta = await session.call_tool("file_stat", {"path": "roundtrip.txt"})
                self.assertFalse(meta.isError, str(meta.content))
                self.assertEqual(meta.structuredContent["size"], 5)
                proc = await session.call_tool("process_list", {"limit": 2})
                self.assertFalse(proc.isError)
                self.assertLessEqual(len(proc.structuredContent["processes"]), 2)
                denied_root = await session.call_tool("privileged_request", {"action": "diagnostic"})
                self.assertTrue(denied_root.isError)
                self.assertEqual(denied_root.structuredContent["error"]["code"], "PERMISSION_DENIED")
                self.assertTrue(denied_root.structuredContent["error"]["operation_id"])
                net = await session.call_tool("network_inventory", {})
                self.assertFalse(net.isError)
                self.assertIn("interfaces", net.structuredContent)
                blocked = await session.call_tool("terminal_list", {})
                self.assertTrue(blocked.isError)
                result = await session.call_tool("execute_command", {"command_id": "python-version"})
                self.assertEqual(result.structuredContent["exit_code"], 0)
                denied = await session.call_tool("execute_command", {"command_id": "not-allowed"})
                self.assertTrue(denied.isError)


if __name__ == "__main__":
    unittest.main()
