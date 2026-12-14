"""Fixed detached file-copy job. Reloads owner configuration, not MCP argv."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import time

# Invoked by the existing job worker with a sanitized environment.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from openremote_agent.config import load_config
from openremote_agent.engine import Agent
from openremote_agent.router import Router
from openremote_agent.gateway_ops import GatewayOperations

async def run(config_path,request):
    agent=Agent(load_config(config_path),config_path)
    try:
        if agent.config.role!="admin" or not agent.config.ad_hoc_enabled:
            raise PermissionError("Background relay requires admin and ad-hoc policy")
        last=0
        def progress(offset,total):
            nonlocal last
            if offset==total or offset-last>=8*1024*1024:
                print(json.dumps({"transferred":offset,"total":total}),flush=True)
                last=offset
        result=await GatewayOperations(Router(agent)).copy_file(
            request["source_device"],request["source_workspace"],request["source_path"],
            request["target_device"],request["target_workspace"],request["target_path"],
            request["expected_existing_sha256"],max_copy=1024**3,deadline=request["deadline"],
            progress=progress)
        print(json.dumps(result),flush=True)
    finally:agent.close()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("config",type=Path)
    p.add_argument("request")
    a=p.parse_args()
    asyncio.run(run(a.config,json.loads(a.request)))
