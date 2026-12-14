"""MCP stdio или HTTP только через loopback с bearer в окружении."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import shlex
import time
from pathlib import Path
import sys
from typing import TypedDict

class ProbeResult(TypedDict):
    device_id: str
    online: bool
    checked_at: int
    cached: bool
    operation_id: str

class InfoResult(TypedDict):
    device_id: str
    os: str
    machine: str
    role: str
    online: bool
    operation_id: str

class DeviceResult(TypedDict):
    devices: list[dict]
    operation_id: str

class ListResult(TypedDict):
    entries: list[dict]
    truncated: bool
    operation_id: str

class TerminalStatusResult(TypedDict):
    terminal_id: str
    state: str
    exit_code: int | None
    resource: str
    error: str | None
    worker_pid: int | None
    child_pid: int | None
    operation_id: str

class TerminalListResult(TypedDict):
    terminals: list[dict]
    operation_id: str

class TerminalReadResult(TypedDict):
    text: str
    data_base64: str
    offset: int
    next_offset: int
    end_offset: int
    truncated: bool
    operation_id: str

class TerminalWriteResult(TypedDict):
    written: int
    operation_id: str

class TerminalResizeResult(TypedDict):
    rows: int
    cols: int
    operation_id: str

class TerminalCloseResult(TypedDict):
    state: str
    operation_id: str

class TerminalPurgeResult(TypedDict):
    purged: bool
    operation_id: str

class HardwareResult(TypedDict):
    usb: list[dict]
    serial: list[dict]
    operation_id: str

class CapabilitiesResult(TypedDict):
    device_id: str
    role: str
    version: str
    features: dict[str, bool]
    tunnel_reference: dict
    agent_budgets: dict
    operation_id: str

class FileStatResult(TypedDict):
    type: str
    size: int
    modified_ns: int
    mode: str
    operation_id: str

class TreeChangeResult(TypedDict):
    phase: str
    entries: int
    bytes: int
    operation_id: str

class ProcessListResult(TypedDict):
    processes: list[dict]
    total: int
    operation_id: str

class DebugProfilesResult(TypedDict):
    profiles: list[dict]
    operation_id: str

class PrivilegedListResult(TypedDict):
    requests: list[dict]
    operation_id: str

class PrivilegedResult(TypedDict):
    request_id: str
    action: str
    target: str
    state: str
    expires_at: int
    exit_code: int | None
    review_launched: bool
    operation_id: str

class CopyFileResult(TypedDict):
    completed: bool
    size: int
    sha256: str
    source_device: str
    target_device: str
    operation_id: str

class DiagnosticResult(TypedDict):
    data: dict
    operation_id: str

class BatchQueryResult(TypedDict):
    items: list[dict]
    output_bytes: int
    duration_ms: float
    operation_id: str

class ArchiveListResult(TypedDict):
    entries: list[dict]
    expanded_bytes: int
    operation_id: str

class ArchiveCreateResult(TypedDict):
    created: bool
    files: int
    input_bytes: int
    archive_bytes: int
    operation_id: str

class ArchiveExtractResult(TypedDict):
    phase: str
    entries: int
    files_written: int
    expanded_bytes: int
    operation_id: str

class BatchReadResult(TypedDict):
    items: list[dict]
    bytes_read: int
    operation_id: str

class BatchEditResult(TypedDict):
    items: list[dict]
    phase: str
    applied: int
    operation_id: str

class DirectoryResult(TypedDict):
    created: bool
    operation_id: str

class NetworkResult(TypedDict):
    interfaces: list[dict]
    operation_id: str

class GPUResult(TypedDict):
    drm: list[dict]
    nvidia: list[dict]
    operation_id: str

class SearchResult(TypedDict):
    matches: list[dict]
    scanned: int
    bytes_read: int
    truncated: bool
    operation_id: str

class HostMetricsResult(TypedDict):
    device_id: str
    cpu_count: int | None
    load_avg: list[float]
    uptime_seconds: float
    memory_bytes: dict[str, int]
    disk_bytes: dict[str, int]
    operation_id: str

class ReadResult(TypedDict):
    content: str
    size: int
    sha256: str
    operation_id: str

class WorkspaceResult(TypedDict):
    workspaces: list[dict]
    operation_id: str


class ReplaceResult(TypedDict):
    replaced: bool
    size: int
    sha256: str
    operation_id: str


class WriteResult(TypedDict):
    created: bool
    size: int
    operation_id: str

class CommandPreviewResult(TypedDict):
    command_id: str
    summary: str
    risk: str
    required_role: str
    requires_local_approval: bool
    approval_pending: bool
    timeout_seconds: float
    operation_id: str


class CommandResult(TypedDict):
    exit_code: int
    stdout: str
    stderr: str
    operation_id: str

class BinaryInfoResult(TypedDict):
    size: int
    sha256: str
    operation_id: str

class BinaryChunkResult(TypedDict):
    data_base64: str
    offset: int
    next_offset: int
    total_size: int
    eof: bool
    operation_id: str

class UploadStartResult(TypedDict):
    upload_id: str
    received: int
    total_size: int
    operation_id: str

class UploadStatusResult(TypedDict):
    upload_id: str
    received: int
    total_size: int
    expires_at: int
    operation_id: str

class UploadFinishResult(TypedDict):
    upload_id: str
    completed: bool
    size: int
    sha256: str
    operation_id: str

class UploadCancelResult(TypedDict):
    upload_id: str
    cancelled: bool
    operation_id: str

class JobStartResult(TypedDict):
    job_id: str
    status: str
    timeout_seconds: int
    task_label: str | None
    reused: bool
    operation_id: str

class JobStatusResult(TypedDict):
    job_id: str
    status: str
    exit_code: int | None
    task_label: str | None
    started_at: int
    timeout_seconds: int
    stdout_bytes: int
    stderr_bytes: int
    stdout_truncated: bool
    stderr_truncated: bool
    operation_id: str

class JobListResult(TypedDict):
    jobs: list[dict]
    operation_id: str

class JobOutputResult(TypedDict):
    text: str
    next_offset: int
    end_of_stream: bool
    operation_id: str

class JobSnapshotResult(JobStatusResult):
    stdout_tail: str
    stderr_tail: str
    stdout_tail_offset: int
    stderr_tail_offset: int
    elapsed_seconds: int


class TaskCheckpointResult(TypedDict):
    task_id: str
    stage: str
    status: str
    summary: str
    job_id: str | None
    revision: int
    updated_at: int
    reused: bool
    operation_id: str


class TaskResumeResult(TypedDict):
    task: dict
    job: dict | None
    job_missing: bool
    operation_id: str


class TaskListResult(TypedDict):
    tasks: list[dict]
    operation_id: str


class JobPurgeResult(TypedDict):
    job_id: str
    removed: bool
    operation_id: str

class JobCancelResult(TypedDict):
    job_id: str
    status: str
    signal_sent: bool
    operation_id: str

class DesktopClipboardReadResult(TypedDict):
    text: str
    size: int
    operation_id: str

class DesktopClipboardWriteResult(TypedDict):
    written: int
    operation_id: str

class DesktopWindowActionResult(TypedDict):
    action: str
    sent: bool
    operation_id: str

class DesktopMoveResult(TypedDict):
    moved: bool
    x: int
    y: int
    operation_id: str

class DesktopDragResult(TypedDict):
    dragged: bool
    from_x: int
    from_y: int
    to_x: int
    to_y: int
    operation_id: str

class DesktopScrollResult(TypedDict):
    scrolled: bool
    steps: int
    operation_id: str

class DesktopStatusResult(TypedDict):
    connected: bool
    input_granted: bool
    clipboard_granted: bool
    source: str
    native_width: int
    native_height: int
    image_width: int
    image_height: int
    backend: str
    operation_id: str


class DesktopScreenshotResult(TypedDict):
    mime_type: str
    image_base64: str
    width: int
    height: int
    native_width: int
    native_height: int
    operation_id: str


class DesktopClickResult(TypedDict):
    clicked: bool
    x: int
    y: int
    button: str
    operation_id: str


class DesktopKeyResult(TypedDict):
    pressed: str
    operation_id: str


class DesktopTypeResult(TypedDict):
    typed: int
    operation_id: str


class DesktopDisconnectResult(TypedDict):
    disconnected: bool
    operation_id: str


class AuditResult(TypedDict):
    entries: list[dict]
    operation_id: str

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
import uvicorn

from .config import load_config
from .engine import Agent
from .router import Router


class OpenRemoteMCP(FastMCP):
    """Preserve native MCP isError and add machine-readable permission errors."""
    def __init__(self, agent, *args, **kwargs):
        self.agent_for_errors=agent
        super().__init__(*args,**kwargs)

    async def call_tool(self,name,arguments):
        import re
        from mcp.types import CallToolResult, TextContent
        started=time.monotonic()
        try:
            return await super().call_tool(name,arguments)
        except Exception as exc:
            err=exc
            seen=set()
            while err is not None and id(err) not in seen:
                seen.add(id(err))
                if isinstance(err,PermissionError):
                    message=str(err)[:400]
                    match=re.search(r"operation_id=([0-9a-f-]{36})",message)
                    op=match.group(1) if match else self.agent_for_errors.audit.record(name,"forbidden",started)
                    detail={"code":"PERMISSION_DENIED","operation_id":op,"message":message}
                    return CallToolResult(isError=True,structuredContent={"error":detail},
                        content=[TextContent(type="text",text=json.dumps(detail,ensure_ascii=False))])
                err=err.__cause__ or err.__context__
            raise

class Server:
    def __init__(self, agent: Agent):
        self.agent = agent
        self.router = Router(agent)
        self.mcp = OpenRemoteMCP(agent,
            "OpenRemote", host="127.0.0.1", port=8766,
            stateless_http=True, json_response=True,
            instructions=(
                "OpenRemote доступен только на явно зарегистрированных устройствах. "
                "Файловые инструменты работают только внутри разрешённых workspaces. "
                "execute_command запускает предопределённые команды; "
                "run_argv (когда включён владельцем и доступна роль admin) может "
                "выполнять произвольные argv от имени пользователя ОС. "
                "Этот инструмент высокорисковый: учитывай подтверждение клиента, "
                "безопасность ОС и не обходи ограничения платформы."
                " Secure MCP Tunnel имеет общий дедлайн 120 секунд и предел оболочки 10 МиБ;"
                " используй start_job и порционное чтение для долгих операций, не повторяй"
                " неоднозначно завершившиеся записи без проверки состояния."
                " privileged_request только ставит локальную задачу; пароль никогда не запрашивай"
                " в чате, не управляй экраном во время авторизации. Проверяй статус с паузой."
            ),
        )
        read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
        write = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
        # Существующий файл может меняться; отдельная метка для потенциально разрушительной операции.
        replace_write = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
        # Назначение команды задаётся локальной политикой и может быть необратимым.
        command_write = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)
        self.mcp.tool(annotations=read)(self.system_info)
        self.mcp.tool(annotations=read)(self.cpu_inventory)
        self.mcp.tool(annotations=read)(self.disk_inventory)
        self.mcp.tool(annotations=read)(self.disk_health)
        self.mcp.tool(annotations=read)(self.thermal_metrics)
        self.mcp.tool(annotations=read)(self.memory_inventory)
        self.mcp.tool(annotations=read)(self.list_commands)
        self.mcp.tool(annotations=read)(self.tunnel_metrics)
        self.mcp.tool(annotations=read)(self.privileged_diagnostics)

        self.mcp.tool(annotations=read)(self.file_stat)
        self.mcp.tool(annotations=replace_write)(self.tree_change)
        self.mcp.tool(annotations=read)(self.process_list)
        self.mcp.tool(annotations=read)(self.journal_tail)
        self.mcp.tool(annotations=command_write)(self.docker_control)
        self.mcp.tool(annotations=read)(self.docker_diagnostics)
        self.mcp.tool(annotations=command_write)(self.journal_follow)
        self.mcp.tool(annotations=command_write)(self.serial_start)
        self.mcp.tool(annotations=read)(self.debug_profiles)
        self.mcp.tool(annotations=command_write)(self.debug_start)
        self.mcp.tool(annotations=replace_write)(self.copy_file_start)

        self.mcp.tool(annotations=read)(self.capabilities)
        self.mcp.tool(annotations=command_write)(self.privileged_request)
        self.mcp.tool(annotations=read)(self.privileged_status)
        self.mcp.tool(annotations=read)(self.privileged_list)
        self.mcp.tool(annotations=command_write)(self.privileged_cancel)
        self.mcp.tool(annotations=replace_write)(self.copy_file)
        self.mcp.tool(annotations=read)(self.batch_query)
        self.mcp.tool(annotations=read)(self.archive_list)
        self.mcp.tool(annotations=write)(self.archive_create)
        self.mcp.tool(annotations=write)(self.archive_extract)
        self.mcp.tool(annotations=read)(self.batch_read)
        self.mcp.tool(annotations=replace_write)(self.batch_edit)
        self.mcp.tool(annotations=write)(self.make_directory)
        self.mcp.tool(annotations=command_write)(self.git_change)
        self.mcp.tool(annotations=command_write)(self.service_control)
        self.mcp.tool(annotations=read)(self.network_inventory)
        self.mcp.tool(annotations=read)(self.gpu_metrics)

        self.mcp.tool(annotations=read)(self.hardware_inventory)
        self.mcp.tool(annotations=command_write)(self.terminal_start)
        self.mcp.tool(annotations=read)(self.terminal_list)
        self.mcp.tool(annotations=read)(self.terminal_status)
        self.mcp.tool(annotations=read)(self.terminal_read)
        self.mcp.tool(annotations=command_write)(self.terminal_write)
        self.mcp.tool(annotations=command_write)(self.terminal_write_bytes)
        self.mcp.tool(annotations=write)(self.terminal_resize)
        self.mcp.tool(annotations=command_write)(self.terminal_close)
        self.mcp.tool(annotations=replace_write)(self.terminal_purge)

        self.mcp.tool(annotations=read)(self.host_metrics)
        self.mcp.tool(annotations=read)(self.git_inspect)
        self.mcp.tool(annotations=read)(self.service_status)
        self.mcp.tool(annotations=read)(self.probe_device)
        self.mcp.tool(annotations=read)(self.list_devices)
        self.mcp.tool(annotations=read)(self.list_workspaces)
        self.mcp.tool(annotations=read)(self.list_files)
        self.mcp.tool(annotations=read)(self.read_text)
        self.mcp.tool(annotations=read)(self.search_files)
        self.mcp.tool(annotations=write)(self.write_text)
        self.mcp.tool(annotations=replace_write)(self.replace_text)
        self.mcp.tool(annotations=read)(self.preview_command)
        self.mcp.tool(annotations=command_write)(self.execute_command)
        self.mcp.tool(annotations=command_write)(self.run_argv)
        self.mcp.tool(annotations=command_write)(self.start_job)
        self.mcp.tool(annotations=read)(self.job_status)
        self.mcp.tool(annotations=read)(self.list_jobs)
        self.mcp.tool(annotations=read)(self.job_output)
        self.mcp.tool(annotations=read)(self.job_snapshot)
        self.mcp.tool(annotations=replace_write)(self.task_checkpoint)
        self.mcp.tool(annotations=read)(self.task_resume)
        self.mcp.tool(annotations=read)(self.list_tasks)
        self.mcp.tool(annotations=command_write)(self.cancel_job)
        self.mcp.tool(annotations=replace_write)(self.purge_job)
        self.mcp.tool(annotations=read)(self.binary_file_info)
        self.mcp.tool(annotations=read)(self.read_binary_chunk)
        self.mcp.tool(annotations=write)(self.begin_upload)
        self.mcp.tool(annotations=write)(self.upload_chunk)
        self.mcp.tool(annotations=read)(self.upload_status)
        self.mcp.tool(annotations=replace_write)(self.finish_upload)
        self.mcp.tool(annotations=write)(self.cancel_upload)
        self.mcp.tool(annotations=read)(self.audit_tail)
        self.mcp.tool(annotations=read)(self.desktop_status)
        self.mcp.tool(annotations=read)(self.desktop_clipboard_read)
        self.mcp.tool(annotations=command_write)(self.desktop_clipboard_write)
        self.mcp.tool(annotations=command_write)(self.desktop_window_action)
        self.mcp.tool(annotations=write)(self.desktop_connect)
        self.mcp.tool(annotations=read)(self.desktop_screenshot)
        self.mcp.tool(annotations=command_write)(self.desktop_click)
        self.mcp.tool(annotations=command_write)(self.desktop_move)
        self.mcp.tool(annotations=command_write)(self.desktop_drag)
        self.mcp.tool(annotations=command_write)(self.desktop_scroll)
        self.mcp.tool(annotations=command_write)(self.desktop_key)
        self.mcp.tool(annotations=command_write)(self.desktop_type_text)
        self.mcp.tool(annotations=write)(self.desktop_disconnect)

    async def hardware_inventory(self, device_id: str | None = None) -> HardwareResult:
        """List USB device IDs and serial device paths/permissions. No serial port is opened."""
        return await self.router.call("hardware_inventory", {}, device_id)

    async def terminal_start(self, argv: list[str], workspace: str = "sandbox",
                             rows: int = 24, cols: int = 80, timeout: int = 3600,
                             resource: str = "", device_id: str | None = None) -> TerminalStatusResult:
        """Start a persistent Linux PTY with the OS user's privileges. Admin and explicit terminal/ad-hoc opt-in required. Optional cooperative resource name."""
        return await self.router.call("terminal_start", {"argv":argv, "workspace":workspace,
            "rows":rows,"cols":cols,"timeout":timeout,"resource":resource}, device_id)

    async def terminal_list(self, device_id: str | None = None) -> TerminalListResult:
        """List PTY sessions in this agent's private state."""
        return await self.router.call("terminal_list", {}, device_id)

    async def terminal_status(self, terminal_id: str, device_id: str | None = None) -> TerminalStatusResult:
        """Inspect one PTY session."""
        return await self.router.call("terminal_status", {"terminal_id":terminal_id}, device_id)

    async def terminal_read(self, terminal_id: str, offset: int = -1, limit: int = 4096,
                            device_id: str | None = None) -> TerminalReadResult:
        """Read a bounded PTY byte range. Offset -1 reads tail; use next_offset for polling."""
        return await self.router.call("terminal_read", {"terminal_id":terminal_id,"offset":offset,"limit":limit}, device_id)

    async def terminal_write(self, terminal_id: str, text: str, device_id: str | None = None) -> TerminalWriteResult:
        """Send UTF-8 input to PTY, including newline or control characters; return accepted byte count."""
        return await self.router.call("terminal_write", {"terminal_id":terminal_id,"text":text}, device_id)

    async def terminal_write_bytes(self,terminal_id: str,data_base64: str,
                                   device_id: str | None=None) -> TerminalWriteResult:
        """Write up to 8192 arbitrary bytes encoded in base64 to an approved PTY. Useful for serial protocols; returns accepted bytes."""
        return await self.router.call("terminal_write_bytes",{"terminal_id":terminal_id,
            "data_base64":data_base64},device_id)

    async def terminal_resize(self, terminal_id: str, rows: int, cols: int,
                              device_id: str | None = None) -> TerminalResizeResult:
        """Resize PTY terminal."""
        return await self.router.call("terminal_resize", {"terminal_id":terminal_id,"rows":rows,"cols":cols}, device_id)

    async def terminal_close(self, terminal_id: str, device_id: str | None = None) -> TerminalCloseResult:
        """Close PTY and signal its terminal process group. Check status until closed."""
        return await self.router.call("terminal_close", {"terminal_id":terminal_id}, device_id)

    async def terminal_purge(self, terminal_id: str, device_id: str | None = None) -> TerminalPurgeResult:
        """Remove retained output/state of a finished PTY. Cannot purge active sessions."""
        return await self.router.call("terminal_purge", {"terminal_id":terminal_id}, device_id)

    async def copy_file(self, source_path: str, target_path: str,
                        source_device: str | None = None, target_device: str | None = None,
                        source_workspace: str = "sandbox", target_workspace: str = "sandbox",
                        expected_existing_sha256: str | None = None) -> CopyFileResult:
        """Copy a file directly between registered devices/workspaces, without exposing bytes to chat. Up to 4 MiB, SHA-256 verified. Replacement requires the previous target hash. Operator role required."""
        from .gateway_ops import GatewayOperations
        return await GatewayOperations(self.router).copy_file(source_device,source_workspace,
            source_path,target_device,target_workspace,target_path,expected_existing_sha256)

    async def batch_query(self, queries: list[dict]) -> BatchQueryResult:
        """Run up to 12 explicit allowlisted read-only queries across registered devices. Each query has tool, optional device_id and arguments. Individual status, bounded output. No commands or mutations."""
        from .gateway_ops import GatewayOperations
        return await GatewayOperations(self.router).batch_query(queries)

    async def archive_list(self, path: str, workspace: str = "sandbox",
                           device_id: str | None = None) -> ArchiveListResult:
        """Inspect safe ZIP entries; reject traversal, links, duplicate paths and excessive expanded size."""
        return await self.router.call("archive_list", {"path":path,"workspace":workspace}, device_id)

    async def archive_create(self, path: str, files: list[str], workspace: str = "sandbox",
                             device_id: str | None = None) -> ArchiveCreateResult:
        """Create a new ZIP from explicit regular files, up to 256 entries and 64 MiB. Never overwrite."""
        return await self.router.call("archive_create", {"path":path,"files":files,"workspace":workspace}, device_id)

    async def archive_extract(self, path: str, destination: str, dry_run: bool = True,
                              workspace: str = "sandbox", device_id: str | None = None) -> ArchiveExtractResult:
        """Validate and extract a safe ZIP into a new directory. Default dry run. A partial failure may leave completed files; never overwrite existing files."""
        return await self.router.call("archive_extract", {"path":path,"destination":destination,
            "dry_run":dry_run,"workspace":workspace}, device_id)

    async def batch_read(self, paths: list[str], workspace: str = "sandbox",
                         device_id: str | None = None) -> BatchReadResult:
        """Read up to 16 UTF-8 files, including SHA-256, with bounded total output."""
        return await self.router.call("batch_read", {"paths":paths,"workspace":workspace}, device_id)

    async def batch_edit(self, edits: list[dict], dry_run: bool = True,
                         workspace: str = "sandbox", device_id: str | None = None) -> BatchEditResult:
        """Preflight up to 16 edits. Each contains path, content and expected_sha256 (null for create). Default dry run. Apply is not an all-files transaction; inspect phase and item statuses."""
        return await self.router.call("batch_edit", {"edits":edits,"dry_run":dry_run,"workspace":workspace}, device_id)

    async def make_directory(self, path: str, workspace: str = "sandbox",
                             device_id: str | None = None) -> DirectoryResult:
        """Create one directory inside an approved writable workspace; existing parent required."""
        return await self.router.call("make_directory", {"path":path,"workspace":workspace}, device_id)

    async def git_change(self, action: str, path: str = ".", files: list[str] | None = None,
                         message: str = "", branch: str = "", workspace: str = "sandbox",
                         device_id: str | None = None) -> CommandResult:
        """Explicit local stage, commit, branch_create or switch at repository root; no force/push. Commit includes all staged files. Requires admin and owner git_write_enabled/ad_hoc_enabled."""
        return await self.router.call("git_change", {"action":action,"path":path,"files":files,
             "message":message,"branch":branch,"workspace":workspace}, device_id)

    async def service_control(self, unit: str, action: str, workspace: str = "sandbox",
                              device_id: str | None = None) -> CommandResult:
        """Request start, stop or restart of an explicitly owner-allowed systemd user unit. Asynchronous systemd request; poll service_status to verify completion."""
        return await self.router.call("service_control", {"unit":unit,"action":action,"workspace":workspace}, device_id)

    async def privileged_request(self, action: str, target: str = "",
                                 device_id: str | None = None) -> PrivilegedResult:
        """Queue an owner-allowed privileged operation and open local review. Actions: diagnostic, service_start/stop/restart, apt_update, apt_install. No arbitrary root argv. Never ask for a password in chat. Poll status, do not repeat or control the desktop during authentication."""
        return await self.router.call("privileged_request", {"action":action,"target":target}, device_id)

    async def privileged_list(self, device_id: str | None = None) -> PrivilegedListResult:
        """List local privileged requests, including pending and ambiguous results. No credentials or command output."""
        return await self.router.call("privileged_list", {}, device_id)

    async def privileged_status(self, request_id: str, device_id: str | None = None) -> PrivilegedResult:
        """Check status of a previously queued local privileged request; no password or command output."""
        return await self.router.call("privileged_status", {"request_id":request_id}, device_id)

    async def privileged_cancel(self, request_id: str, device_id: str | None = None) -> PrivilegedResult:
        """Cancel only an unclaimed pending request. Never kill a running system operation."""
        return await self.router.call("privileged_cancel", {"request_id":request_id}, device_id)

    async def capabilities(self, device_id: str | None = None) -> CapabilitiesResult:
        """Return local policy flags and documented Secure MCP Tunnel defaults, not live quotas. Use jobs for long work, bounded chunks for files, and spaced status polls."""
        return await self.router.call("capabilities", {}, device_id)

    async def file_stat(self,path: str,workspace: str="sandbox",device_id: str | None=None) -> FileStatResult:
        """Read metadata of one approved workspace path without following its final symlink."""
        return await self.router.call("file_stat",{"path":path,"workspace":workspace},device_id)

    async def tree_change(self,source: str,target: str,action: str,dry_run: bool=True,
                          workspace: str="sandbox",device_id: str | None=None) -> TreeChangeResult:
        """Copy or move a file or directory within one writable workspace. Default dry run, no overwrite, no symlinks. Up to 2048 entries and 64 MiB. Copy can leave partial output on failure."""
        return await self.router.call("tree_change",{"source":source,"target":target,
            "action":action,"dry_run":dry_run,"workspace":workspace},device_id)

    async def process_list(self,limit: int=50,sort: str="rss",device_id: str | None=None) -> ProcessListResult:
        """List same-UID process metadata sorted by rss, cpu_ticks or pid. No command arguments or environment."""
        return await self.router.call("process_list",{"limit":limit,"sort":sort},device_id)

    async def journal_tail(self,unit: str,lines: int=30,user: bool=True,workspace: str="sandbox",
                           device_id: str | None=None) -> CommandResult:
        """Read recent journal lines for an explicitly owner-allowed service, subject to OS permissions and output budget."""
        return await self.router.call("journal_tail",{"unit":unit,"lines":lines,"user":user,
            "workspace":workspace},device_id)

    async def journal_follow(self,unit: str,user: bool=True,timeout: int=300,
                             workspace: str="sandbox",device_id: str | None=None) -> JobStartResult:
        """Start a bounded live journal stream for an approved unit. Read job_snapshot/output and cancel when finished; logs may contain sensitive application data."""
        return await self.router.call("journal_follow",{"unit":unit,"user":user,
            "timeout":timeout,"workspace":workspace},device_id)

    async def docker_diagnostics(self,action: str,container: str="",lines: int=30,
                                 workspace: str="sandbox",device_id: str | None=None) -> CommandResult:
        """List or inspect local containers; bounded logs and resource statistics for owner-approved containers."""
        return await self.router.call("docker_diagnostics",{"action":action,"container":container,
            "lines":lines,"workspace":workspace},device_id)

    async def docker_control(self,action: str,container: str="",workspace: str="sandbox",
                              device_id: str | None=None) -> CommandResult:
        """List containers or start/stop/restart/status of an owner-approved existing container. Requires admin and Docker opt-in. No create, exec, mounts or privileged containers."""
        return await self.router.call("docker_control",{"action":action,"container":container,
            "workspace":workspace},device_id)

    async def serial_start(self,port: str,baud: int=115200,timeout: int=3600,
                           workspace: str="sandbox",device_id: str | None=None) -> TerminalStatusResult:
        """Open an approved serial port as raw 8N1 with a cooperative lease. Use terminal_read/write/close for I/O. Admin and terminal opt-in required."""
        return await self.router.call("serial_start",{"port":port,"baud":baud,"timeout":timeout,
            "workspace":workspace},device_id)

    async def debug_profiles(self,device_id: str | None=None) -> DebugProfilesResult:
        """List owner-configured debugger command profiles and summaries, not argv."""
        return await self.router.call("debug_profiles",{},device_id)

    async def debug_start(self,profile: str,timeout: int=3600,workspace: str="sandbox",
                          device_id: str | None=None) -> TerminalStatusResult:
        """Start a preconfigured interactive debugger via PTY, with a shared hardware-debug lease. Use terminal tools for interaction."""
        return await self.router.call("debug_start",{"profile":profile,"timeout":timeout,
            "workspace":workspace},device_id)

    async def copy_file_start(self,source_path: str,target_path: str,
                        source_device: str | None=None,target_device: str | None=None,
                        source_workspace: str="sandbox",target_workspace: str="sandbox",
                        expected_existing_sha256: str | None=None,timeout: int=3600,
                        idempotency_key: str | None=None) -> JobStartResult:
        """Queue background copy up to 1 GiB and 6h between registered devices. SHA-256 verified; use job_snapshot and cancel_job. No bytes returned to chat. Admin/ad-hoc required."""
        return self.agent.copy_file_start(source_path,target_path,source_device,target_device,
            source_workspace,target_workspace,expected_existing_sha256,timeout,idempotency_key)

    async def cpu_inventory(self, device_id: str | None = None) -> DiagnosticResult:
        """CPU model, topology and current frequency when exposed by Linux."""
        return await self.router.call("cpu_inventory", {}, device_id)

    async def disk_inventory(self, device_id: str | None = None) -> DiagnosticResult:
        """Local block devices, sizes and models; no mounting or modification."""
        return await self.router.call("disk_inventory", {}, device_id)

    async def disk_health(self, device: str, device_id: str | None = None) -> DiagnosticResult:
        """Read SMART health for an existing whole disk by name, without sudo. May return unavailable."""
        return await self.router.call("disk_health", {"device":device}, device_id)

    async def thermal_metrics(self, device_id: str | None = None) -> DiagnosticResult:
        """Read local hwmon temperature sensors."""
        return await self.router.call("thermal_metrics", {}, device_id)

    async def memory_inventory(self, device_id: str | None = None) -> DiagnosticResult:
        """Memory totals and EDAC module details if available."""
        return await self.router.call("memory_inventory", {}, device_id)

    async def list_commands(self, device_id: str | None = None) -> DiagnosticResult:
        """List owner-configured command names, summaries and risk, not argv."""
        return await self.router.call("list_commands", {}, device_id)

    async def tunnel_metrics(self, device_id: str | None = None) -> DiagnosticResult:
        """Summarize recent local audit timings and outcomes. Not hosted RTT or live quota."""
        return await self.router.call("tunnel_metrics", {}, device_id)

    async def privileged_diagnostics(self, device_id: str | None = None) -> DiagnosticResult:
        """Read native authorization prerequisites and owner policy; does not launch a dialog."""
        return await self.router.call("privileged_diagnostics", {}, device_id)

    async def network_inventory(self, device_id: str | None = None) -> NetworkResult:
        """Read local network interfaces, IP addresses and counters. No remote probes or packet capture."""
        return await self.router.call("network_inventory", {}, device_id)

    async def gpu_metrics(self, device_id: str | None = None) -> GPUResult:
        """Read supported local DRM and NVIDIA metrics; unavailable sensors are omitted or null."""
        return await self.router.call("gpu_metrics", {}, device_id)

    async def host_metrics(self, workspace: str = "sandbox", device_id: str | None = None) -> HostMetricsResult:
        """CPU count, load, memory, uptime and workspace disk usage."""
        return await self.router.call("host_metrics", {"workspace": workspace}, device_id)

    async def git_inspect(self, path: str = ".", mode: str = "status", workspace: str = "sandbox",
                          device_id: str | None = None) -> CommandResult:
        """Fixed Git status, diff statistics, staged statistics, log or branches. Requires admin and ad-hoc policy."""
        return await self.router.call("git_inspect", {"path": path, "mode": mode, "workspace": workspace}, device_id)

    async def service_status(self, unit: str, user: bool = True, workspace: str = "sandbox",
                             device_id: str | None = None) -> CommandResult:
        """Inspect systemd unit state without modifying services. Requires admin and ad-hoc policy."""
        return await self.router.call("service_status", {"unit": unit, "user": user, "workspace": workspace}, device_id)

    async def system_info(self, device_id: str | None = None) -> InfoResult:
        """Покажи сведения о разрешённом устройстве (локальном или через SSH)."""
        return await self.router.call("system_info", {}, device_id)

    async def probe_device(self, device_id: str,
                           refresh: bool = False) -> ProbeResult:
        """Verify a registered device with an actual MCP call. Returns a recent cached result if no refresh was requested; never assumes a configured peer is online."""
        return await self.router.probe_device(device_id, refresh)

    def list_devices(self) -> DeviceResult:
        """Покажи локальное и настроенные SSH-устройства; configured не равно online."""
        return self.router.list_devices()

    async def list_workspaces(self, device_id: str | None = None) -> WorkspaceResult:
        """Список каталогов, заранее разрешённых владельцем устройства, и уровня read/write."""
        return await self.router.call("list_workspaces", {}, device_id)

    async def list_files(self, path: str = ".", device_id: str | None = None,
                         workspace: str = "sandbox") -> ListResult:
        """Прочти до 100 имён внутри выбранного workspace (по умолчанию sandbox)."""
        return await self.router.call("list_files", {"path": path, "workspace": workspace}, device_id)

    async def search_files(self, query: str, path: str = ".", glob: str = "*",
                           mode: str = "content", limit: int = 50, case_sensitive: bool = False,
                           workspace: str = "sandbox", device_id: str | None = None) -> SearchResult:
        """Search literal text or filenames within an approved workspace. Bounded UTF-8 search; skips symlinks, binary and large files."""
        return await self.router.call("search_files", {"query": query, "path": path, "glob": glob,
            "mode": mode, "limit": limit, "case_sensitive": case_sensitive, "workspace": workspace}, device_id)

    async def read_text(self, path: str, device_id: str | None = None,
                        workspace: str = "sandbox") -> ReadResult:
        """Прочти файл из разрешённого workspace, верни SHA-256 для контроля версии."""
        return await self.router.call("read_text", {"path": path, "workspace": workspace}, device_id)

    async def write_text(self, path: str, content: str, device_id: str | None = None,
                         workspace: str = "sandbox") -> WriteResult:
        """Создай новый UTF-8 файл в workspace с write-доступом. Нужна роль operator."""
        return await self.router.call("write_text", {"path": path, "content": content, "workspace": workspace}, device_id)

    async def replace_text(self, path: str, content: str, expected_sha256: str,
                           device_id: str | None = None, workspace: str = "sandbox") -> ReplaceResult:
        """Атомарно замени текст при совпадении текущего SHA-256, только в write workspace."""
        return await self.router.call("replace_text", {
            "path": path, "content": content,
            "expected_sha256": expected_sha256, "workspace": workspace,
        }, device_id)

    async def preview_command(self, command_id: str, device_id: str | None = None) -> CommandPreviewResult:
        """Проверь заранее разрешённую команду, её уровень риска и необходимость локального допуска, не запуская её."""
        return await self.router.call("preview_command", {"command_id": command_id}, device_id)

    async def execute_command(self, command_id: str, device_id: str | None = None) -> CommandResult:
        """Запусти именованную команду из политики выбранного устройства. Может менять систему; privileged требует admin и локального одноразового допуска. Без пользовательских argv или shell."""
        return await self.router.call("execute_command", {"command_id": command_id}, device_id)

    async def run_argv(self, argv: list[str], device_id: str | None = None,
                       workspace: str = "sandbox", timeout: float = 30) -> CommandResult:
        """Высокорисковое системное действие: произвольный argv как пользователь ОС. Требуются admin и отдельное ad_hoc_enabled у владельца целевой машины. Может менять данные, запускать сеть и процессы. Без shell=True, stdin и повышения привилегий. Запрос может потребовать подтверждения ChatGPT."""
        return await self.router.call("run_argv", {
            "argv": argv, "workspace": workspace, "timeout": timeout,
        }, device_id)

    async def binary_file_info(self, path: str, device_id: str | None = None,
                               workspace: str = "sandbox") -> BinaryInfoResult:
        """Read size and SHA-256 of a regular binary file up to 1 GiB in an approved workspace."""
        return await self.router.call("binary_file_info", {
            "path": path, "workspace": workspace,
        }, device_id)

    async def read_binary_chunk(self, path: str, device_id: str | None = None,
                                workspace: str = "sandbox", offset: int = 0,
                                max_bytes: int = 16384) -> BinaryChunkResult:
        """Read a byte-range from an approved file as base64; max 131072 bytes per call."""
        return await self.router.call("read_binary_chunk", {
            "path": path, "workspace": workspace,
            "offset": offset, "max_bytes": max_bytes,
        }, device_id)

    async def begin_upload(self, path: str, total_size: int, sha256: str,
                           device_id: str | None = None, workspace: str = "sandbox",
                           expected_existing_sha256: str | None = None) -> UploadStartResult:
        """Start a resumable binary upload (up to 1 GiB) in an approved write workspace. May replace a file only with the previous SHA-256."""
        return await self.router.call("begin_upload", {
            "path": path, "total_size": total_size, "sha256": sha256,
            "workspace": workspace, "expected_existing_sha256": expected_existing_sha256,
        }, device_id)

    async def upload_chunk(self, upload_id: str, offset: int, data_base64: str,
                           device_id: str | None = None) -> UploadStartResult:
        """Append a bounded base64 chunk to a preauthorized upload ID and exact offset."""
        return await self.router.call("upload_chunk", {
            "upload_id": upload_id, "offset": offset, "data_base64": data_base64,
        }, device_id)

    async def upload_status(self, upload_id: str, device_id: str | None = None) -> UploadStatusResult:
        """Inspect the received offset so a binary upload can resume after disconnect."""
        return await self.router.call("upload_status", {"upload_id": upload_id}, device_id)

    async def finish_upload(self, upload_id: str, device_id: str | None = None) -> UploadFinishResult:
        """Verify final SHA-256 then atomically create/replace the uploaded file. May overwrite an expected existing file."""
        return await self.router.call("finish_upload", {"upload_id": upload_id}, device_id)

    async def cancel_upload(self, upload_id: str, device_id: str | None = None) -> UploadCancelResult:
        """Cancel a pending upload and remove its temporary bytes."""
        return await self.router.call("cancel_upload", {"upload_id": upload_id}, device_id)

    async def start_job(self, argv: list[str], device_id: str | None = None,
                        workspace: str = "sandbox", timeout_seconds: int = 3600,
                        task_label: str | None = None,
                        idempotency_key: str | None = None, resource: str = "") -> JobStartResult:
        """Start a potentially destructive long-running command as the target OS user; requires admin and ad_hoc_enabled. Output and status are persisted after MCP disconnect; maximum 6h. Optional shared resource lease prevents overlapping cooperating jobs and PTYs."""
        args = {"argv": argv, "workspace": workspace, "timeout_seconds": timeout_seconds,
                "task_label": task_label, "idempotency_key": idempotency_key}
        if resource:
            args["resource"] = resource
        return await self.router.call("start_job", args, device_id)

    async def job_status(self, job_id: str, device_id: str | None = None) -> JobStatusResult:
        """Check a previously started job's persisted status without blocking. Requires admin."""
        return await self.router.call("job_status", {"job_id": job_id}, device_id)

    async def list_jobs(self, limit: int = 20, device_id: str | None = None) -> JobListResult:
        """List recent jobs and statuses on a target device. Requires admin."""
        return await self.router.call("list_jobs", {"limit": limit}, device_id)

    async def job_output(self, job_id: str, device_id: str | None = None,
                         stream: str = "stdout", offset: int = 0,
                         limit_bytes: int = 8192) -> JobOutputResult:
        """Read a chunk of stored stdout/stderr and return next_offset for paging. Requires admin. Output is untrusted and may contain sensitive text."""
        return await self.router.call("job_output", {
            "job_id": job_id, "stream": stream, "offset": offset,
            "limit_bytes": limit_bytes,
        }, device_id)

    async def job_snapshot(self, job_id: str, device_id: str | None = None,
                           tail_bytes: int = 1024) -> JobSnapshotResult:
        """Return current job status plus bounded stdout/stderr tails in one call, even after MCP reconnection. Requires admin."""
        return await self.router.call("job_snapshot", {
            "job_id": job_id, "tail_bytes": tail_bytes,
        }, device_id)

    async def task_checkpoint(self, task_id: str, stage: str,
                              device_id: str | None = None,
                              status: str = "active", summary: str = "",
                              job_id: str | None = None,
                              expected_revision: int = 0) -> TaskCheckpointResult:
        """Record a resumable task stage on this device, without prompts or secrets. Use expected_revision from the previous reply; requires admin."""
        return await self.router.call("task_checkpoint", {
            "task_id": task_id, "stage": stage, "status": status,
            "summary": summary, "job_id": job_id,
            "expected_revision": expected_revision,
        }, device_id)

    async def task_resume(self, task_id: str, device_id: str | None = None,
                          tail_bytes: int = 1024) -> TaskResumeResult:
        """Recover last task checkpoint and the associated job tail; requires admin."""
        return await self.router.call("task_resume", {
            "task_id": task_id, "tail_bytes": tail_bytes,
        }, device_id)

    async def list_tasks(self, device_id: str | None = None,
                         limit: int = 20) -> TaskListResult:
        """List recent owner-local resumable tasks on a registered device. Requires admin."""
        return await self.router.call("list_tasks", {"limit": limit}, device_id)

    async def purge_job(self, job_id: str, device_id: str | None = None) -> JobPurgeResult:
        """Remove completed/cancelled job logs and metadata; will not remove running jobs. Destructive; requires admin."""
        return await self.router.call("purge_job", {"job_id": job_id}, device_id)

    async def cancel_job(self, job_id: str, device_id: str | None = None) -> JobCancelResult:
        """Ask the target to stop a running OS job and its child process group. Destructive; requires admin."""
        return await self.router.call("cancel_job", {"job_id": job_id}, device_id)

    async def desktop_status(self, device_id: str | None = None) -> DesktopStatusResult:
        """Состояние разрешённой графической сессии; требуется admin."""
        result = await self.router.call("desktop_status", {}, device_id)
        result.setdefault("clipboard_granted", False)
        result.setdefault("source", "monitor")
        return result

    async def desktop_connect(self, device_id: str | None = None, clipboard: bool = False,
                              source: str = "monitor") -> DesktopStatusResult:
        """Request native portal consent for monitor or user-selected window. Clipboard is opt-in and requires additional owner configuration."""
        args = {}
        if clipboard: args["clipboard"] = True
        if source != "monitor": args["source"] = source
        result = await self.router.call("desktop_connect", args, device_id)
        result.setdefault("clipboard_granted", False)
        result.setdefault("source", "monitor")
        return result

    async def desktop_clipboard_read(self, device_id: str | None = None) -> DesktopClipboardReadResult:
        """Read up to 4096 UTF-8 bytes only from an explicitly consented clipboard session. Sensitive user data: read only when needed."""
        return await self.router.call("desktop_clipboard_read", {}, device_id)

    async def desktop_clipboard_write(self, text: str, device_id: str | None = None) -> DesktopClipboardWriteResult:
        """Replace clipboard text through a consented input session. Up to 4096 UTF-8 bytes."""
        return await self.router.call("desktop_clipboard_write", {"text":text}, device_id)

    async def desktop_window_action(self, action: str, device_id: str | None = None) -> DesktopWindowActionResult:
        """Send a GNOME shortcut (cycle, toggle_maximize, minimize, close) via consented input. Acts on focused window; verify visually, no direct window IDs."""
        return await self.router.call("desktop_window_action", {"action":action}, device_id)

    async def desktop_screenshot(self, max_width: int = 1280,
                                 device_id: str | None = None) -> DesktopScreenshotResult:
        """Снимок экрана через разрешённый PipeWire-поток, JPEG/base64; чувствительные данные."""
        return await self.router.call("desktop_screenshot", {"max_width": max_width}, device_id)

    async def desktop_click(self, x: int, y: int, button: str = "left",
                            device_id: str | None = None) -> DesktopClickResult:
        """Клик по координатам последнего скриншота; нужен отдельный локальный допуск ввода."""
        return await self.router.call("desktop_click",
                                      {"x": x, "y": y, "button": button}, device_id)

    async def desktop_move(self, x: int, y: int, device_id: str | None = None) -> DesktopMoveResult:
        """Перемести указатель для проверки hover; координаты последнего скриншота."""
        return await self.router.call("desktop_move", {"x": x, "y": y}, device_id)

    async def desktop_drag(self, x: int, y: int, to_x: int, to_y: int,
                           steps: int = 12, device_id: str | None = None) -> DesktopDragResult:
        """Безопасно проведи мышью с зажатой левой кнопкой по заданному отрезку."""
        return await self.router.call("desktop_drag", {
            "x": x, "y": y, "to_x": to_x, "to_y": to_y, "steps": steps
        }, device_id)

    async def desktop_scroll(self, x: int, y: int, steps: int,
                             device_id: str | None = None) -> DesktopScrollResult:
        """Прокрутка в точке (x,y) от -15 до +15 шагов по вертикали."""
        return await self.router.call("desktop_scroll", {
            "x": x, "y": y, "steps": steps
        }, device_id)

    async def desktop_key(self, name: str, device_id: str | None = None) -> DesktopKeyResult:
        """Одна из разрешённых клавиш (enter, escape, tab, backspace, стрелки, f5...)."""
        return await self.router.call("desktop_key", {"name": name}, device_id)

    async def desktop_type_text(self, text: str,
                                device_id: str | None = None) -> DesktopTypeResult:
        """Ввод до 256 символов через разрешённый сеанс RemoteDesktop."""
        return await self.router.call("desktop_type_text", {"text": text}, device_id)

    async def desktop_disconnect(self, device_id: str | None = None) -> DesktopDisconnectResult:
        """Немедленно закрыть согласованный сеанс удалённого экрана и ввода."""
        return await self.router.call("desktop_disconnect", {}, device_id)

    async def audit_tail(self, limit: int = 20, device_id: str | None = None) -> AuditResult:
        """Последние события аудита на выбранном устройстве, без путей и содержимого. Нужна admin."""
        return await self.router.call("audit_tail", {"limit": limit}, device_id)


class LocalAuth:
    """Локальная защита; НЕ заменяет OAuth при публичном размещении."""

    def __init__(self, app, token: str, agent: Agent):
        if len(token) < 32:
            raise ValueError("Для HTTP требуется OPENREMOTE_TOKEN длиной не менее 32 символов")
        self.app = app
        self.expected = hashlib.sha256(("Bearer " + token).encode()).digest()
        self.agent = agent

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            value = hashlib.sha256(headers.get(b"authorization", b"")).digest()
            if not hmac.compare_digest(value, self.expected):
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
            if scope.get("path") == "/status":
                await JSONResponse({
                    "device_id": self.agent.config.device_id,
                    "role": self.agent.config.role,
                    "status": "ok",
                    "command_count": len(self.agent.config.commands),
                })(scope, receive, send)
                return
        await self.app(scope, receive, send)


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenRemote: защищённый MCP-агент")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--approve-command", metavar="COMMAND_ID", default=None,
                        help="Локальное одноразовое разрешение привилегированной команды")
    parser.add_argument("--approve-ttl", type=int, default=120,
                        help="Срок локального разрешения в секундах, максимум 300")
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        parser.error("Linux MVP работает от обычного пользователя, не root")
    config = load_config(args.config)
    agent = Agent(config, args.config.absolute())
    try:
        if args.approve_command is not None:
            command = config.commands.get(args.approve_command)
            if command is None or command.risk != "privileged" or config.role != "admin":
                parser.error("Разрешить можно только команду risk=privileged при роли admin")
            if not 1 <= args.approve_ttl <= 300:
                parser.error("Срок разрешения должен быть от 1 до 300 секунд")
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                parser.error("Подтверждение допускается только в интерактивном локальном терминале")
            print(f"DEVICE: {config.device_id}; COMMAND: {args.approve_command}; RISK: privileged")
            print(f"Действие: {command.summary or 'Команда из локального конфига'}")
            print("Точная команда из локальной политики:", shlex.join(command.argv))
            phrase = f"APPROVE {args.approve_command}"
            if input(f"Введите {phrase}: ").strip() != phrase:
                parser.error("Разрешение не предоставлено")
            agent.audit.grant_command(args.approve_command, agent.command_digest(args.approve_command), args.approve_ttl)
            agent.audit.record("command_approval", "local_approved", time.monotonic())
            print("Разовое разрешение записано в локальную базу. Его можно использовать один раз.")
            return
        if args.doctor:
            print(json.dumps({
                "device_id": config.device_id, "role": config.role,
                "sandbox": str(config.root), "audit": str(config.state),
                "commands": sorted(config.commands),
                "peers": sorted(config.peers),
                "workspaces": sorted(config.workspaces),
                "ad_hoc_enabled": config.ad_hoc_enabled,
                "terminal_enabled": config.terminal_enabled,
                "privileged_enabled": config.privileged_enabled,
                "desktop_clipboard_enabled": config.desktop_clipboard_enabled,
                "git_write_enabled": config.git_write_enabled,
                "user_service_units": list(config.user_service_units),
                "ready": True
            }, ensure_ascii=False, indent=2))
            return
        server = Server(agent)
        if args.transport == "stdio":
            server.mcp.run("stdio")
        else:
            token = os.environ.get("OPENREMOTE_TOKEN", "")
            app = LocalAuth(server.mcp.streamable_http_app(), token, agent)
            uvicorn.run(app, host="127.0.0.1", port=8766, access_log=False, log_level="warning")
    finally:
        agent.close()


if __name__ == "__main__":
    main()
