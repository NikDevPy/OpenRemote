"""Read bounded process metadata without cmdline, environment, or open files."""
from pathlib import Path
import os

def process_list(limit=50,sort="rss"):
    if not 1<=limit<=100 or sort not in {"rss","cpu_ticks","pid"}:
        raise ValueError("Invalid process list options")
    items=[]
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():continue
        try:
            if p.stat().st_uid!=os.getuid():continue
            raw=(p/"stat").read_text()
            i=raw.rindex(")")
            fields=raw[i+2:].split()
            items.append({"pid":int(p.name),"name":raw[raw.index("(")+1:i][:120],
                "state":fields[0],"parent_pid":int(fields[1]),
                "cpu_ticks":int(fields[11])+int(fields[12]),
                "rss_bytes":max(0,int(fields[21]))*os.sysconf("SC_PAGE_SIZE"),
                "start_ticks":int(fields[19])})
        except (OSError,ValueError,IndexError):continue
    key={"rss":"rss_bytes","cpu_ticks":"cpu_ticks","pid":"pid"}[sort]
    return {"processes":sorted(items,key=lambda x:x[key],reverse=sort!="pid")[:limit],
            "total":len(items)}
