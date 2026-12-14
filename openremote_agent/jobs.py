"""Durable, device-local process jobs, independent from an MCP stdio connection.

Jobs run with the agent's OS identity. They are NOT a privilege boundary.
"""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import uuid

JOB_ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_JOB_SECONDS = 21600
MAX_OUTPUT_CHUNK = 16384
MAX_ACTIVE_JOBS = 8
MAX_STORED_JOBS = 250
ARCHIVE_HIGH_WATER = 225
ARCHIVE_TARGET = 150
_ARCHIVE_BATCH = re.compile(r"[0-9]{8}T[0-9]{6}Z\Z")


class JobAdmissionError(ValueError):
    """Safe, actionable admission failure; never includes argv or private paths."""


def atomic_json(path: Path, value: dict) -> None:
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def pid_start(pid: int) -> str | None:
    """Linux /proc starttime prevents signalling a recycled PID."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        data = Path(f"/proc/{pid}/stat").read_text()
        fields = data[data.rfind(") ") + 2:].split()
        return fields[19]
    except (OSError, IndexError, ValueError):
        return None


class Jobs:
    def __init__(self, state: Path, coordinator=None):
        from .coordination import Coordinator
        self.coordinator = coordinator or Coordinator(state)
        self.root = state / "jobs"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = self.root.lstat()
        if (self.root.is_symlink() or not stat.S_ISDIR(st.st_mode) or
                st.st_uid != os.getuid() or st.st_mode & 0o077):
            raise ValueError("Job state must be a private owner-only directory")

    @staticmethod
    def _private_dir(path: Path) -> bool:
        try:
            st = path.lstat()
            return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077
        except FileNotFoundError:
            return False

    def _archives(self, create: bool = False):
        root = self.root.parent / "jobs-archive"
        if create:
            root.mkdir(mode=0o700, exist_ok=True)
        if not root.exists() and not root.is_symlink():
            return []
        if not self._private_dir(root):
            raise JobAdmissionError("Job archive must be a private owner-only directory")
        # Also recognize archives created manually by the previous maintenance run.
        return [root] + [p for p in root.iterdir()
                         if _ARCHIVE_BATCH.fullmatch(p.name) and self._private_dir(p)]

    def _archived_folders(self):
        for root in self._archives():
            yield from (p for p in root.iterdir()
                        if JOB_ID.fullmatch(p.name) and self._private_dir(p))

    def _folder(self, job_id: str) -> Path:
        if not isinstance(job_id, str) or JOB_ID.fullmatch(job_id) is None:
            raise ValueError("Invalid job ID")
        folder = self.root / job_id
        if self._private_dir(folder):
            return folder
        for root in self._archives():
            folder = root / job_id
            if self._private_dir(folder):
                return folder
        raise ValueError("Unknown job ID")

    def _archive_finished(self, previous: list[Path], target: int) -> list[Path]:
        """Admission lock held. Move only complete, unreferenced private records."""
        refs = set()
        checkpoints = self.root.parent / "checkpoints"
        if checkpoints.exists():
            if not self._private_dir(checkpoints):
                raise JobAdmissionError("Invalid checkpoint storage; automatic archiving stopped")
            for f in checkpoints.glob("*.json"):
                try:
                    record = self._load(f)
                    if record.get("job_id"):
                        refs.add(record["job_id"])
                except (ValueError, OSError, TypeError, AttributeError):
                    raise JobAdmissionError("Unreadable checkpoint; automatic archiving stopped") from None
        candidates = []
        allowed = {"meta.json", "result.json", "stdout.log", "stderr.log", "spec.json", "cancel"}
        for p in previous:
            if p.name in refs or not self._private_dir(p):
                continue
            try:
                meta = self._load(p / "meta.json")
                result = self._load(p / "result.json")
                if result.get("status") not in {"completed", "failed", "cancelled", "timed_out", "spawn_error", "worker_error", "resource_busy"}:
                    continue
                if any(f.name not in allowed or f.is_symlink() or not f.is_file() for f in p.iterdir()):
                    continue
                candidates.append((int(meta["started_at"]), p))
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                continue
        if not candidates:
            return previous
        root = self._archives(create=True)[0]
        moved = set()
        for _, p in sorted(candidates)[:max(0, len(previous)-target)]:
            if any((r / p.name).exists() or (r / p.name).is_symlink() for r in self._archives()):
                continue
            os.rename(p, root / p.name)
            moved.add(p.name)
        return [p for p in previous if p.name not in moved]

    @staticmethod
    def _load(path: Path) -> dict:
        if path.is_symlink():
            raise ValueError("Invalid job metadata")
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _alive(meta: dict) -> bool:
        return pid_start(meta.get("worker_pid", -1)) == meta.get("worker_start_ticks")

    def start(self, argv: list[str], cwd: str, timeout_seconds: int = 3600,
              task_label: str | None = None,
              idempotency_key: str | None = None, resource: str = "") -> dict:
        """Admit one background job atomically across concurrent MCP processes.

        Caller-provided labels are organizational only, not authenticated chat
        identity. Idempotency keys protect against retries and duplicate starts.
        """
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 40 or
                not all(isinstance(arg, str) and arg and "\x00" not in arg for arg in argv) or
                sum(map(len, argv)) > 8192 or not os.path.isabs(argv[0])):
            raise JobAdmissionError("Need an absolute executable and 1–40 bounded argv")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= MAX_JOB_SECONDS:
            raise JobAdmissionError("Job timeout must be 1–21600 seconds")
        if not os.path.isdir(cwd):
            raise JobAdmissionError("Working directory missing")
        if task_label is not None and (not isinstance(task_label, str)
                or len(task_label) > 64 or not task_label
                or not all(c.isprintable() for c in task_label)):
            raise JobAdmissionError("Task label must be 1–64 printable characters")
        if idempotency_key is not None and (not isinstance(idempotency_key, str)
                or not re.fullmatch(r"[a-zA-Z0-9_.:-]{8,128}", idempotency_key)):
            raise JobAdmissionError("Idempotency key must be 8–128 safe characters")
        from .resources import normalize_resource
        resource = normalize_resource(resource)
        key_hash = (hashlib.sha256(idempotency_key.encode()).hexdigest()
                    if idempotency_key else None)
        fingerprint = hashlib.sha256(json.dumps(
            [argv, cwd, timeout_seconds, task_label] + ([resource] if resource else []),
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

        with self.coordinator.lock("jobs", "admission", timeout=5):
            previous = [p for p in self.root.iterdir()
                        if p.is_dir() and JOB_ID.fullmatch(p.name)]
            if key_hash is not None:
                for p in [*previous, *self._archived_folders()]:
                    try:
                        info = self._load(p / "meta.json")
                    except (OSError, ValueError):
                        continue
                    if info.get("idempotency_hash") == key_hash:
                        if info.get("request_fingerprint") != fingerprint:
                            raise JobAdmissionError("Idempotency key already belongs to a different command")
                        return {"job_id": p.name,
                                "status": self._status_unlocked(p.name)["status"],
                                "timeout_seconds": info["timeout_seconds"],
                                "task_label": info.get("task_label"),
                                "reused": True}
            if len(previous) >= min(ARCHIVE_HIGH_WATER, MAX_STORED_JOBS):
                previous = self._archive_finished(previous, min(ARCHIVE_TARGET, max(0, MAX_STORED_JOBS-1)))
            if len(previous) >= MAX_STORED_JOBS:
                raise JobAdmissionError("Job history is full; no archivable completed jobs. Retain checkpoints or explicitly remove obsolete records.")
            active = 0
            for previous_folder in previous:
                try:
                    meta = self._load(previous_folder / "meta.json")
                    if not (previous_folder / "result.json").exists() and self._alive(meta):
                        active += 1
                except (ValueError, OSError):
                    continue
            if active >= MAX_ACTIVE_JOBS:
                raise JobAdmissionError("Too many active jobs; wait or cancel a job")
            job_id = uuid.uuid4().hex
            folder = self.root / job_id
            folder.mkdir(mode=0o700)
            spec = {"argv": argv, "cwd": cwd, "timeout_seconds": timeout_seconds, "resource": resource}
            atomic_json(folder / "spec.json", spec)
            try:
                # Detached worker survives its caller's MCP/SSH connection.
                devnull = os.open(os.devnull, os.O_RDWR)
                try:
                    pid = os.posix_spawn(
                        sys.executable,
                        [sys.executable, "-m", "openremote_agent.job_worker", str(folder)],
                        {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"), "LANG": "C.UTF-8",
                         "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
                        file_actions=[
                            (os.POSIX_SPAWN_DUP2, devnull, 0),
                            (os.POSIX_SPAWN_DUP2, devnull, 1),
                            (os.POSIX_SPAWN_DUP2, devnull, 2),
                            (os.POSIX_SPAWN_CLOSE, devnull),
                        ],
                        setsid=True,
                    )
                finally:
                    os.close(devnull)
                ticks = pid_start(pid)
                meta = {"job_id": job_id, "worker_pid": pid,
                        "worker_start_ticks": ticks,
                        "started_at": int(time.time()),
                        "timeout_seconds": timeout_seconds, "task_label": task_label,
                        "idempotency_hash": key_hash, "request_fingerprint": fingerprint}
                atomic_json(folder / "meta.json", meta)
                return {"job_id": job_id, "status": "starting",
                        "timeout_seconds": timeout_seconds,
                        "task_label": task_label, "reused": False}
            except BaseException:
                for item in folder.iterdir():
                    item.unlink()
                folder.rmdir()
                raise

    def status(self, job_id: str) -> dict:
        with self.coordinator.lock("jobs", "admission", timeout=5):
            return self._status_unlocked(job_id)

    def _status_unlocked(self, job_id: str) -> dict:
        folder = self._folder(job_id)
        meta = self._load(folder / "meta.json")
        result_path = folder / "result.json"
        if result_path.exists():
            result = self._load(result_path)
            status = result["status"]
            exit_code = result.get("exit_code")
        elif self._alive(meta):
            status = "cancelling" if (folder / "cancel").exists() else "running"
            exit_code = None
        else:
            status = "cancelled" if (folder / "cancel").exists() else "interrupted"
            exit_code = None
        return {
            "job_id": job_id, "status": status, "exit_code": exit_code,
            "task_label": meta.get("task_label"),
            "started_at": meta["started_at"], "timeout_seconds": meta["timeout_seconds"],
            "stdout_bytes": (folder / "stdout.log").stat().st_size if (folder / "stdout.log").exists() else 0,
            "stderr_bytes": (folder / "stderr.log").stat().st_size if (folder / "stderr.log").exists() else 0,
            "stdout_truncated": bool(self._load(result_path).get("stdout_truncated")) if result_path.exists() else False,
            "stderr_truncated": bool(self._load(result_path).get("stderr_truncated")) if result_path.exists() else False,
        }

    def list(self, limit: int = 20) -> dict:
        with self.coordinator.lock("jobs", "admission", timeout=5):
            return self._list_unlocked(limit)

    def _list_unlocked(self, limit: int = 20) -> dict:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Limit must be 1–50")
        ids = sorted((x for x in self.root.iterdir() if x.is_dir() and JOB_ID.fullmatch(x.name)),
                     key=lambda p: p.stat().st_mtime, reverse=True)
        result = []
        for p in ids[:limit]:
            try:
                result.append(self._status_unlocked(p.name))
            except (OSError, ValueError):
                continue
        return {"jobs": result}

    def output(self, job_id: str, stream: str = "stdout", offset: int = 0,
               limit_bytes: int = 8192) -> dict:
        with self.coordinator.lock("jobs", "admission", timeout=5):
            return self._output_unlocked(job_id, stream, offset, limit_bytes)

    def _output_unlocked(self, job_id: str, stream: str = "stdout", offset: int = 0,
               limit_bytes: int = 8192) -> dict:
        folder = self._folder(job_id)
        if stream not in ("stdout", "stderr"):
            raise ValueError("Stream must be stdout or stderr")
        if type(offset) is not int or offset < 0 or type(limit_bytes) is not int or not 1 <= limit_bytes <= MAX_OUTPUT_CHUNK:
            raise ValueError("Invalid offset/limit")
        log = folder / (stream + ".log")
        fd = os.open(log, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK) if log.exists() else None
        if fd is None:
            return {"text": "", "next_offset": offset, "end_of_stream": False}
        try:
            os.lseek(fd, offset, os.SEEK_SET)
            chunk = os.read(fd, limit_bytes)
            size = os.fstat(fd).st_size
            return {"text": chunk.decode("utf-8", errors="replace"),
                    "next_offset": offset + len(chunk), "end_of_stream": offset + len(chunk) >= size}
        finally:
            os.close(fd)

    def purge(self, job_id: str) -> dict:
        with self.coordinator.lock("jobs", "admission", timeout=5):
            return self._purge_unlocked(job_id)

    def _purge_unlocked(self, job_id: str) -> dict:
        """Delete finished job metadata/logs (not arbitrary filesystem paths)."""
        folder = self._folder(job_id)
        status = self._status_unlocked(job_id)["status"]
        if status in ("running", "starting", "cancelling"):
            raise ValueError("Cancel/wait for the job before removing its logs")
        allowed = {"meta.json", "result.json", "stdout.log", "stderr.log", "spec.json", "cancel"}
        for item in folder.iterdir():
            if item.name not in allowed or item.is_symlink() or not item.is_file():
                raise ValueError("Unexpected file in private job directory; refusing purge")
        for item in folder.iterdir():
            item.unlink()
        folder.rmdir()
        return {"job_id": job_id, "removed": True}

    def cancel(self, job_id: str) -> dict:
        with self.coordinator.lock("jobs", "admission", timeout=5):
            return self._cancel_unlocked(job_id)

    def _cancel_unlocked(self, job_id: str) -> dict:
        folder = self._folder(job_id)
        meta = self._load(folder / "meta.json")
        current = self._status_unlocked(job_id)
        if current["status"] not in ("running", "cancelling"):
            return {"job_id": job_id, "status": current["status"], "signal_sent": False}
        marker = folder / "cancel"
        fd = os.open(marker, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        if self._alive(meta):
            # A pidfd pins the actual process, avoiding PID-reuse races between
            # checking /proc and signalling. Linux 5.3+ / Python 3.11+.
            try:
                pidfd = os.pidfd_open(meta["worker_pid"], 0)
                try:
                    if pid_start(meta["worker_pid"]) != meta["worker_start_ticks"]:
                        return {"job_id": job_id, "status": "interrupted", "signal_sent": False}
                    signal.pidfd_send_signal(pidfd, signal.SIGTERM)
                finally:
                    os.close(pidfd)
                return {"job_id": job_id, "status": "cancelling", "signal_sent": True}
            except ProcessLookupError:
                pass
        return {"job_id": job_id, "status": "interrupted", "signal_sent": False}
