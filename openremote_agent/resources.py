"""Opt-in cooperative resource leases shared by profiles under one Linux UID."""
from __future__ import annotations
from contextlib import nullcontext
import os
from pathlib import Path
import re
import stat
from .coordination import Coordinator

RESOURCE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,255}\Z")

def normalize_resource(resource: str) -> str:
    if resource == "":
        return ""
    if not isinstance(resource,str) or not RESOURCE.fullmatch(resource):
        raise ValueError("Invalid resource name")
    if resource.startswith("serial:/dev/"):
        path = Path(resource[7:]).resolve()
        if not path.is_relative_to("/dev"):
            raise ValueError("Serial resource must resolve inside /dev")
        st = path.stat()
        if not stat.S_ISCHR(st.st_mode):
            raise ValueError("Serial resource must be a character device")
        return f"serial:{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}"
    return resource

def shared_lease(resource):
    if not resource:
        return nullcontext()
    root = Path("/run/user") / str(os.getuid()) / "openremote-resource-locks"
    parent = root.parent
    if not parent.is_dir() or parent.stat().st_uid != os.getuid():
        raise ValueError("No owner runtime directory for shared resource lease")
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError("Unsafe resource lock root")
    return Coordinator(root).lock("terminal-resource", resource, timeout=0.1)
