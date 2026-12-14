"""Detached Linux PTY worker. Private state and a same-UID local socket."""
from __future__ import annotations
import base64
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import signal
import socket
import struct
import sys
import termios
import time
from .jobs import atomic_json, pid_start
from .resources import shared_lease

CAPACITY = 512 * 1024
MAX_CHUNK = 16384

def socket_name(folder):
    import hashlib
    return "\0openremote-pty-" + hashlib.sha256(os.fsencode(folder)).hexdigest()

def read_output(ring, end, offset, limit):
    base = end - len(ring)
    requested = max(base, end-limit) if offset == -1 else offset
    start = min(end, max(base, requested))
    data = bytes(ring[start-base:start-base+limit])
    return {"text": data.decode("utf-8", "replace"),
            "data_base64": base64.b64encode(data).decode("ascii"),
            "offset": start, "next_offset": start+len(data),
            "end_offset": end, "truncated": requested < base}

def serve(folder):
    request = json.loads((folder/"request.json").read_text())
    status = {"terminal_id": folder.name, "state": "starting",
              "worker_pid": os.getpid(), "worker_start": pid_start(os.getpid()),
              "resource": request["resource"], "exit_code": None}
    ring = bytearray()
    end = 0
    child = None
    master = None
    listener = None
    closing = False
    close_at = None
    deadline = time.monotonic() + request["timeout"]
    def append(data):
        nonlocal end
        ring.extend(data)
        end += len(data)
        if len(ring) > CAPACITY:
            del ring[:-CAPACITY]
    def resize(rows, cols):
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    def request_close():
        nonlocal closing, close_at
        if closing:
            return
        closing, close_at = True, time.monotonic()
        status["state"] = "closing"
        atomic_json(folder/"status.json", status)
        try:
            foreground = os.tcgetpgrp(master)
            if foreground > 0 and os.getsid(foreground) == child:
                os.killpg(foreground, signal.SIGHUP)
        except OSError:
            pass
        try:
            os.killpg(child, signal.SIGHUP)
        except OSError:
            pass
    try:
        with shared_lease(request["resource"]):
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(socket_name(folder))
            listener.listen(8)
            child, master = pty.fork()
            if child == 0:
                try:
                    listener.close()
                    os.chdir(request["cwd"])
                    env = {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin",
                           "LANG": "C.UTF-8", "TERM": "xterm-256color"}
                    os.execve(request["argv"][0], request["argv"], env)
                except BaseException:
                    os._exit(127)
            os.set_blocking(master, False)
            resize(request["rows"], request["cols"])
            status.update(state="running", child_pid=child)
            atomic_json(folder/"status.json", status)
            (folder/"request.json").unlink()
            eof = False
            while True:
                if time.monotonic() >= deadline:
                    request_close()
                if closing and time.monotonic()-close_at >= 2:
                    try:
                        os.killpg(child, signal.SIGKILL)
                    except OSError:
                        pass
                ready, _, _ = select.select([listener] + ([] if eof else [master]), [], [], 0.1)
                if master in ready:
                    try:
                        data = os.read(master, MAX_CHUNK)
                        if data: append(data)
                        else: eof = True
                    except OSError as exc:
                        if exc.errno == errno.EIO: eof = True
                        elif exc.errno != errno.EAGAIN: raise
                if listener in ready:
                    conn, _ = listener.accept()
                    with conn:
                        conn.settimeout(0.3)
                        try:
                            _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                            if uid != os.getuid(): continue
                            raw = conn.makefile("rb").readline(32769)
                            if len(raw) > 32768: raise ValueError("Request too large")
                            req = json.loads(raw)
                            op = req["op"]
                            if op == "read":
                                result = read_output(ring, end, req["offset"], req["limit"])
                            elif op == "write" and not closing:
                                data = base64.b64decode(req["data"], validate=True)
                                if len(data) > 8192: raise ValueError("Input too large")
                                try: written = os.write(master, data)
                                except BlockingIOError: written = 0
                                result = {"written": written}
                            elif op == "resize" and not closing:
                                resize(req["rows"], req["cols"])
                                result = {"rows": req["rows"], "cols": req["cols"]}
                            elif op == "close":
                                request_close()
                                result = {"state": "closing"}
                            else: raise ValueError("Invalid terminal operation")
                            conn.sendall(json.dumps({"result": result}).encode()+b"\n")
                        except (OSError, ValueError, KeyError, TypeError):
                            try: conn.sendall(b'{"error":"Terminal request failed"}\n')
                            except OSError: pass
                pid, code = os.waitpid(child, os.WNOHANG)
                if pid:
                    child = None
                    status["exit_code"] = os.waitstatus_to_exitcode(code)
                    for _ in range(128):
                        try:
                            data = os.read(master, MAX_CHUNK)
                            if not data: break
                            append(data)
                        except OSError: break
                    break
            status["state"] = "closed" if closing else "exited"
    except BaseException as exc:
        status["state"] = "failed"
        status["error"] = "resource_busy" if isinstance(exc, TimeoutError) else "terminal_worker_failed"
    finally:
        if master is not None: os.close(master)
        if child:
            try: os.killpg(child, signal.SIGKILL)
            except OSError: pass
            try: os.waitpid(child, 0)
            except OSError: pass
        if listener is not None: listener.close()
        atomic_json(folder/"output.json", {"data": base64.b64encode(ring).decode("ascii"), "end": end})
        atomic_json(folder/"status.json", status)
        (folder/"request.json").unlink(missing_ok=True)

if __name__ == "__main__":
    serve(Path(sys.argv[1]))
