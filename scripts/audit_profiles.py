#!/usr/bin/env python3
"""Read-only local preflight; never prints configuration contents or keys."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openremote_agent.config import load_config

def overlap(a,b):
    a,b=Path(a).resolve(),Path(b).resolve()
    return a==b or a.is_relative_to(b) or b.is_relative_to(a)

def audit(primary,secondary):
    a,b=load_config(primary),load_config(secondary)
    errors=[]
    if a.device_id==b.device_id:errors.append("duplicate_device_id")
    for p in (primary,secondary):
        st=p.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            errors.append("config_permissions:"+p.parent.name)
    for left in (a.root,a.state):
        for right in (b.root,b.state):
            if overlap(left,right):errors.append("state_or_root_overlap")
    for name,ws in b.workspaces.items():
        for left in (a.root,a.state,*[x.path for x in a.workspaces.values()]):
            if overlap(left,ws.path):errors.append("secondary_workspace_overlap:"+name)
    if b.role!="viewer" or b.ad_hoc_enabled or b.commands or b.peers or b.workspaces or any((
        b.desktop_enabled,b.desktop_input_enabled,b.desktop_clipboard_enabled,b.terminal_enabled,
        b.git_write_enabled,b.user_service_units,b.privileged_enabled,b.privileged_system_units,
        b.privileged_packages,b.privileged_apt_update,b.serial_ports,b.journal_units,
        b.docker_enabled,b.docker_containers,b.debug_commands)):
        errors.append("secondary_not_initial_viewer_policy")
    secondary_key=secondary.parent/"runtime-key"
    primary_key=primary.parent/"runtime-key"
    if secondary_key.exists() or secondary_key.is_symlink():
        st=secondary_key.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode) not in (0o400,0o600):
            errors.append("secondary_key_permissions")
        if primary_key.exists() and os.path.samefile(primary_key,secondary_key):
            errors.append("shared_key_inode")
    return {"preflight_ok":not errors,"errors":errors,"primary_device":a.device_id,
            "secondary_device":b.device_id,"secondary_role":b.role,
            "secondary_key_present":secondary_key.is_file() and not secondary_key.is_symlink(),
            "isolation":"application_policy_only_same_uid",
            "hosted_tunnel_verified":False}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--primary",type=Path,required=True)
    p.add_argument("--secondary",type=Path,required=True)
    args=p.parse_args()
    result=audit(args.primary,args.secondary)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["preflight_ok"] else 1)
