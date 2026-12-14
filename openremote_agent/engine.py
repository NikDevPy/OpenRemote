"""Проверяемые операции агента и разграничение прав."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
import platform
import signal
import time

from .audit import Audit
from .config import Config, ROLES
from .filesystem import SafeFiles
from .jobs import Jobs, JobAdmissionError
from .checkpoints import Checkpoints
from .coordination import Coordinator
from .transfers import Transfers
from .desktop_ipc import DesktopClient
from .terminals import Terminals


class Agent:
    MAX_OUTPUT = 8192

    def __init__(self, config: Config, config_path=None):
        self.config = config
        self.config_path = config_path
        self.files = SafeFiles(config.root)
        try:
            self.audit = Audit(config.state)
        except BaseException:
            self.files.close()
            raise
        self.coordinator = Coordinator(config.state)
        self.jobs = Jobs(config.state, self.coordinator)
        self.checkpoints = Checkpoints(config.state, self.coordinator)
        self.transfers = Transfers(config.state, self._file_area)
        self._executions = asyncio.Semaphore(1)
        self.desktop = DesktopClient(config.state)

    def close(self) -> None:
        # Desktop portal worker is owner-scoped and may serve another live chat.
        # It exits after 15 minutes idle or an explicit desktop_disconnect.
        self.audit.close()
        self.files.close()

    def _desktop_guard(self, operation: str, device_id: str | None,
                       *, input_required: bool = False) -> float:
        started = self._guard(operation, "admin", device_id)
        if not self.config.desktop_enabled or (
                input_required and not self.config.desktop_input_enabled):
            self.audit.record(operation, "disabled", started)
            raise PermissionError("Владелец не включил графический доступ в конфигурации")
        return started

    def desktop_status(self, device_id: str | None = None) -> dict:
        started = self._guard("desktop_status", "admin", device_id)
        result = self.desktop.status() if self.config.desktop_enabled else {
            "connected": False, "input_granted": False,
            "backend": "disabled", "native_width": 0, "native_height": 0,
            "image_width": 0, "image_height": 0,
        }
        result.setdefault("clipboard_granted", False)
        result.setdefault("source", "monitor")
        result["desktop_enabled"] = self.config.desktop_enabled
        result["desktop_input_enabled"] = self.config.desktop_input_enabled
        result["operation_id"] = self.audit.record("desktop_status", "ok", started)
        return result

    def desktop_connect(self, device_id: str | None = None, clipboard: bool = False,
                        source: str = "monitor") -> dict:
        started = self._desktop_guard("desktop_connect", device_id)
        if clipboard and not self.config.desktop_clipboard_enabled:
            raise PermissionError("Clipboard is not enabled by device owner")
        if source not in {"monitor","window"}:
            raise ValueError("Invalid portal source")
        try:
            if clipboard or source != "monitor":
                result = self.desktop.connect(self.config.desktop_input_enabled, clipboard=clipboard, source=source)
            else:
                result = self.desktop.connect(self.config.desktop_input_enabled)
        except Exception:
            self.audit.record("desktop_connect", "denied", started)
            raise
        result.setdefault("clipboard_granted", False)
        result.setdefault("source", "monitor")
        result["operation_id"] = self.audit.record("desktop_connect", "ok", started)
        return result

    def desktop_screenshot(self, max_width: int = 1280,
                           device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_screenshot", device_id)
        result = self.desktop.screenshot(max_width)
        result["operation_id"] = self.audit.record("desktop_screenshot", "ok", started)
        return result

    def desktop_click(self, x: int, y: int, button: str = "left",
                      device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_click", device_id, input_required=True)
        result = self.desktop.click(x, y, button)
        result["operation_id"] = self.audit.record("desktop_click", "ok", started)
        return result

    def desktop_move(self, x: int, y: int,
                     device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_move", device_id, input_required=True)
        result = self.desktop.move(x, y)
        result["operation_id"] = self.audit.record("desktop_move", "ok", started)
        return result

    def desktop_drag(self, x: int, y: int, to_x: int, to_y: int,
                     steps: int = 12, device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_drag", device_id, input_required=True)
        result = self.desktop.drag(x, y, to_x, to_y, steps)
        result["operation_id"] = self.audit.record("desktop_drag", "ok", started)
        return result

    def desktop_scroll(self, x: int, y: int, steps: int,
                       device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_scroll", device_id, input_required=True)
        result = self.desktop.scroll(x, y, steps)
        result["operation_id"] = self.audit.record("desktop_scroll", "ok", started)
        return result

    def desktop_key(self, name: str, device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_key", device_id, input_required=True)
        result = self.desktop.key(name)
        result["operation_id"] = self.audit.record("desktop_key", "ok", started)
        return result

    def desktop_type_text(self, text: str, device_id: str | None = None) -> dict:
        started = self._desktop_guard("desktop_type_text", device_id, input_required=True)
        result = self.desktop.type_text(text)
        result["operation_id"] = self.audit.record("desktop_type_text", "ok", started)
        return result

    def _clipboard_guard(self, op, device_id, write=False):
        started = self._desktop_guard(op,device_id,input_required=write)
        if not self.config.desktop_clipboard_enabled:
            raise PermissionError("Clipboard is not enabled by device owner")
        return started

    def desktop_clipboard_read(self, device_id: str | None = None) -> dict:
        started=self._clipboard_guard("desktop_clipboard_read",device_id)
        result=self.desktop.clipboard_read()
        result["operation_id"]=self.audit.record("desktop_clipboard_read","ok",started)
        return result

    def desktop_clipboard_write(self, text: str, device_id: str | None = None) -> dict:
        started=self._clipboard_guard("desktop_clipboard_write",device_id,write=True)
        result=self.desktop.clipboard_write(text)
        result["operation_id"]=self.audit.record("desktop_clipboard_write","ok",started)
        return result

    def desktop_window_action(self, action: str, device_id: str | None = None) -> dict:
        started=self._desktop_guard("desktop_window_action",device_id,input_required=True)
        result=self.desktop.window_action(action)
        result["operation_id"]=self.audit.record("desktop_window_action","ok",started)
        return result

    def desktop_disconnect(self, device_id: str | None = None) -> dict:
        started = self._guard("desktop_disconnect", "admin", device_id)
        result = self.desktop.disconnect()
        result["operation_id"] = self.audit.record("desktop_disconnect", "ok", started)
        return result

    def command_digest(self, command_id: str) -> str:
        """Привязать локальное разрешение к узлу, каталогу и точному argv."""
        command = self.config.commands[command_id]
        payload = {
            "device": self.config.device_id,
            "sandbox": str(self.files.root),
            "argv": list(command.argv),
            "timeout": command.timeout,
            "risk": command.risk,
        }
        normalized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(normalized.encode()).hexdigest()

    def _guard(self, operation: str, min_role: str, device_id: str | None) -> float:
        started = time.monotonic()
        if device_id is not None and device_id != self.config.device_id:
            self.audit.record(operation, "unknown_device", started)
            raise ValueError("Устройство не зарегистрировано; удалённый транспорт не подключён")
        if ROLES[self.config.role] < ROLES[min_role]:
            op_id = self.audit.record(operation, "forbidden", started)
            raise PermissionError(f"PERMISSION_DENIED: Операция требует роли {min_role} или выше; operation_id={op_id}")
        return started

    def system_info(self, device_id: str | None = None) -> dict:
        started = self._guard("system_info", "viewer", device_id)
        result = {"device_id": self.config.device_id,
                  "os": platform.system(), "machine": platform.machine(),
                  "role": self.config.role, "online": True}
        result["operation_id"] = self.audit.record("system_info", "ok", started)
        return result

    def _terminal_guard(self, op, device_id):
        started = self._guard(op, "admin", device_id)
        if not (self.config.ad_hoc_enabled and self.config.terminal_enabled):
            self.audit.record(op, "disabled", started)
            raise PermissionError("Terminal requires explicit owner terminal_enabled and ad_hoc_enabled")
        return started

    def _terminal_op(self, op, method, device_id, *args):
        started = self._terminal_guard(op, device_id)
        try:
            result = getattr(Terminals(self.config.state, self.coordinator), method)(*args)
        except (ValueError, OSError, PermissionError, TimeoutError):
            self.audit.record(op, "denied_or_failed", started)
            raise
        result["operation_id"] = self.audit.record(op, "ok", started)
        return result

    def terminal_start(self, argv: list[str], workspace: str = "sandbox",
                       rows: int = 24, cols: int = 80, timeout: int = 3600,
                       resource: str = "", device_id: str | None = None) -> dict:
        self._terminal_guard("terminal_start", device_id)
        with self._file_area(workspace, writing=True) as area:
            return self._terminal_op("terminal_start", "start", device_id,
                                     argv, area.root, rows, cols, timeout, resource)

    def terminal_list(self, device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_list", "list", device_id)

    def terminal_status(self, terminal_id: str, device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_status", "status", device_id, terminal_id)

    def terminal_read(self, terminal_id: str, offset: int = -1, limit: int = 4096,
                      device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_read", "read", device_id, terminal_id, offset, limit)

    def terminal_write(self, terminal_id: str, text: str, device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_write", "write", device_id, terminal_id, text)

    def terminal_write_bytes(self,terminal_id: str,data_base64: str,device_id: str | None=None) -> dict:
        return self._terminal_op("terminal_write_bytes","write_bytes",device_id,terminal_id,data_base64)

    def terminal_resize(self, terminal_id: str, rows: int, cols: int,
                        device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_resize", "resize", device_id, terminal_id, rows, cols)

    def terminal_close(self, terminal_id: str, device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_close", "close", device_id, terminal_id)

    def terminal_purge(self, terminal_id: str, device_id: str | None = None) -> dict:
        return self._terminal_op("terminal_purge", "purge", device_id, terminal_id)

    def hardware_inventory(self, device_id: str | None = None) -> dict:
        """Read Linux USB and serial device metadata; never open serial ports."""
        from pathlib import Path
        import stat
        started = self._guard("hardware_inventory", "viewer", device_id)
        usb = []
        root = Path("/sys/bus/usb/devices")
        for dev in sorted(root.glob("*"))[:128]:
            try:
                def attr(name):
                    return (dev/name).read_text(errors="replace").strip()[:200]
                usb.append({"device":dev.name, "vendor_id":attr("idVendor"),
                            "product_id":attr("idProduct"),
                            "manufacturer":attr("manufacturer") if (dev/"manufacturer").is_file() else "",
                            "product":attr("product") if (dev/"product").is_file() else ""})
            except OSError:
                continue
        ports = []
        for pattern in ("ttyUSB*", "ttyACM*", "ttyS*", "ttyAMA*", "ttyTHS*", "serial/by-id/*", "serial/by-path/*"):
            for port in sorted(Path("/dev").glob(pattern))[:128]:
                try:
                    if not stat.S_ISCHR(port.stat().st_mode):
                        continue
                    ports.append({"path":str(port), "target":str(port.resolve()),
                                  "resource":f"serial:{os.major(port.stat().st_rdev)}:{os.minor(port.stat().st_rdev)}",
                                  "readable":os.access(port,os.R_OK), "writable":os.access(port,os.W_OK)})
                except OSError:
                    continue
        return {"usb":usb,"serial":ports[:256],"operation_id":self.audit.record("hardware_inventory","ok",started)}

    def _privileged_queue(self,op,device_id):
        from .privileged import PrivilegedQueue
        started=self._guard(op,"admin",device_id)
        if not self.config.privileged_enabled:
            raise PermissionError("Privileged operations disabled by device owner")
        return PrivilegedQueue(self.config.state),started

    def privileged_request(self, action: str, target: str = "", device_id: str | None = None) -> dict:
        q,started=self._privileged_queue("privileged_request",device_id)
        result=q.request(self.config,action,target)
        result["operation_id"]=self.audit.record("privileged_request","queued",started)
        return result

    def privileged_list(self, device_id: str | None = None) -> dict:
        q,started=self._privileged_queue("privileged_list",device_id)
        result=q.list()
        result["operation_id"]=self.audit.record("privileged_list","ok",started)
        return result

    def privileged_status(self, request_id: str, device_id: str | None = None) -> dict:
        q,started=self._privileged_queue("privileged_status",device_id)
        result=q.status(request_id)
        result["operation_id"]=self.audit.record("privileged_status","ok",started)
        return result

    def privileged_cancel(self, request_id: str, device_id: str | None = None) -> dict:
        q,started=self._privileged_queue("privileged_cancel",device_id)
        result=q.cancel(request_id)
        result["operation_id"]=self.audit.record("privileged_cancel","ok",started)
        return result

    def capabilities(self, device_id: str | None = None) -> dict:
        started=self._guard("capabilities","viewer",device_id)
        c=self.config
        return {"device_id":c.device_id,"role":c.role,"version":"0.8.1",
                "features":{"ad_hoc":c.ad_hoc_enabled,"desktop":c.desktop_enabled,
                    "desktop_input":c.desktop_input_enabled,"clipboard":c.desktop_clipboard_enabled,
                    "terminal":c.terminal_enabled,"git_write":c.git_write_enabled,
                    "privileged":c.privileged_enabled,
                    "user_service_control":bool(c.user_service_units),
                    "serial":bool(c.serial_ports) and c.terminal_enabled,
                    "journal":bool(c.journal_units),"docker":c.docker_enabled,
                    "debugger":bool(c.debug_commands) and c.terminal_enabled,
                    "background_copy":self.config_path is not None and c.ad_hoc_enabled and c.role=="admin"},
                "tunnel_reference":{"checked_date":"2026-12-14","request_deadline_seconds":120,
                    "serialized_envelope_bytes":10485760,"requests_per_minute":600,
                    "pending_queue":1000,"source":"https://developers.openai.com/api/docs/guides/secure-mcp-tunnels"},
                "agent_budgets":{"direct_command_seconds":60,"copy_seconds":55,
                    "batch_seconds":45,"binary_chunk_bytes":131072,
                    "copy_bytes":4194304,"resumable_file_bytes":1073741824,
                    "background_copy_bytes":1073741824,"tree_copy_bytes":67108864,
                    "job_max_seconds":21600,"privileged_review_seconds":300,
                    "recommended_status_poll_seconds":2},
                "operation_id":self.audit.record("capabilities","ok",started)}

    def file_stat(self,path: str,workspace: str="sandbox",device_id: str | None=None) -> dict:
        from .tree_ops import file_stat
        started=self._guard("file_stat","viewer",device_id)
        with self._file_area(workspace) as area:result=file_stat(area,path)
        result["operation_id"]=self.audit.record("file_stat","ok",started)
        return result

    def tree_change(self,source: str,target: str,action: str,dry_run: bool=True,
                    workspace: str="sandbox",device_id: str | None=None) -> dict:
        from .tree_ops import tree_operation
        from contextlib import ExitStack
        started=self._guard("tree_change","operator",device_id)
        with self._file_area(workspace,writing=True) as area, ExitStack() as stack:
            for path in sorted({"/".join(area.parts(source)),"/".join(area.parts(target))}):
                stack.enter_context(self.coordinator.file(str(area.root),path))
            result=tree_operation(area,source,target,action,dry_run)
        result["operation_id"]=self.audit.record("tree_change",result["phase"],started)
        return result

    def copy_file_start(self,source_path: str,target_path: str,
                        source_device: str | None=None,target_device: str | None=None,
                        source_workspace: str="sandbox",target_workspace: str="sandbox",
                        expected_existing_sha256: str | None=None,timeout: int=3600,
                        idempotency_key: str | None=None) -> dict:
        import sys,json,re
        from pathlib import Path
        started=self._guard("copy_file_start","admin",None)
        if not self.config.ad_hoc_enabled or self.config_path is None:
            raise PermissionError("Background copy requires admin/ad-hoc and a file-backed profile")
        if type(timeout) is not int or not 30<=timeout<=21600:
            raise ValueError("Invalid copy deadline")
        for dev in (source_device,target_device):
            if dev is not None and dev!=self.config.device_id and dev not in self.config.peers:
                raise ValueError("Unknown registered device")
        for ws in (source_workspace,target_workspace):
            if not isinstance(ws,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}",ws):
                raise ValueError("Invalid workspace")
        if expected_existing_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}",expected_existing_sha256):
            raise ValueError("Invalid expected SHA-256")
        source_path="/".join(SafeFiles.parts(source_path))
        target_path="/".join(SafeFiles.parts(target_path))
        if (source_device or self.config.device_id,source_workspace,source_path)==(target_device or self.config.device_id,target_workspace,target_path):
            raise ValueError("Source equals target")
        request={"source_path":source_path,"target_path":target_path,"source_device":source_device,
            "target_device":target_device,"source_workspace":source_workspace,"target_workspace":target_workspace,
            "expected_existing_sha256":expected_existing_sha256,"deadline":timeout-5}
        result=self.jobs.start([sys.executable,str(Path(__file__).with_name("copy_worker.py")),
            str(Path(self.config_path).absolute()),json.dumps(request,ensure_ascii=False)],
            str(self.config.root),timeout_seconds=timeout,task_label="background-file-copy",
            idempotency_key=idempotency_key)
        result["operation_id"]=self.audit.record("copy_file_start","ok",started)
        return result

    def process_list(self,limit: int=50,sort: str="rss",device_id: str | None=None) -> dict:
        from .process_ops import process_list
        started=self._guard("process_list","viewer",device_id)
        result=process_list(limit,sort)
        result["operation_id"]=self.audit.record("process_list","ok",started)
        return result

    async def journal_tail(self,unit: str,lines: int=30,user: bool=True,
                           workspace: str="sandbox",device_id: str | None=None) -> dict:
        self._guard("journal_tail","admin",device_id)
        if not self.config.ad_hoc_enabled or unit not in self.config.journal_units:
            raise PermissionError("Journal unit not explicitly approved")
        if not 1<=lines<=100:raise ValueError("Invalid journal line limit")
        argv=["/usr/bin/journalctl","--no-pager","--output=short-iso","--lines="+str(lines)]
        argv+=["--user","--unit="+unit] if user else ["--unit="+unit]
        return await self.run_argv(argv,workspace=workspace,timeout=10,device_id=device_id)

    def journal_follow(self,unit: str,user: bool=True,timeout: int=300,
                       workspace: str="sandbox",device_id: str | None=None) -> dict:
        self._guard("journal_follow","admin",device_id)
        if not self.config.ad_hoc_enabled or unit not in self.config.journal_units:
            raise PermissionError("Journal unit not explicitly approved")
        if type(timeout) is not int or not 10<=timeout<=3600:
            raise ValueError("Journal follow timeout must be 10–3600 seconds")
        argv=["/usr/bin/journalctl","--no-pager","--output=short-iso","--lines=0","--follow"]
        argv+=["--user","--unit="+unit] if user else ["--unit="+unit]
        return self.start_job(argv,workspace=workspace,timeout_seconds=timeout,
                              task_label="journal-follow",device_id=device_id)

    async def docker_diagnostics(self,action: str,container: str="",lines: int=30,
                                  workspace: str="sandbox",device_id: str | None=None) -> dict:
        self._guard("docker_diagnostics","admin",device_id)
        if not self.config.docker_enabled or not self.config.ad_hoc_enabled:
            raise PermissionError("Docker requires explicit owner opt-in")
        if action in {"list","status"}:
            return await self.docker_control(action,container,workspace,device_id)
        if container not in self.config.docker_containers:
            raise PermissionError("Container not approved")
        from pathlib import Path
        rootless=Path(f"/run/user/{os.getuid()}/docker.sock")
        endpoint=str(rootless) if rootless.is_socket() else "/var/run/docker.sock"
        argv=["/usr/bin/docker","--host","unix://"+endpoint]
        if action=="logs" and 1<=lines<=100:
            argv+=["logs","--tail",str(lines),"--timestamps","--",container]
        elif action=="stats":
            argv+=["stats","--no-stream","--format","{{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.NetIO}}","--",container]
        else:raise ValueError("Unknown Docker diagnostic or invalid line limit")
        return await self.run_argv(argv,workspace=workspace,timeout=15,device_id=device_id)

    async def docker_control(self,action: str,container: str="",workspace: str="sandbox",
                              device_id: str | None=None) -> dict:
        self._guard("docker_control","admin",device_id)
        if not self.config.docker_enabled or not self.config.ad_hoc_enabled:
            raise PermissionError("Docker requires explicit owner opt-in")
        from pathlib import Path
        rootless=Path(f"/run/user/{os.getuid()}/docker.sock")
        endpoint=str(rootless) if rootless.is_socket() else "/var/run/docker.sock"
        argv=["/usr/bin/docker","--host","unix://"+endpoint]
        if action=="list" and not container:
            argv+=["ps","-a","--format","{{.Names}}\t{{.Image}}\t{{.Status}}"]
        elif action in {"start","stop","restart","status"} and container in self.config.docker_containers:
            argv+=(["inspect","--type","container","--format","{{.State.Status}}","--",container] if action=="status"
                   else [action,"--",container])
        else:raise ValueError("Unknown or unapproved Docker operation")
        from .resources import shared_lease
        with shared_lease("docker:"+ (container or "inventory")):
            return await self.run_argv(argv,workspace=workspace,timeout=45,device_id=device_id)

    def serial_start(self,port: str,baud: int=115200,timeout: int=3600,
                     workspace: str="sandbox",device_id: str | None=None) -> dict:
        import sys
        from pathlib import Path
        from .resources import normalize_resource
        from .serial_bridge import BAUDS
        self._guard("serial_start","admin",device_id)
        if port not in self.config.serial_ports or baud not in BAUDS:
            raise PermissionError("Serial port not approved or baud unsupported")
        resource=normalize_resource("serial:"+port)
        resolved=str(Path(port).resolve(strict=True))
        import re
        if not re.fullmatch(r"/dev/tty(?:USB|ACM|S|AMA|THS)[0-9]+",resolved):
            raise PermissionError("Serial alias must resolve to a supported tty")
        return self.terminal_start([sys.executable,str(Path(__file__).with_name("serial_bridge.py")),
                                    resolved,str(baud)],workspace=workspace,timeout=timeout,
                                    resource=resource,device_id=device_id)

    def debug_profiles(self,device_id: str | None=None) -> dict:
        started=self._guard("debug_profiles","admin",device_id)
        return {"profiles":[{"name":n,"summary":self.config.commands[n].summary}
                for n in self.config.debug_commands],
                "operation_id":self.audit.record("debug_profiles","ok",started)}

    def debug_start(self,profile: str,timeout: int=3600,workspace: str="sandbox",
                    device_id: str | None=None) -> dict:
        self._guard("debug_start","admin",device_id)
        if profile not in self.config.debug_commands:
            raise PermissionError("Debug profile not approved by owner")
        return self.terminal_start(list(self.config.commands[profile].argv),workspace=workspace,
            timeout=timeout,resource="hardware-debug",device_id=device_id)

    def cpu_inventory(self, device_id: str | None = None) -> dict:
        started=self._guard("cpu_inventory","viewer",device_id)
        from .extra_diagnostics import cpu_inventory
        data=cpu_inventory()
        return {"data":data,"operation_id":self.audit.record("cpu_inventory","ok",started)}

    def disk_inventory(self, device_id: str | None = None) -> dict:
        started=self._guard("disk_inventory","viewer",device_id)
        from .extra_diagnostics import disk_inventory
        data=disk_inventory()
        return {"data":data,"operation_id":self.audit.record("disk_inventory","ok",started)}

    def disk_health(self, device: str, device_id: str | None = None) -> dict:
        started=self._guard("disk_health","viewer",device_id)
        from .extra_diagnostics import disk_health
        data=disk_health(device)
        return {"data":data,"operation_id":self.audit.record("disk_health","ok",started)}

    def thermal_metrics(self, device_id: str | None = None) -> dict:
        started=self._guard("thermal_metrics","viewer",device_id)
        from .extra_diagnostics import thermal_metrics
        data=thermal_metrics()
        return {"data":data,"operation_id":self.audit.record("thermal_metrics","ok",started)}

    def memory_inventory(self, device_id: str | None = None) -> dict:
        started=self._guard("memory_inventory","viewer",device_id)
        from .extra_diagnostics import memory_inventory
        data=memory_inventory()
        return {"data":data,"operation_id":self.audit.record("memory_inventory","ok",started)}

    def list_commands(self, device_id: str | None = None) -> dict:
        started=self._guard("list_commands","viewer",device_id)
        data={"commands":[{"name":n,"summary":c.summary,"risk":c.risk} for n,c in sorted(self.config.commands.items())][:64]}
        return {"data":data,"operation_id":self.audit.record("list_commands","ok",started)}

    def tunnel_metrics(self, device_id: str | None = None) -> dict:
        started=self._guard("tunnel_metrics","viewer",device_id)
        records=self.audit.tail(100)
        times=[r["duration_ms"] for r in records]
        data={"scope":"agent audit only; not hosted RTT or quota", "samples":len(records), "mean_agent_ms":round(sum(times)/len(times),2) if times else None,"outcomes":{k:sum(r["result"]==k for r in records) for k in sorted({r["result"] for r in records})}}
        return {"data":data,"operation_id":self.audit.record("tunnel_metrics","ok",started)}

    def privileged_diagnostics(self, device_id: str | None = None) -> dict:
        started=self._guard("privileged_diagnostics","viewer",device_id)
        from .extra_diagnostics import privileged_diagnostics
        data=privileged_diagnostics(self.config)
        return {"data":data,"operation_id":self.audit.record("privileged_diagnostics","ok",started)}

    def network_inventory(self, device_id: str | None = None) -> dict:
        from .diagnostics import network_inventory
        started = self._guard("network_inventory", "viewer", device_id)
        result = network_inventory()
        result["operation_id"] = self.audit.record("network_inventory", "ok", started)
        return result

    def gpu_metrics(self, device_id: str | None = None) -> dict:
        from .diagnostics import gpu_metrics
        started = self._guard("gpu_metrics", "viewer", device_id)
        result = gpu_metrics()
        result["operation_id"] = self.audit.record("gpu_metrics", "ok", started)
        return result

    def host_metrics(self, workspace: str = "sandbox", device_id: str | None = None) -> dict:
        """Small, read-only host snapshot; no process arguments or environment."""
        import shutil
        started = self._guard("host_metrics", "viewer", device_id)
        with self._file_area(workspace) as area:
            disk = shutil.disk_usage(area.root)
        memory = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                key, _, value = line.partition(":")
                if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                    memory[key] = int(value.split()[0]) * 1024
        with open("/proc/uptime", encoding="ascii") as f:
            uptime = float(f.read().split()[0])
        return {"device_id": self.config.device_id, "cpu_count": os.cpu_count(),
                "load_avg": list(os.getloadavg()), "uptime_seconds": uptime,
                "memory_bytes": memory, "disk_bytes": {"total": disk.total, "used": disk.used, "free": disk.free},
                "operation_id": self.audit.record("host_metrics", "ok", started)}

    def _git_path(self, path: str, workspace: str, writing: bool = False):
        try:
            with self._file_area(workspace, writing=writing) as area:
                fd = area._directory_fd(path)
                os.close(fd)
                root = area.root if path == "." else area.root.joinpath(*area.parts(path))
                return root
        except (ValueError, OSError, PermissionError):
            raise ValueError("Git path outside approved workspace or unavailable") from None

    async def git_change(self, action: str, path: str = ".", files: list[str] | None = None,
                         message: str = "", branch: str = "", workspace: str = "sandbox",
                         device_id: str | None = None) -> dict:
        """Local Git writes, explicitly enabled by the owner; never force or push."""
        import re
        self._guard("git_change", "admin", device_id)
        if not (self.config.ad_hoc_enabled and self.config.git_write_enabled):
            raise PermissionError("git_write_enabled and ad_hoc_enabled are required")
        root = self._git_path(path, workspace, writing=True)
        probe = await self.run_argv(["/usr/bin/git", "-C", str(root), "rev-parse", "--show-toplevel"],
                                    workspace=workspace, timeout=5, device_id=device_id)
        if probe["exit_code"] != 0 or os.path.realpath(probe["stdout"].strip()) != str(root.resolve()):
            raise ValueError("Git writes require the repository root within the approved workspace")
        args = ["/usr/bin/git", "--no-pager", "--literal-pathspecs", "-c",
                "core.fsmonitor=false", "-C", str(root)]
        if action == "stage":
            if not files or len(files) > 24 or message or branch:
                raise ValueError("stage requires 1–24 explicit paths")
            paths = ["/".join(SafeFiles.parts(f)) for f in files]
            # Require existing parent directories without symlink traversal.
            with self._file_area(workspace, writing=True) as area:
                for item in paths:
                    relative = item if path == "." else "/".join(SafeFiles.parts(path))+"/"+item
                    fd = area.parent_fd(area.parts(relative))
                    os.close(fd)
            args += ["add", "--", *paths]
        elif action == "commit":
            if not message.strip() or len(message.encode()) > 1024 or "\x00" in message or files or branch:
                raise ValueError("commit requires a bounded nonempty message")
            args += ["commit", "-m", message]
        elif action in {"branch_create", "switch"}:
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,100}", branch)
                    or branch in {"HEAD","@"} or files or message):
                raise ValueError("Invalid branch")
            args += ["branch", branch] if action == "branch_create" else ["switch", "--no-guess", branch]
        else:
            raise ValueError("Unknown Git action")
        # Git's own locks remain authoritative; named lease prevents cooperating
        # operations in the same repository root across account profiles.
        import hashlib
        from .resources import shared_lease
        resource = "git:" + hashlib.sha256(os.fsencode(root.resolve())).hexdigest()
        with shared_lease(resource):
            return await self.run_argv(args, workspace=workspace, timeout=30, device_id=device_id)

    async def git_inspect(self, path: str = ".", mode: str = "status", workspace: str = "sandbox",
                          device_id: str | None = None) -> dict:
        """Fixed Git diagnostics, retaining admin/ad-hoc command policy."""
        self._guard("git_inspect", "admin", device_id)
        if not self.config.ad_hoc_enabled:
            raise PermissionError("ad_hoc_enabled is required")
        choices = {
            "status": ["status", "--short", "--branch", "--untracked-files=normal"],
            "diff": ["diff", "--no-ext-diff", "--no-textconv", "--stat"],
            "staged": ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--stat"],
            "diff_patch": ["diff", "--no-ext-diff", "--no-textconv", "--"],
            "staged_patch": ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--"],
            "head": ["rev-parse", "--verify", "HEAD"],
            "log": ["log", "-n", "20", "--oneline", "--no-decorate"],
            "branches": ["branch", "--no-color", "--list"],
        }
        if mode not in choices:
            raise ValueError("Unknown Git mode")
        try:
            with self._file_area(workspace) as area:
                fd = area._directory_fd(path)
                os.close(fd)
                root = area.root if path == "." else area.root.joinpath(*area.parts(path))
        except (ValueError, OSError, PermissionError):
            raise ValueError("Git path outside approved workspace or unavailable") from None
        return await self.run_argv(
            ["/usr/bin/git", "--no-pager", "--no-optional-locks",
             "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
             "-C", str(root), *choices[mode]], workspace=workspace, timeout=15, device_id=device_id)

    async def service_status(self, unit: str, user: bool = True, workspace: str = "sandbox",
                             device_id: str | None = None) -> dict:
        """Read fixed systemd properties, no logs or environment."""
        import re
        self._guard("service_status", "admin", device_id)
        if not self.config.ad_hoc_enabled:
            raise PermissionError("ad_hoc_enabled is required")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,150}\.(?:service|timer|socket|target)", unit):
            raise ValueError("Invalid systemd unit")
        argv = ["/usr/bin/systemctl"]
        if user:
            runtime = "/run/user/" + str(os.getuid())
            argv = ["/usr/bin/env", "XDG_RUNTIME_DIR=" + runtime,
                    "DBUS_SESSION_BUS_ADDRESS=unix:path=" + runtime + "/bus",
                    "/usr/bin/systemctl", "--user"]
        argv += ["show", "--no-pager", "--property=Id,LoadState,ActiveState,SubState,MainPID,Result", unit]
        return await self.run_argv(argv, workspace=workspace, timeout=10, device_id=device_id)

    async def service_control(self, unit: str, action: str, workspace: str = "sandbox",
                              device_id: str | None = None) -> dict:
        self._guard("service_control", "admin", device_id)
        if not self.config.ad_hoc_enabled or unit not in self.config.user_service_units:
            raise PermissionError("User unit must be explicitly permitted by the owner")
        if action not in {"start", "stop", "restart"}:
            raise ValueError("Only start, stop and restart are supported")
        runtime = "/run/user/" + str(os.getuid())
        from .resources import shared_lease
        with shared_lease("systemd:" + unit):
            return await self.run_argv(["/usr/bin/env", "XDG_RUNTIME_DIR="+runtime,
                "DBUS_SESSION_BUS_ADDRESS=unix:path="+runtime+"/bus", "/usr/bin/systemctl",
                "--user", "--no-block", action, unit], workspace=workspace,
                timeout=15, device_id=device_id)

    def list_devices(self) -> dict:
        started = self._guard("list_devices", "viewer", None)
        return {"devices": [{"device_id": self.config.device_id, "status": "online", "transport": "local"}],
                "operation_id": self.audit.record("list_devices", "ok", started)}

    @contextmanager
    def _file_area(self, workspace: str, writing: bool = False):
        if workspace == "sandbox":
            yield self.files
            return
        spec = self.config.workspaces.get(workspace)
        if spec is None:
            raise ValueError("Рабочая область не зарегистрирована")
        if writing and spec.access != "write":
            raise PermissionError("Рабочая область доступна только для чтения")
        handler = SafeFiles(spec.path, private=False)
        try:
            yield handler
        finally:
            handler.close()

    def list_workspaces(self, device_id: str | None = None) -> dict:
        started = self._guard("list_workspaces", "viewer", device_id)
        names = [{"name": "sandbox", "access": "write"}]
        names.extend({"name": name, "access": spec.access}
                     for name, spec in sorted(self.config.workspaces.items()))
        for item in names:
            item["configured_access"] = item["access"]
            if ROLES[self.config.role] < ROLES["operator"]:
                item["access"] = "read"
        return {"workspaces": names, "operation_id": self.audit.record("list_workspaces", "ok", started)}

    def list_files(self, path: str = ".", device_id: str | None = None,
                   workspace: str = "sandbox") -> dict:
        started = self._guard("list_files", "viewer", device_id)
        try:
            with self._file_area(workspace) as area:
                result = area.list_files(path)
        except (ValueError, OSError, PermissionError):
            self.audit.record("list_files", "denied", started)
            raise ValueError("Каталог недоступен по политике OpenRemote") from None
        result["operation_id"] = self.audit.record("list_files", "ok", started)
        return result

    def search_files(self, query: str, path: str = ".", glob: str = "*",
                     mode: str = "content", limit: int = 50, case_sensitive: bool = False,
                     workspace: str = "sandbox", device_id: str | None = None) -> dict:
        started = self._guard("search_files", "viewer", device_id)
        try:
            with self._file_area(workspace) as area:
                result = area.search_files(query, path, glob, mode, limit, case_sensitive)
        except (ValueError, OSError, PermissionError):
            self.audit.record("search_files", "denied", started)
            raise ValueError("Search denied or invalid options") from None
        result["operation_id"] = self.audit.record("search_files", "ok", started)
        return result

    def archive_list(self, path: str, workspace: str = "sandbox",
                     device_id: str | None = None) -> dict:
        from .archives import archive_list
        started = self._guard("archive_list","viewer",device_id)
        with self._file_area(workspace) as area:
            result = archive_list(area,path)
        result["operation_id"] = self.audit.record("archive_list","ok",started)
        return result

    def archive_create(self, path: str, files: list[str], workspace: str = "sandbox",
                       device_id: str | None = None) -> dict:
        from .archives import archive_create
        started = self._guard("archive_create","operator",device_id)
        with self._file_area(workspace, writing=True) as area:
            with self.coordinator.file(str(area.root),path):
                result = archive_create(area,path,files)
        result["operation_id"] = self.audit.record("archive_create","ok",started)
        return result

    def archive_extract(self, path: str, destination: str, dry_run: bool = True,
                        workspace: str = "sandbox", device_id: str | None = None) -> dict:
        from .archives import archive_extract
        started = self._guard("archive_extract","operator",device_id)
        with self._file_area(workspace, writing=True) as area:
            with self.coordinator.file(str(area.root),destination):
                result = archive_extract(area,path,destination,dry_run)
        result["operation_id"] = self.audit.record("archive_extract",result["phase"],started)
        return result

    def batch_read(self, paths: list[str], workspace: str = "sandbox",
                   device_id: str | None = None) -> dict:
        started = self._guard("batch_read", "viewer", device_id)
        with self._file_area(workspace) as area:
            result = area.batch_read(paths)
        result["operation_id"] = self.audit.record("batch_read","ok",started)
        return result

    def batch_edit(self, edits: list[dict], dry_run: bool = True, workspace: str = "sandbox",
                   device_id: str | None = None) -> dict:
        started = self._guard("batch_edit", "operator", device_id)
        with self._file_area(workspace, writing=True) as area:
            result = area.batch_edit(edits, self.coordinator, dry_run)
        result["operation_id"] = self.audit.record("batch_edit",result["phase"],started)
        return result

    def make_directory(self, path: str, workspace: str = "sandbox",
                       device_id: str | None = None) -> dict:
        started = self._guard("make_directory", "operator", device_id)
        with self._file_area(workspace, writing=True) as area:
            with self.coordinator.file(str(area.root),path):
                result = area.make_directory(path)
        result["operation_id"] = self.audit.record("make_directory","ok",started)
        return result

    def read_text(self, path: str, device_id: str | None = None,
                  workspace: str = "sandbox") -> dict:
        started = self._guard("read_text", "viewer", device_id)
        try:
            with self._file_area(workspace) as area:
                result = area.read_text(path)
        except (ValueError, OSError, UnicodeError, PermissionError):
            self.audit.record("read_text", "denied", started)
            raise ValueError("Файл недоступен или не является допустимым UTF-8 текстом") from None
        result["operation_id"] = self.audit.record("read_text", "ok", started)
        return result

    def write_text(self, path: str, content: str, device_id: str | None = None,
                   workspace: str = "sandbox") -> dict:
        started = self._guard("write_text", "operator", device_id)
        try:
            with self._file_area(workspace, writing=True) as area:
                with self.coordinator.file(str(area.root), path):
                    result = area.write_text(path, content)
        except (ValueError, OSError, UnicodeError, PermissionError):
            self.audit.record("write_text", "denied", started)
            raise ValueError("Создание файла запрещено: путь, размер или существующий файл") from None
        result["operation_id"] = self.audit.record("write_text", "ok", started)
        return result

    def replace_text(self, path: str, content: str, expected_sha256: str,
                     workspace: str = "sandbox", device_id: str | None = None) -> dict:
        started = self._guard("replace_text", "operator", device_id)
        try:
            with self._file_area(workspace, writing=True) as area:
                with self.coordinator.file(str(area.root), path):
                    result = area.replace_text(path, content, expected_sha256)
        except (ValueError, OSError, UnicodeError, PermissionError):
            self.audit.record("replace_text", "denied", started)
            raise ValueError("Замена запрещена, файл изменён или путь вне рабочей области") from None
        result["operation_id"] = self.audit.record("replace_text", "ok", started)
        return result

    def preview_command(self, command_id: str, device_id: str | None = None) -> dict:
        """Вернуть описание политики без запуска и без раскрытия argv."""
        started = self._guard("preview_command", "viewer", device_id)
        command = self.config.commands.get(command_id)
        if command is None:
            self.audit.record("preview_command", "denied", started)
            raise ValueError("Команда отсутствует в списке разрешённых")
        info = {
            "command_id": command_id,
            "summary": command.summary or f"Администратор разрешил команду {command_id}",
            "risk": command.risk,
            "required_role": "admin" if command.risk == "privileged" else "operator",
            "requires_local_approval": command.risk == "privileged",
            "approval_pending": self.audit.command_approved(command_id, self.command_digest(command_id)) if command.risk == "privileged" else False,
            "timeout_seconds": command.timeout,
        }
        info["operation_id"] = self.audit.record("preview_command", "ok", started)
        return info

    def audit_tail(self, limit: int = 20) -> dict:
        started = self._guard("audit_tail", "admin", None)
        entries = self.audit.tail(limit)
        return {"entries": entries, "operation_id": self.audit.record("audit_tail", "ok", started)}

    def binary_file_info(self, path: str, workspace: str = "sandbox",
                         device_id: str | None = None) -> dict:
        started = self._guard("binary_file_info", "viewer", device_id)
        result = self.transfers.file_info(workspace, path)
        result["operation_id"] = self.audit.record("binary_file_info", "ok", started)
        return result

    def read_binary_chunk(self, path: str, workspace: str = "sandbox", offset: int = 0,
                          max_bytes: int = 16384, device_id: str | None = None) -> dict:
        started = self._guard("read_binary_chunk", "viewer", device_id)
        result = self.transfers.download(workspace, path, offset, max_bytes)
        result["operation_id"] = self.audit.record("read_binary_chunk", "ok", started)
        return result

    def begin_upload(self, path: str, total_size: int, sha256: str,
                     workspace: str = "sandbox",
                     expected_existing_sha256: str | None = None,
                     device_id: str | None = None) -> dict:
        started = self._guard("begin_upload", "operator", device_id)
        result = self.transfers.begin(workspace, path, total_size, sha256, expected_existing_sha256)
        result["operation_id"] = self.audit.record("begin_upload", "ok", started)
        return result

    def upload_chunk(self, upload_id: str, offset: int, data_base64: str,
                     device_id: str | None = None) -> dict:
        started = self._guard("upload_chunk", "operator", device_id)
        result = self.transfers.append(upload_id, offset, data_base64)
        result["operation_id"] = self.audit.record("upload_chunk", "ok", started)
        return result

    def upload_status(self, upload_id: str, device_id: str | None = None) -> dict:
        started = self._guard("upload_status", "operator", device_id)
        result = self.transfers.status(upload_id)
        result["operation_id"] = self.audit.record("upload_status", "ok", started)
        return result

    def finish_upload(self, upload_id: str, device_id: str | None = None) -> dict:
        started = self._guard("finish_upload", "operator", device_id)
        workspace, path = self.transfers.target(upload_id)
        with self._file_area(workspace, writing=True) as area:
            with self.coordinator.file(str(area.root), path):
                result = self.transfers.finish(upload_id)
        result["operation_id"] = self.audit.record("finish_upload", "ok", started)
        return result

    def cancel_upload(self, upload_id: str, device_id: str | None = None) -> dict:
        started = self._guard("cancel_upload", "operator", device_id)
        result = self.transfers.cancel(upload_id)
        result["operation_id"] = self.audit.record("cancel_upload", "ok", started)
        return result

    def start_job(self, argv: list[str], workspace: str = "sandbox",
                  timeout_seconds: int = 3600, device_id: str | None = None,
                  task_label: str | None = None,
                  idempotency_key: str | None = None, resource: str = "") -> dict:
        """Launch detached process with bounded logs; survives stdio disconnect."""
        started = self._guard("start_job", "admin", device_id)
        if not self.config.ad_hoc_enabled:
            self.audit.record("start_job", "disabled", started)
            raise PermissionError("ad_hoc_enabled is required for arbitrary background jobs")
        try:
            with self._file_area(workspace) as area:
                result = self.jobs.start(argv, str(area.root), timeout_seconds,
                                         task_label=task_label, idempotency_key=idempotency_key, resource=resource)
        except JobAdmissionError as exc:
            self.audit.record("start_job", "denied", started)
            raise ValueError(str(exc)) from None
        except (ValueError, OSError):
            self.audit.record("start_job", "denied", started)
            raise ValueError("Invalid job command, workspace or timeout") from None
        result["operation_id"] = self.audit.record("start_job", "ok", started)
        return result

    def job_status(self, job_id: str, device_id: str | None = None) -> dict:
        started = self._guard("job_status", "admin", device_id)
        result = self.jobs.status(job_id)
        result["operation_id"] = self.audit.record("job_status", "ok", started)
        return result

    def _snapshot_data(self, job_id: str, tail_bytes: int) -> dict:
        if type(tail_bytes) is not int or not 1 <= tail_bytes <= 4096:
            raise ValueError("Tail byte limit must be 1-4096")
        result = self.jobs.status(job_id)
        for stream in ("stdout", "stderr"):
            size = result[stream + "_bytes"]
            offset = max(0, size - tail_bytes)
            chunk = self.jobs.output(job_id, stream=stream, offset=offset,
                                     limit_bytes=tail_bytes)
            result[stream + "_tail"] = chunk["text"]
            result[stream + "_tail_offset"] = offset
        result["elapsed_seconds"] = max(0, int(time.time()) - result["started_at"])
        return result

    def job_snapshot(self, job_id: str, tail_bytes: int = 1024,
                     device_id: str | None = None) -> dict:
        """One bounded status+output reply; safe for MCP reconnects."""
        started = self._guard("job_snapshot", "admin", device_id)
        result = self._snapshot_data(job_id, tail_bytes)
        result["operation_id"] = self.audit.record("job_snapshot", "ok", started)
        return result

    def task_checkpoint(self, task_id: str, stage: str, status: str = "active",
                        summary: str = "", job_id: str | None = None,
                        expected_revision: int = 0,
                        device_id: str | None = None) -> dict:
        """Persist a privacy-bounded stage with optimistic revision control."""
        started = self._guard("task_checkpoint", "admin", device_id)
        if job_id is not None:
            self.jobs.status(job_id)  # A job on this device, never an arbitrary path.
        result = self.checkpoints.save(task_id, stage, status, summary,
                                       job_id, expected_revision)
        result["operation_id"] = self.audit.record("task_checkpoint", "ok", started)
        return result

    def task_resume(self, task_id: str, tail_bytes: int = 1024,
                    device_id: str | None = None) -> dict:
        """Read the last checkpoint and, when present, the associated job."""
        started = self._guard("task_resume", "admin", device_id)
        task = self.checkpoints.get(task_id)
        job = None
        job_missing = False
        if task["job_id"]:
            try:
                job = self._snapshot_data(task["job_id"], tail_bytes)
            except ValueError:
                job_missing = True  # Job was purged; task metadata survives.
        result = {"task": task, "job": job, "job_missing": job_missing}
        result["operation_id"] = self.audit.record("task_resume", "ok", started)
        return result

    def list_tasks(self, limit: int = 20, device_id: str | None = None) -> dict:
        """Return at most 50 owner-local checkpoints."""
        started = self._guard("list_tasks", "admin", device_id)
        result = self.checkpoints.list(limit)
        result["operation_id"] = self.audit.record("list_tasks", "ok", started)
        return result

    def list_jobs(self, limit: int = 20, device_id: str | None = None) -> dict:
        started = self._guard("list_jobs", "admin", device_id)
        result = self.jobs.list(limit)
        result["operation_id"] = self.audit.record("list_jobs", "ok", started)
        return result

    def job_output(self, job_id: str, stream: str = "stdout", offset: int = 0,
                   limit_bytes: int = 8192, device_id: str | None = None) -> dict:
        started = self._guard("job_output", "admin", device_id)
        result = self.jobs.output(job_id, stream, offset, limit_bytes)
        result["operation_id"] = self.audit.record("job_output", "ok", started)
        return result

    def purge_job(self, job_id: str, device_id: str | None = None) -> dict:
        started = self._guard("purge_job", "admin", device_id)
        result = self.jobs.purge(job_id)
        result["operation_id"] = self.audit.record("purge_job", "ok", started)
        return result

    def cancel_job(self, job_id: str, device_id: str | None = None) -> dict:
        started = self._guard("cancel_job", "admin", device_id)
        result = self.jobs.cancel(job_id)
        result["operation_id"] = self.audit.record("cancel_job", "ok", started)
        return result

    async def run_argv(self, argv: list[str], workspace: str = "sandbox",
                       timeout: float = 30, device_id: str | None = None) -> dict:
        """Cross-process capped direct execution."""
        started = time.monotonic()
        try:
            with self.coordinator.slot("direct-commands", limit=4):
                return await self._run_argv_inner(argv, workspace, timeout, device_id)
        except TimeoutError:
            self.audit.record("run_argv", "capacity", started)
            raise ValueError("Concurrent command capacity reached; retry later") from None

    async def _run_argv_inner(self, argv: list[str], workspace: str = "sandbox",
                              timeout: float = 30, device_id: str | None = None) -> dict:
        """Запуск произвольного argv в контексте пользователя ОС, без shell=True.

        Высокорисковая функция, включаемая только отдельным флагом локального
        конфига. Сервер не повышает системные права и не обходит правила клиента.
        """
        started = self._guard("run_argv", "admin", device_id)
        if not self.config.ad_hoc_enabled:
            self.audit.record("run_argv", "disabled", started)
            raise PermissionError("Владелец устройства не включил ad_hoc_enabled")
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 40 or
                not all(isinstance(x, str) and x and "\x00" not in x for x in argv) or
                sum(len(x) for x in argv) > 8192 or not os.path.isabs(argv[0])):
            self.audit.record("run_argv", "invalid", started)
            raise ValueError("Нужен список из 1–40 аргументов с абсолютным исполняемым файлом")
        if not isinstance(timeout, (int, float)) or not 0.2 <= timeout <= 60:
            self.audit.record("run_argv", "invalid", started)
            raise ValueError("Таймаут должен быть 0.2–60 секунд")
        async with self._executions:
            try:
                with self._file_area(workspace) as area:
                    proc = await asyncio.create_subprocess_exec(
                        *argv,
                        cwd=str(area.root),
                        env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin",
                             "HOME": os.path.expanduser("~")},
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                        start_new_session=True,
                    )
            except (OSError, ValueError, PermissionError):
                self.audit.record("run_argv", "spawn_error", started)
                raise ValueError("Команду нельзя запустить или рабочая область недоступна") from None

            async def read_capped(stream):
                chunks = []
                size = 0
                while True:
                    part = await stream.read(4096)
                    if not part:
                        return b"".join(chunks)
                    size += len(part)
                    if size > self.MAX_OUTPUT:
                        raise ValueError("Вывод превышает 8 КиБ")
                    chunks.append(part)

            try:
                stdout, stderr, _ = await asyncio.wait_for(
                    asyncio.gather(read_capped(proc.stdout), read_capped(proc.stderr), proc.wait()),
                    timeout=timeout,
                )
            except (TimeoutError, ValueError, asyncio.CancelledError) as exc:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                await proc.wait()
                self.audit.record("run_argv",
                                  "timeout" if isinstance(exc, TimeoutError) else "interrupted",
                                  started)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise ValueError("Выполнение прервано: таймаут или превышен лимит вывода") from None
            result = {
                "exit_code": proc.returncode,
                "stdout": stdout.decode("utf-8", errors="replace"),
                "stderr": stderr.decode("utf-8", errors="replace"),
            }
            result["operation_id"] = self.audit.record(
                "run_argv", "ok" if proc.returncode == 0 else "failed", started)
            return result

    async def execute_command(self, command_id: str, device_id: str | None = None) -> dict:
        """Capped execution of a locally approved command."""
        started = time.monotonic()
        try:
            with self.coordinator.slot("direct-commands", limit=4):
                return await self._execute_command_inner(command_id, device_id)
        except TimeoutError:
            self.audit.record("execute_command", "capacity", started)
            raise ValueError("Concurrent command capacity reached; retry later") from None

    async def _execute_command_inner(self, command_id: str, device_id: str | None = None) -> dict:
        """Без shell и произвольных аргументов: только команда из локальной политики."""
        started = self._guard("execute_command", "operator", device_id)
        command = self.config.commands.get(command_id)
        if command is None:
            self.audit.record("execute_command", "denied", started)
            raise ValueError("Команда отсутствует в локальном списке разрешённых")
        if command.risk == "privileged" and ROLES[self.config.role] < ROLES["admin"]:
            self.audit.record("execute_command", "forbidden", started)
            raise PermissionError("Привилегированная команда требует роли admin")
        async with self._executions:
            if command.risk == "privileged" and not self.audit.consume_command(command_id, self.command_digest(command_id)):
                self.audit.record("execute_command", "approval_required", started)
                raise PermissionError("Нужно разовое разрешение владельца на устройстве. Используйте локальный --approve-command")
            try:
                proc = await asyncio.create_subprocess_exec(
                    *command.argv, cwd=str(self.files.root),
                    stdin=asyncio.subprocess.DEVNULL,
                    env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
            except OSError:
                self.audit.record("execute_command", "spawn_error", started)
                raise ValueError("Не удалось запустить разрешённую программу") from None

            async def capped_read(stream):
                chunks = []
                size = 0
                while True:
                    part = await stream.read(4096)
                    if not part:
                        return b"".join(chunks)
                    size += len(part)
                    if size > self.MAX_OUTPUT:
                        raise ValueError("Превышен лимит вывода команды")
                    chunks.append(part)

            try:
                stdout, stderr, _ = await asyncio.wait_for(
                    asyncio.gather(capped_read(proc.stdout), capped_read(proc.stderr), proc.wait()),
                    timeout=command.timeout,
                )
            except (TimeoutError, ValueError, asyncio.CancelledError) as exc:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                await proc.wait()
                self.audit.record("execute_command",
                                  "timeout" if isinstance(exc, TimeoutError) else "interrupted", started)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise ValueError("Команда прервана: таймаут или превышение лимита вывода") from None

            result = {
                "exit_code": proc.returncode,
                "stdout": stdout.decode("utf-8", errors="replace"),
                "stderr": stderr.decode("utf-8", errors="replace"),
            }
            result["operation_id"] = self.audit.record(
                "execute_command", "ok" if proc.returncode == 0 else "failed", started)
            return result
