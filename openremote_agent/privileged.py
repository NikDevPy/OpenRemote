"""Local owner-reviewed privileged operations. No password crosses MCP."""
from __future__ import annotations
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import time
import uuid
from .jobs import atomic_json, pid_start
from .resources import shared_lease

ID=re.compile(r"[0-9a-f]{32}\Z")
ACTIVE={"pending_review","reviewing","authorizing_or_running","interrupted_unknown"}
TTL=300
MAX_RETAINED=64
PKEXEC="/usr/bin/pkexec"
ZENITY="/usr/bin/zenity"

def no_new_privileges():
    return "NoNewPrivs:\t1" in Path("/proc/self/status").read_text()

def root_binary(path):
    resolved=Path(path).resolve(strict=True)
    for p in (resolved,*resolved.parents):
        s=p.stat()
        if s.st_uid!=0 or s.st_mode&0o022:
            raise PermissionError("System executable path is not root-owned and protected")
    if not stat.S_ISREG(resolved.stat().st_mode):
        raise ValueError("Invalid system executable")
    return str(resolved)

def command(config, action, target):
    if not config.privileged_enabled or config.role!="admin":
        raise PermissionError("Owner must explicitly enable privileged operations")
    if action=="diagnostic" and target=="":
        return ["/usr/bin/id","-u"]
    if action in {"service_start","service_stop","service_restart"}:
        if target not in config.privileged_system_units:
            raise PermissionError("System service not approved by owner")
        return ["/usr/bin/systemctl","--system",action.split("_")[1],target]
    if action=="apt_update" and target=="" and config.privileged_apt_update:
        return ["/usr/bin/apt-get","update"]
    if action=="apt_install" and target in config.privileged_packages:
        return ["/usr/bin/apt-get","--yes","--no-install-recommends","install",target]
    raise ValueError("Unknown or unauthorized privileged operation")

class PrivilegedQueue:
    def __init__(self,state):
        self.root=Path(state)/"privileged"
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        s=self.root.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077:
            raise PermissionError("Invalid private privileged state")

    @contextlib.contextmanager
    def lock(self):
        fd=os.open(self.root/".lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            yield
        finally:os.close(fd)

    def path(self,id):
        if not isinstance(id,str) or not ID.fullmatch(id):
            raise ValueError("Invalid request ID")
        return self.root/(id+".json")

    def get(self,id):
        p=self.path(id)
        if p.is_symlink() or not p.is_file():
            raise ValueError("Unknown request")
        data=json.loads(p.read_text())
        if data["state"]=="authorizing_or_running" and data.get("review_pid") and (
                pid_start(data["review_pid"])!=data.get("review_pid_start")):
            data["state"]="interrupted_unknown"
            atomic_json(p,data)
        if data["state"] in {"pending_review","reviewing"} and time.time()>data["expires_at"]:
            data["state"]="expired"
            atomic_json(p,data)
        return data

    def request(self,config,action,target,launch=True):
        argv=command(config,action,target)
        with self.lock():
            files=list(self.root.glob("*.json"))
            for p in files:
                data=self.get(p.stem)
                if data["state"] in ACTIVE:
                    raise ValueError("Another privileged request is active")
            if len(files)>=MAX_RETAINED:
                raise ValueError("Privileged history full; purge completed requests locally")
            id=uuid.uuid4().hex
            data={"request_id":id,"action":action,"target":target,"argv":argv,
                  "state":"pending_review","expires_at":int(time.time())+TTL,
                  "exit_code":None,"review_launched":False}
            atomic_json(self.path(id),data)
        if launch:
            try:
                # The desktop reviewer is an unprivileged user service.
                # No stdin, credentials, or output is routed to MCP.
                runtime=f"/run/user/{os.getuid()}"
                env={"PATH":"/usr/bin:/bin","HOME":str(Path.home()),"LANG":"C.UTF-8",
                     "XDG_RUNTIME_DIR":runtime,"DBUS_SESSION_BUS_ADDRESS":f"unix:path={runtime}/bus"}
                code=Path(__file__).resolve().parents[1]
                result=subprocess.run(["/usr/bin/systemd-run","--user","--collect","--quiet",
                   "--unit=openremote-privileged-"+id,
                   "--setenv=PYTHONPATH="+str(code),sys.executable,"-m","openremote_agent.privileged",
                   "--state",str(config.state),"--review",id],env=env,stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
                with self.lock():
                    data=self.get(id)
                    data["review_launched"]=result.returncode==0
                    atomic_json(self.path(id),data)
            except (OSError,subprocess.TimeoutExpired):
                pass
        return self.status(id)

    def status(self,id):
        with self.lock():
            data=self.get(id)
        return {k:data[k] for k in ("request_id","action","target","state","expires_at","exit_code","review_launched")}

    def list(self):
        with self.lock():
            result=[]
            for p in self.root.glob("*.json"):
                try:
                    data=self.get(p.stem)
                    result.append({k:data[k] for k in ("request_id","action","target","state","expires_at","exit_code","review_launched")})
                except (OSError,ValueError,KeyError):
                    continue
        return {"requests":sorted(result,key=lambda r:r["expires_at"],reverse=True)}

    def purge_finished(self):
        # Local maintenance only. Never remove ambiguous/running requests.
        with self.lock():
            n=0
            for p in self.root.glob("*.json"):
                data=self.get(p.stem)
                if data["state"] not in ACTIVE:
                    p.unlink()
                    n+=1
            return n

    def acknowledge_unknown(self,id):
        # Local operator must independently verify the system operation has ended.
        with self.lock():
            data=self.get(id)
            if data["state"]!="interrupted_unknown":
                raise ValueError("Request is not in an unknown state")
            data["state"]="acknowledged_unknown"
            atomic_json(self.path(id),data)

    def cancel(self,id):
        with self.lock():
            data=self.get(id)
            if data["state"]!="pending_review":
                raise ValueError("Only a pending request can be cancelled; use the local dialog otherwise")
            data["state"]="cancelled"
            atomic_json(self.path(id),data)
        return self.status(id)

    def review(self,id):
        # Serialize review/authentication across independent same-UID profiles.
        try:
            with shared_lease("privileged-operation"):
                return self._review(id)
        except TimeoutError:
            with self.lock():
                item=self.get(id)
                if item["state"]=="pending_review":
                    item["state"]="resource_busy"
                    atomic_json(self.path(id),item)
            return False

    def _review(self,id):
        if os.getuid()==0:
            raise PermissionError("Reviewer must run as the local desktop user")
        with self.lock():
            data=self.get(id)
            if data["state"]!="pending_review":
                return False
            data["state"]="reviewing"
            data["review_pid"]=os.getpid()
            data["review_pid_start"]=pid_start(os.getpid())
            atomic_json(self.path(id),data)
        # Snapshot is displayed verbatim and then passed as argv, never shell.
        argv=data["argv"]
        def finish(state,code=None):
            with self.lock():
                item=self.get(id)
                item.update(state=state,exit_code=code)
                atomic_json(self.path(id),item)
        try:
            # Reconstruct the fixed command shape independently of stored argv.
            # The account-specific owner allowlist was already checked at enqueue.
            action,target=data["action"],data["target"]
            from types import SimpleNamespace
            if (not isinstance(target,str) or len(target)>160 or
                (action.startswith("service_") and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,150}\.(?:service|timer|socket)",target)) or
                (action=="apt_install" and not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,99}",target))):
                raise ValueError("Invalid queued target")
            expected=command(SimpleNamespace(privileged_enabled=True,role="admin",
                privileged_system_units=(target,),privileged_packages=(target,),privileged_apt_update=True),action,target)
            if argv!=expected:
                raise ValueError("Stored argv does not match fixed operation")
            # Main tunnel keeps NoNewPrivileges; the separate local reviewer
            # requires a normal desktop user context and native OS authorization.
            if no_new_privileges():
                finish("review_unavailable")
                return False
            executable=root_binary(argv[0])
            pkexec=root_binary(PKEXEC)
            zenity=root_binary(ZENITY)
            msg=("OpenRemote: запрос системной операции\n\n"+shlex.join(argv)+
                 "\n\nПодтвердите только если вы ожидали эту команду. "
                 "Пароль вводится только в штатном диалоге Polkit.")
            review_result=subprocess.run([zenity,"--question","--title=OpenRemote: системная операция",
                       "--no-markup","--default-cancel","--text="+msg,"--timeout="+str(TTL)],
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       timeout=TTL+5).returncode
            if review_result!=0:
                finish("cancelled" if review_result==1 else "expired" if review_result==5 else "review_unavailable")
                return False
            with self.lock():
                item=self.get(id)
                if item["state"]!="reviewing":
                    return False
                item["state"]="authorizing_or_running"
                atomic_json(self.path(id),item)
            # No internal TTY agent; the desktop session's native Polkit agent
            # must authorize. Do not collect command output or credentials.
            env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","HOME":str(Path.home())}
            for key in ("DISPLAY","WAYLAND_DISPLAY","XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS","XAUTHORITY"):
                if key in os.environ:env[key]=os.environ[key]
            result=subprocess.run([pkexec,"--disable-internal-agent",executable,*argv[1:]],
                 cwd="/",env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            finish("completed" if result.returncode==0 else
                   "denied_or_cancelled" if result.returncode in (126,127) else "failed",result.returncode)
            return result.returncode==0
        except (OSError,ValueError,subprocess.SubprocessError,PermissionError):
            finish("failed")
            return False

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--state",required=True,type=Path)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--review")
    group.add_argument("--purge-finished",action="store_true")
    group.add_argument("--acknowledge-unknown")
    args=parser.parse_args()
    queue=PrivilegedQueue(args.state)
    if args.review:
        return 0 if queue.review(args.review) else 1
    if args.purge_finished:
        print(queue.purge_finished())
    else:
        queue.acknowledge_unknown(args.acknowledge_unknown)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
