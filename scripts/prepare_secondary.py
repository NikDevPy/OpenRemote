#!/usr/bin/env python3
"""Create an independent, initially read-only OpenRemote profile; never copy secrets."""
import argparse
import json
import os
from pathlib import Path

def prepare(home: Path, device_id: str = "terra-secondary") -> Path:
    config = home / ".config/openremote-agent-secondary"
    root = home / ".local/share/openremote-agent-secondary/sandbox"
    state = home / ".local/state/openremote-agent-secondary"
    for path in (config, root.parent, state):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Existing secondary path: {path}")
    os.umask(0o077)
    for path in (config, root, state):
        path.mkdir(mode=0o700, parents=True, exist_ok=False)
    data = {"device_id": device_id, "root": str(root), "state": str(state),
            "role": "viewer", "ad_hoc_enabled": False, "desktop_enabled": False,
            "desktop_input_enabled": False, "terminal_enabled": False, "commands": {}, "peers": {}, "workspaces": {}}
    target = config / "agent.json"
    with target.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    return target

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device-id", default="terra-secondary")
    args = parser.parse_args()
    if not __import__("re").fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", args.device_id):
        parser.error("invalid device ID")
    print(prepare(Path.home(), args.device_id))
