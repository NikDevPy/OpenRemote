"""Bounded no-follow filesystem tree operations within one workspace."""
from __future__ import annotations
import ctypes
import os
import stat
import time

MAX_ENTRIES=2048
MAX_BYTES=64*1024*1024

def rename_no_replace(srcfd,src,dstfd,dst):
    libc=ctypes.CDLL(None,use_errno=True)
    fn=libc.renameat2
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    fn.restype=ctypes.c_int
    if fn(srcfd,os.fsencode(src),dstfd,os.fsencode(dst),1)!=0:
        n=ctypes.get_errno()
        raise OSError(n,os.strerror(n))

def file_stat(area,path):
    parts=area.parts(path)
    fd=area.parent_fd(parts)
    try:
        s=os.stat(parts[-1],dir_fd=fd,follow_symlinks=False)
        kind="file" if stat.S_ISREG(s.st_mode) else "dir" if stat.S_ISDIR(s.st_mode) else "symlink" if stat.S_ISLNK(s.st_mode) else "other"
        return {"type":kind,"size":s.st_size,"modified_ns":s.st_mtime_ns,"mode":oct(stat.S_IMODE(s.st_mode))}
    finally:os.close(fd)

def tree_operation(area,source,target,action,dry_run=True):
    sp,tp=area.parts(source),area.parts(target)
    if sp==tp or tp[:len(sp)]==sp:
        raise ValueError("Destination cannot be source or its descendant")
    if action not in {"copy","move"}:
        raise ValueError("Unknown tree action")
    sourcefd=area.parent_fd(sp)
    try:
        targetfd=area.parent_fd(tp)
        try:
            def ensure_absent():
                try:os.stat(tp[-1],dir_fd=targetfd,follow_symlinks=False)
                except FileNotFoundError:return
                raise FileExistsError("Destination exists")
            ensure_absent()
            entries=total=0
            deadline=time.monotonic()+25
            def walk(sfd,name,dfd=None,dname=None,depth=0,copy=False):
                nonlocal entries,total
                if depth>32 or entries>=MAX_ENTRIES or time.monotonic()>deadline:
                    raise ValueError("Tree budget exceeded")
                entries+=1
                st=os.stat(name,dir_fd=sfd,follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    sf=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=sfd)
                    df=None
                    try:
                        if copy:
                            os.mkdir(dname,0o700,dir_fd=dfd)
                            df=os.open(dname,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=dfd)
                        with os.scandir(sf) as children:
                            for e in children:
                                walk(sf,e.name,df,e.name,depth+1,copy)
                    finally:
                        os.close(sf)
                        if df is not None:os.close(df)
                elif stat.S_ISREG(st.st_mode):
                    total+=st.st_size
                    if total>MAX_BYTES:raise ValueError("Tree exceeds 64 MiB")
                    if copy:
                        sf=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=sfd)
                        try:
                            actual=os.fstat(sf)
                            if not stat.S_ISREG(actual.st_mode) or actual.st_size!=st.st_size:
                                raise ValueError("Source changed")
                            df=os.open(dname,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dfd)
                            try:
                                remaining=st.st_size
                                while remaining:
                                    if time.monotonic()>deadline:raise TimeoutError("Copy deadline")
                                    data=os.read(sf,min(65536,remaining))
                                    if not data:raise ValueError("Source changed")
                                    remaining-=len(data)
                                    with memoryview(data) as v:
                                        offset=0
                                        while offset<len(v):offset+=os.write(df,v[offset:])
                                if os.read(sf,1):raise ValueError("Source grew")
                                os.fsync(df)
                            finally:os.close(df)
                        finally:os.close(sf)
                else:raise ValueError("Symlinks and special files are not supported")
            walk(sourcefd,sp[-1])
            count,size=entries,total
            if dry_run:return {"phase":"dry_run","entries":count,"bytes":size}
            if action=="move":
                rename_no_replace(sourcefd,sp[-1],targetfd,tp[-1])
                return {"phase":"moved","entries":count,"bytes":size}
            entries=total=0
            try:
                walk(sourcefd,sp[-1],targetfd,tp[-1],copy=True)
            except (OSError,ValueError,TimeoutError):
                return {"phase":"partial_failure","entries":entries,"bytes":total}
            return {"phase":"copied","entries":entries,"bytes":total}
        finally:os.close(targetfd)
    finally:os.close(sourcefd)
