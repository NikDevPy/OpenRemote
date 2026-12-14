"""Persistent PTY sessions; independent of one MCP connection."""
from __future__ import annotations
import base64
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import time
import threading
import uuid
from .jobs import atomic_json, pid_start
from .resources import normalize_resource
from .terminal_worker import socket_name, read_output, MAX_CHUNK, CAPACITY

ID = re.compile(r"[a-f0-9]{32}\Z")
ACTIVE = {"starting", "running", "closing"}
MAX_SESSIONS = 4
MAX_RETAINED = 32

def private_dir(path):
    try:
        st = path.lstat()
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077
    except OSError:
        return False

def size_check(rows, cols):
    if not 2 <= rows <= 200 or not 10 <= cols <= 400:
        raise ValueError("Invalid terminal size")

class Terminals:
    def __init__(self, state, coordinator):
        self.root = state / "terminals"
        self.root.mkdir(mode=0o700, exist_ok=True)
        if not private_dir(self.root):
            raise ValueError("Terminal state must be private")
        self.coordinator = coordinator

    def folder(self, terminal_id):
        if not isinstance(terminal_id, str) or not ID.fullmatch(terminal_id):
            raise ValueError("Invalid terminal ID")
        p = self.root / terminal_id
        if not private_dir(p):
            raise ValueError("Unknown terminal ID")
        return p

    def _status(self, p):
        s = json.loads((p/"status.json").read_text())
        if s["state"] in ACTIVE:
            pid = s.get("worker_pid")
            alive = pid_start(pid) if pid else None
            if pid and (alive is None or alive != s.get("worker_start")):
                s.update(state="lost", error="terminal_worker_unavailable")
            elif not pid and time.time() - s.get("created", 0) > 10:
                s.update(state="lost", error="terminal_worker_not_started")
        for key in ("error", "worker_pid", "child_pid"):
            s.setdefault(key, None)
        return s

    def status(self, terminal_id):
        return self._status(self.folder(terminal_id))

    def list(self):
        result = []
        for p in self.root.iterdir():
            if ID.fullmatch(p.name) and private_dir(p):
                try:
                    result.append(self._status(p))
                except (OSError, ValueError):
                    continue
        return {"terminals": sorted(result,key=lambda s:s["terminal_id"])}

    def start(self, argv, cwd, rows=24, cols=80, timeout=3600, resource=""):
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 40 or
                not all(isinstance(a, str) and a and "\0" not in a for a in argv) or
                not os.path.isabs(argv[0]) or sum(map(len, argv)) > 8192):
            raise ValueError("Absolute executable and 1–40 nonempty argv elements required")
        size_check(rows, cols)
        if not 10 <= timeout <= 21600:
            raise ValueError("Terminal timeout must be 10–21600 seconds")
        resource = normalize_resource(resource)
        with self.coordinator.lock("terminal", "admission"):
            statuses = self.list()["terminals"]
            if len(statuses) >= MAX_RETAINED:
                raise ValueError("Terminal history full; purge finished sessions")
            if sum(s["state"] in ACTIVE for s in statuses) >= MAX_SESSIONS:
                raise ValueError("Terminal capacity reached")
            p = self.root / uuid.uuid4().hex
            p.mkdir(mode=0o700)
            atomic_json(p/"status.json", {"terminal_id": p.name, "state":"starting",
                        "created":time.time(), "exit_code":None, "resource":resource})
            atomic_json(p/"request.json", {"argv":argv, "cwd":str(cwd), "rows":rows,
                        "cols":cols,"timeout":timeout,"resource":resource})
            try:
                worker = subprocess.Popen([sys.executable,"-m","openremote_agent.terminal_worker",str(p)],
                    cwd=str(Path(__file__).resolve().parents[1]),
                    env={"HOME":os.path.expanduser("~"), "PATH":"/usr/bin:/bin",
                         "LANG":"C.UTF-8","PYTHONPATH":str(Path(__file__).resolve().parents[1])},
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True, close_fds=True)
            except OSError:
                (p/"request.json").unlink(missing_ok=True)
                atomic_json(p/"status.json", {"terminal_id":p.name,"state":"failed",
                            "error":"terminal_spawn_failed","resource":resource,"exit_code":None})
                return self._status(p)
            threading.Thread(target=worker.wait, daemon=True).start()
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                s = self._status(p)
                if s["state"] != "starting":
                    return s
                if worker.poll() is not None:
                    (p/"request.json").unlink(missing_ok=True)
                    s.update(state="failed",error="terminal_worker_start_failed")
                    atomic_json(p/"status.json",s)
                    return s
                time.sleep(0.025)
            return self._status(p)

    def _rpc(self, p, req):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.settimeout(2)
            conn.connect(socket_name(p))
            _, uid, _ = struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid != os.getuid():
                raise PermissionError("Terminal socket owner mismatch")
            conn.sendall(json.dumps(req).encode()+b"\n")
            raw = conn.makefile("rb").readline(200000)
            response = json.loads(raw)
            if "result" not in response:
                raise ValueError("Terminal operation unavailable")
            return response["result"]

    def read(self, terminal_id, offset=-1, limit=4096):
        if not -1 <= offset or not 1 <= limit <= MAX_CHUNK:
            raise ValueError("Invalid terminal output range")
        p = self.folder(terminal_id)
        s = self._status(p)
        if s["state"] in ACTIVE:
            try:
                return self._rpc(p,{"op":"read","offset":offset,"limit":limit})
            except (OSError,ValueError):
                s = self._status(p)
                if s["state"] in ACTIVE:
                    raise ValueError("Terminal is starting or busy; retry read") from None
        try:
            snapshot = json.loads((p/"output.json").read_text())
            data = base64.b64decode(snapshot["data"],validate=True)
            if len(data)>CAPACITY: raise ValueError("Invalid terminal snapshot")
        except FileNotFoundError:
            raise ValueError("Terminal output unavailable") from None
        return read_output(data,snapshot["end"],offset,limit)

    def write(self, terminal_id, text):
        return self.write_bytes(terminal_id,base64.b64encode(text.encode("utf-8")).decode())

    def write_bytes(self, terminal_id, data_base64):
        if not isinstance(data_base64,str) or len(data_base64)>10924:
            raise ValueError("Invalid terminal input")
        data = base64.b64decode(data_base64,validate=True)
        if not 1 <= len(data) <= 8192:
            raise ValueError("Terminal input must contain 1–8192 bytes")
        return self._rpc(self.folder(terminal_id),{"op":"write","data":base64.b64encode(data).decode()})

    def resize(self, terminal_id, rows, cols):
        size_check(rows,cols)
        return self._rpc(self.folder(terminal_id),{"op":"resize","rows":rows,"cols":cols})

    def close(self, terminal_id):
        p = self.folder(terminal_id)
        s = self._status(p)
        if s["state"] not in ACTIVE:
            return {"state":s["state"]}
        return self._rpc(p,{"op":"close"})

    def purge(self, terminal_id):
        with self.coordinator.lock("terminal","admission"):
            p = self.folder(terminal_id)
            if self._status(p)["state"] in ACTIVE:
                raise ValueError("Close active terminal before purge")
            shutil.rmtree(p)
            return {"purged":True}
