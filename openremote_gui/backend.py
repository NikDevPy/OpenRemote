"""Low-overhead local dashboard backend; never reads secrets or command argv.

No MCP/SSH polling in the periodic snapshot. Peer probes are explicit actions.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import shlex
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

from openremote_agent.config import load_config
from openremote_agent.jobs import pid_start


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Untrusted state file")
    return json.loads(path.read_text(encoding="utf-8"))


def _health(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Only loopback health URLs are allowed")
    if parsed.path != "/readyz" or parsed.username or parsed.password:
        raise ValueError("Invalid health endpoint")
    try:
        with urlopen(url, timeout=0.6) as response:
            return response.status == 200 and response.read(16).strip() == b"ready"
    except (OSError, TimeoutError, ValueError):
        return False


def _memory() -> str:
    try:
        mem = {}
        for row in Path("/proc/meminfo").read_text().splitlines():
            label, _, amount = row.partition(":")
            if label in ("MemTotal", "MemAvailable"):
                mem[label] = int(amount.strip().split()[0])
        return f"{(mem['MemTotal']-mem['MemAvailable']) / 1048576:.1f} / {mem['MemTotal']/1048576:.1f} GiB"
    except (OSError, ValueError, KeyError):
        return "Unavailable"


def _state_records(folder: Path, pattern: str, keys: tuple[str, ...]) -> list[dict]:
    """Local metadata only; never read logs, input, credentials or command argv."""
    if not folder.is_dir() or folder.is_symlink():
        return []
    result = []
    for path in sorted(folder.glob(pattern))[:32]:
        try:
            if path.parent.is_symlink():
                continue
            data = _read(path)
            result.append({k: data.get(k) for k in keys})
        except (OSError, ValueError, TypeError):
            continue
    return result


def _policy(config) -> dict:
    return {"ad_hoc": config.ad_hoc_enabled,
            "desktop": config.desktop_enabled,
            "desktop_input": config.desktop_input_enabled,
            "clipboard": config.desktop_clipboard_enabled,
            "terminal": config.terminal_enabled,
            "git_write": config.git_write_enabled,
            "user_services": bool(config.user_service_units),
            "privileged": config.privileged_enabled,
            "serial": bool(config.serial_ports) and config.terminal_enabled,
            "journal": bool(config.journal_units),
            "docker": config.docker_enabled,
            "debugger": bool(config.debug_commands) and config.terminal_enabled}


class Backend:
    def __init__(self, config_path: Path, health_url: str = "http://127.0.0.1:18767/readyz"):
        self.config_path = Path(config_path).expanduser().absolute()
        self.health_url = health_url

    def snapshot(self) -> dict:
        config = load_config(self.config_path)
        state = config.state
        jobs = []
        folder = state / "jobs"
        if folder.is_dir() and not folder.is_symlink():
            candidates = sorted(
                (p for p in folder.iterdir()
                 if p.is_dir() and not p.is_symlink() and len(p.name) == 32
                 and all(x in "0123456789abcdef" for x in p.name)),
                key=lambda p: p.stat().st_mtime,
                reverse=True)
            for entry in candidates[:30]:
                try:
                    meta = _read(entry / "meta.json")
                    result_file = entry / "result.json"
                    result = _read(result_file) if result_file.is_file() else {}
                    pid = meta.get("worker_pid")
                    alive = (isinstance(pid, int) and
                             pid_start(pid) == meta.get("worker_start_ticks"))
                    status = result.get("status") or ("running" if alive else "interrupted")
                    jobs.append({
                        "id": entry.name,
                        "label": str(meta.get("task_label") or "Unlabelled job")[:64],
                        "status": status,
                        "started": int(meta.get("started_at", 0)),
                        "stdout_bytes": (entry / "stdout.log").stat().st_size
                        if (entry / "stdout.log").is_file() else 0,
                        "stderr_bytes": (entry / "stderr.log").stat().st_size
                        if (entry / "stderr.log").is_file() else 0,
                    })
                except (OSError, ValueError, TypeError, KeyError):
                    continue
        uploads = []
        folder = state / "uploads"
        if folder.is_dir() and not folder.is_symlink():
            for manifest in list(folder.glob("*.json"))[:30]:
                try:
                    data = _read(manifest)
                    uploads.append({
                        "id": str(data.get("upload_id") or manifest.stem)[:32],
                        "name": Path(str(data.get("path") or "unnamed")).name[:80],
                        "received": max(0, int(data.get("received", 0))),
                        "total": max(0, int(data.get("total_size", 0))),
                    })
                except (OSError, ValueError, TypeError):
                    continue
        try:
            load = f"{os.getloadavg()[0]:.2f} / {os.cpu_count() or 1} cores"
        except OSError:
            load = "Unavailable"
        terminals = _state_records(state / "terminals", "*/status.json",
                                    ("terminal_id","state","exit_code","resource"))
        privileged = _state_records(state / "privileged", "*.json",
                                     ("request_id","action","state","exit_code","expires_at"))
        profiles = []
        current_ready = _health(self.health_url)
        conventional = Path.home()/".config"
        # Only the two conventional profiles, never scan arbitrary config files.
        for name, port in (("openremote-agent",18767),("openremote-agent-secondary",18768)):
            path = conventional/name/"agent.json"
            if name=="openremote-agent":
                import socket
                named = path.with_name(socket.gethostname().split(".",1)[0]+".json")
                # The live installation can use a hostname-specific profile.
                if named.is_file() and not named.is_symlink():
                    path=named
            if self.config_path.parent not in (conventional/"openremote-agent",conventional/"openremote-agent-secondary"):
                continue
            if not path.is_file() or path.is_symlink():
                continue
            try:
                profile = load_config(path)
                profiles.append({"name":name,"device_id":profile.device_id,
                    "role":profile.role,"selected":path==self.config_path,
                    "ready": current_ready if path==self.config_path else _health(f"http://127.0.0.1:{port}/readyz"),
                    "policy":_policy(profile)})
            except (OSError,ValueError,TypeError):
                profiles.append({"name":name,"device_id":"Unavailable","role":"unknown",
                    "selected":path==self.config_path,"ready":False,"policy":{}})
        workspace_access=[{"name":"sandbox","configured":"write"}]
        workspace_access.extend({"name":name,"configured":spec.access} for name,spec in sorted(config.workspaces.items()))
        for item in workspace_access:
            item["effective"]="read" if config.role=="viewer" else item["configured"]
        timing={"samples":0,"mean_ms":None}
        db=state/"audit.sqlite3"
        if db.is_file() and not db.is_symlink():
            import sqlite3
            try:
                from contextlib import closing
                with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as conn:
                    row=conn.execute("SELECT COUNT(*), AVG(duration_ms) FROM (SELECT duration_ms FROM audit ORDER BY rowid DESC LIMIT 100)").fetchone()
                    timing={"samples":row[0],"mean_ms":round(row[1],2) if row[1] is not None else None}
            except (OSError,sqlite3.Error):
                pass
        return {
            "workspace_access": workspace_access,
            "audit_timing": timing,
            "local_id": config.device_id,
            "role": config.role,
            "ad_hoc": config.ad_hoc_enabled,
            "peers": sorted(config.peers),
            "workspaces": len(config.workspaces) + 1,
            "tunnel_ready": current_ready,
            "load": load,
            "memory": _memory(),
            "jobs": jobs,
            "uploads": uploads,
            "profiles": profiles,
            "policy": _policy(config),
            "terminals": terminals,
            "privileged": privileged,
            "timestamp": time.time(),
        }

    def probe_peer(self, device_id: str) -> dict:
        """Verify a trusted configured peer on demand; never automatically."""
        config = load_config(self.config_path)
        peer = config.peers.get(device_id)
        if peer is None:
            raise ValueError("Device is not registered")
        command = shlex.join([
            peer.python, "-m", "openremote_agent.server",
            "--config", peer.config_path, "--doctor",
        ])
        result = subprocess.run(
            ["/usr/bin/ssh", "-T", "-q", "-o", "BatchMode=yes",
             "-o", "NumberOfPasswordPrompts=0",
             "-o", "StrictHostKeyChecking=yes",
             "-o", "ConnectTimeout=4", "-o", "ClearAllForwardings=yes",
             "-o", "ForwardAgent=no", "-o", "PermitLocalCommand=no",
             "-o", f"HostName={peer.host_name}", peer.target, command],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=8, check=False,
        )
        if result.returncode != 0 or len(result.stdout) > 8192:
            return {"device_id": device_id, "online": False,
                    "detail": "Agent did not answer"}
        try:
            data = json.loads(result.stdout)
            good = data.get("ready") is True and data.get("device_id") == device_id
            return {"device_id": device_id, "online": good,
                    "detail": "Agent verified" if good else "Identity/health mismatch"}
        except (ValueError, TypeError):
            return {"device_id": device_id, "online": False,
                    "detail": "Invalid agent response"}
