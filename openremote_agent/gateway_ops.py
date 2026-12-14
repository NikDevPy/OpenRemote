"""Gateway-side bounded transfers and read-only batches.

Uses existing device registration, role checks and binary upload verification.
Never accepts arbitrary SSH hosts or routes tool arguments through a shell.
"""
from __future__ import annotations
import asyncio
import base64
from contextlib import AsyncExitStack
import time

from mcp import ClientSession
from mcp.client.stdio import stdio_client

MAX_COPY = 4 * 1024 * 1024
CHUNK = 131072

# No mutators, arbitrary commands, desktop data or recursive batches.
BATCH_TOOLS = {
    "system_info": set(),
    "capabilities": set(),
    "cpu_inventory": set(),
    "disk_inventory": set(),
    "thermal_metrics": set(),
    "memory_inventory": set(),
    "list_commands": set(),
    "tunnel_metrics": set(),
    "privileged_diagnostics": set(),

    "process_list": {"limit","sort"},
    "file_stat": {"path","workspace"},
    "host_metrics": {"workspace"},
    "hardware_inventory": set(),
    "network_inventory": set(),
    "gpu_metrics": set(),
    "list_workspaces": set(),
    "list_files": {"workspace", "path"},
    "read_text": {"workspace", "path"},
    "binary_file_info": {"workspace", "path"},
    "service_status": {"unit", "user", "workspace"},
    "git_inspect": {"path", "mode", "workspace"},
}

class GatewayOperations:
    def __init__(self, router):
        self.router = router
        self.agent = router.agent

    async def endpoint(self, stack, device):
        if device == self.agent.config.device_id:
            async def local(tool, args):
                return await self.router.call(tool,args,device)
            return local
        peer = self.agent.config.peers.get(device)
        if peer is None:
            raise ValueError("Unknown registered device")
        read, write = await stack.enter_async_context(stdio_client(self.router.ssh_params(peer)))
        session = await stack.enter_async_context(ClientSession(read,write))
        await session.initialize()
        async def remote(tool,args):
            from .router import REQUIRED_ROLES
            from .config import ROLES
            if ROLES[self.agent.config.role] < ROLES[REQUIRED_ROLES[tool]]:
                raise PermissionError("Gateway role does not permit operation")
            r=await session.call_tool(tool,{**args,"device_id":device})
            if r.isError or not isinstance(r.structuredContent,dict):
                raise ValueError("Remote agent rejected operation")
            return r.structuredContent
        return remote

    async def copy_file(self, source_device, source_workspace, source_path,
                        target_device, target_workspace, target_path,
                        expected_existing_sha256=None, *, max_copy=MAX_COPY, deadline=55, progress=None):
        started=self.agent._guard("copy_file","operator",None)
        src_id=source_device or self.agent.config.device_id
        dst_id=target_device or self.agent.config.device_id
        for device in (src_id,dst_id):
            if device != self.agent.config.device_id and device not in self.agent.config.peers:
                raise ValueError("Unknown registered device")
        from .filesystem import SafeFiles
        src_path="/".join(SafeFiles.parts(source_path))
        dst_path="/".join(SafeFiles.parts(target_path))
        if (src_id,source_workspace,src_path)==(dst_id,target_workspace,dst_path):
            raise ValueError("Source and destination are identical")
        upload_id=None
        try:
            async with asyncio.timeout(deadline):
                async with AsyncExitStack() as stack:
                    src=await self.endpoint(stack,src_id)
                    dst=src if src_id==dst_id else await self.endpoint(stack,dst_id)
                    info=await src("binary_file_info",{"workspace":source_workspace,"path":src_path})
                    size=info["size"]
                    if type(size) is not int or not 0<=size<=max_copy:
                        raise ValueError("Copy size exceeds operation budget")
                    digest=info["sha256"]
                    upload=await dst("begin_upload",{"workspace":target_workspace,"path":dst_path,
                        "total_size":size,"sha256":digest,"expected_existing_sha256":expected_existing_sha256})
                    upload_id=upload["upload_id"]
                    try:
                        offset=0
                        while offset<size:
                            chunk=await src("read_binary_chunk",{"workspace":source_workspace,
                                "path":src_path,"offset":offset,"max_bytes":min(CHUNK,size-offset)})
                            payload=base64.b64decode(chunk["data_base64"],validate=True)
                            if (not payload or chunk["offset"]!=offset or chunk["total_size"]!=size
                                    or chunk["next_offset"]!=offset+len(payload)
                                    or len(payload)>min(CHUNK,size-offset)):
                                raise ValueError("Source changed during copy")
                            response=await dst("upload_chunk",{"upload_id":upload_id,"offset":offset,
                                                               "data_base64":chunk["data_base64"]})
                            offset+=len(payload)
                            if response["received"]!=offset:
                                raise ValueError("Unexpected destination offset")
                            if progress is not None:progress(offset,size)
                        result=await dst("finish_upload",{"upload_id":upload_id})
                        if result["sha256"]!=digest or result["size"]!=size or not result["completed"]:
                            raise ValueError("Destination verification failed")
                        upload_id=None
                    except BaseException:
                        if upload_id:
                            try:
                                async with asyncio.timeout(3):
                                    await dst("cancel_upload",{"upload_id":upload_id})
                            except Exception:
                                pass
                        raise
            return {"completed":True,"size":size,"sha256":digest,
                    "source_device":src_id,"target_device":dst_id,
                    "operation_id":self.agent.audit.record("copy_file","ok",started)}
        except (ValueError, OSError, TimeoutError, KeyError) as exc:
            self.agent.audit.record("copy_file","failed",started)
            raise ValueError("Copy failed; inspect destination before retrying. Pending upload, if any, expires automatically.") from exc

    async def batch_query(self, queries):
        import json
        started=self.agent._guard("batch_query","viewer",None)
        if not 1<=len(queries)<=12:
            raise ValueError("Batch accepts 1–12 read-only requests")
        from .config import ROLES
        from .router import REQUIRED_ROLES
        normalized=[]
        for q in queries:
            if not isinstance(q,dict) or set(q)-{"tool","device_id","arguments"}:
                raise ValueError("Invalid batch query")
            tool=q.get("tool")
            args=q.get("arguments",{})
            device=q.get("device_id") or self.agent.config.device_id
            if (not isinstance(tool,str) or tool not in BATCH_TOOLS or not isinstance(args,dict)
                    or set(args)-BATCH_TOOLS[tool]):
                raise ValueError("Tool or arguments not allowed in batch")
            if ROLES[self.agent.config.role]<ROLES[REQUIRED_ROLES[tool]]:
                raise PermissionError("Batch role denied")
            if not isinstance(device,str) or (device!=self.agent.config.device_id and device not in self.agent.config.peers):
                raise ValueError("Unknown registered device")
            normalized.append((tool,device,args))
        items=[]
        size=0
        deadline=time.monotonic()+45
        for tool,device,args in normalized:
            item_started=time.monotonic()
            entry={"tool":tool,"device_id":device}
            if time.monotonic()>=deadline:
                entry["status"]="time_limit"
            else:
                try:
                    async with asyncio.timeout(max(.1,deadline-time.monotonic())):
                        result=await self.router.call(tool,args,device)
                    n=len(json.dumps(result,ensure_ascii=False).encode())
                    if size+n>256*1024:
                        entry["status"]="output_limit"
                    else:
                        size+=n
                        entry.update(status="ok",result=result)
                except (ValueError,PermissionError,OSError,TimeoutError,TypeError):
                    entry["status"]="failed"
            entry["duration_ms"]=round((time.monotonic()-item_started)*1000,2)
            items.append(entry)
        return {"items":items,"output_bytes":size,"duration_ms":round((time.monotonic()-started)*1000,2),
                "operation_id":self.agent.audit.record("batch_query","ok",started)}
