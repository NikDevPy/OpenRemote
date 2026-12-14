"""Bounded ZIP operations on SafeFiles. No links, traversal or overwriting."""
from __future__ import annotations
from contextlib import contextmanager
import os
import stat
import zipfile
import secrets

MAX_ENTRIES = 256
MAX_BYTES = 64 * 1024 * 1024
CHUNK = 64 * 1024

@contextmanager
def input_file(area, path):
    parts=area.parts(path)
    parent=area.parent_fd(parts)
    try:
        fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_BYTES:
                raise ValueError("Only regular input files up to 64 MiB")
            yield f,st.st_size
    finally:
        os.close(parent)

def inspect_zip(area,z):
    entries=z.infolist()
    if len(entries)>MAX_ENTRIES:
        raise ValueError("Archive entry limit exceeded")
    names={}
    total=0
    result=[]
    for item in entries:
        name=item.filename
        if not name or item.orig_filename!=name or "\x00" in name:
            raise ValueError("Invalid archive entry name")
        directory=item.is_dir()
        raw=name[:-1] if directory else name
        parts=area.parts(raw)
        canonical="/".join(parts)
        # Reject aliases (./, duplicate slash etc.), drive-like paths and control characters.
        if (canonical!=raw or ":" in raw or any(not c.isprintable() for c in raw)
                or len(parts)>32 or len(raw.encode("utf-8"))>1024):
            raise ValueError("Unsafe archive entry path")
        mode=(item.external_attr>>16)&0xFFFF
        kind=stat.S_IFMT(mode)
        if kind not in (0,stat.S_IFDIR if directory else stat.S_IFREG):
            raise ValueError("Archive links and special files are forbidden")
        if item.flag_bits&1 or item.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED):
            raise ValueError("Encrypted or unsupported ZIP entry")
        if canonical in names:
            raise ValueError("Duplicate archive entry")
        names[canonical]=directory
        total+=item.file_size
        if total>MAX_BYTES or (directory and item.file_size!=0):
            raise ValueError("Archive expanded size exceeds limits")
        result.append((item,parts))
    for name in names:
        parts=name.split("/")
        for i in range(1,len(parts)):
            if names.get("/".join(parts[:i])) is False:
                raise ValueError("Archive path conflicts with file")
    return result,total

def archive_list(area,path):
    with input_file(area,path) as (f,_),zipfile.ZipFile(f,"r") as z:
        entries,total=inspect_zip(area,z)
        return {"entries":[{"path":item.filename,"directory":item.is_dir(),
                            "size":item.file_size,"compressed_size":item.compress_size}
                           for item,_ in entries],"expanded_bytes":total}

def copy_bounded(src,dst,limit):
    count=0
    while True:
        data=src.read(CHUNK)
        if not data:
            return count
        count+=len(data)
        if count>limit:
            raise ValueError("Expanded or input size changed")
        dst.write(data)

def archive_create(area,path,files):
    if not isinstance(files,list) or not 1<=len(files)<=MAX_ENTRIES:
        raise ValueError("Choose 1–256 explicit regular files")
    normalized=["/".join(area.parts(name)) for name in files]
    output="/".join(area.parts(path))
    if output in normalized or len(set(normalized))!=len(normalized):
        raise ValueError("Duplicate paths or archive includes itself")
    if any(":" in name or any(not c.isprintable() for c in name) for name in normalized):
        raise ValueError("Unsafe ZIP path")
    total=0
    parts=area.parts(output)
    fd=area.parent_fd(parts)
    temp=".openremote-zip-"+secrets.token_hex(16)
    try:
        out=os.open(temp,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(out,"w+b") as raw:
            with zipfile.ZipFile(raw,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
                for name in normalized:
                    with input_file(area,name) as (src,size):
                        if total+size>MAX_BYTES:
                            raise ValueError("Archive input exceeds 64 MiB")
                        info=zipfile.ZipInfo(name)
                        info.compress_type=zipfile.ZIP_DEFLATED
                        info.create_system=3
                        info.external_attr=(stat.S_IFREG|0o600)<<16
                        with z.open(info,"w") as dst:
                            count=copy_bounded(src,dst,min(size,MAX_BYTES-total))
                        if count!=size:
                            raise ValueError("File changed during archiving")
                        total+=count
            raw.flush()
            os.fsync(raw.fileno())
            compressed=os.fstat(raw.fileno()).st_size
            if compressed>MAX_BYTES:
                raise ValueError("Archive output exceeds 64 MiB")
        # Hard-link publication is atomic and refuses any existing destination.
        os.link(temp,parts[-1],src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
        os.fsync(fd)
        return {"created":True,"files":len(files),"input_bytes":total,"archive_bytes":compressed}
    finally:
        try:os.unlink(temp,dir_fd=fd)
        except FileNotFoundError:pass
        os.close(fd)

def ensure_dir(root,parts):
    fd=os.dup(root)
    try:
        for part in parts:
            try:os.mkdir(part,mode=0o700,dir_fd=fd)
            except FileExistsError:pass
            next_fd=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd)
            fd=next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise

def archive_extract(area,path,destination,dry_run=True):
    dest=area.parts(destination)
    parent=area.parent_fd(dest)
    try:
        with input_file(area,path) as (f,_),zipfile.ZipFile(f,"r") as z:
            entries,total=inspect_zip(area,z)
            try:
                os.stat(dest[-1],dir_fd=parent,follow_symlinks=False)
            except FileNotFoundError:pass
            else:raise FileExistsError("Destination must not exist")
            if dry_run:
                return {"phase":"dry_run","entries":len(entries),"files_written":0,"expanded_bytes":total}
            os.mkdir(dest[-1],mode=0o700,dir_fd=parent)
            root=os.open(dest[-1],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            written=0
            try:
                for item,parts in entries:
                    if item.is_dir():
                        os.close(ensure_dir(root,parts))
                        continue
                    fd=ensure_dir(root,parts[:-1])
                    tmp=".openremote-unzip-"+secrets.token_hex(16)
                    try:
                        out=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
                        with os.fdopen(out,"wb") as target,z.open(item,"r") as src:
                            count=copy_bounded(src,target,item.file_size)
                            if count!=item.file_size:raise ValueError("ZIP size mismatch")
                            target.flush()
                            os.fsync(target.fileno())
                        os.link(tmp,parts[-1],src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
                        written+=1
                    finally:
                        try:os.unlink(tmp,dir_fd=fd)
                        except FileNotFoundError:pass
                        os.close(fd)
            except (OSError,ValueError,RuntimeError,zipfile.BadZipFile):
                # Do not silently delete any files another process may have put here.
                return {"phase":"partial_failure","entries":len(entries),
                        "files_written":written,"expanded_bytes":total}
            finally:os.close(root)
        return {"phase":"extracted","entries":len(entries),"files_written":written,"expanded_bytes":total}
    finally:os.close(parent)
