"""Bounded local hardware diagnostics; no elevation, remote targets or secret data."""
from pathlib import Path
import os, re, json, subprocess, shutil, platform
from .diagnostics import read_value

def read_int(p):
    v=read_value(p)
    try:return int(v)
    except (ValueError,TypeError):return None

def cpu_inventory():
    model=platform.processor()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model=line.split(":",1)[1].strip()
                break
    except OSError:pass
    cores=set()
    freqs=[]
    for p in list(Path("/sys/devices/system/cpu").glob("cpu[0-9]*"))[:512]:
        package=read_int(p/"topology/physical_package_id")
        core=read_int(p/"topology/core_id")
        if package is not None and core is not None:cores.add((package,core))
        f=read_int(p/"cpufreq/scaling_cur_freq")
        if f is not None:freqs.append(f/1000)
    return {"model":model,"architecture":platform.machine(),"logical_cpus":os.cpu_count(),
            "physical_cores":len(cores) or None,"packages":len({x[0] for x in cores}) or None,
            "frequency_mhz":{"min":min(freqs),"max":max(freqs)} if freqs else None}

def disk_inventory():
    devices=[]
    for p in sorted(Path("/sys/class/block").glob("*"))[:128]:
        if p.name.startswith(("loop","ram","zram")):continue
        size=read_int(p/"size")
        devices.append({"name":p.name,"size_bytes":size*512 if size is not None else None,
                        "model":read_value(p/"device/model"),"partition":(p/"partition").exists(),
                        "rotational":read_int(p/"queue/rotational"),"removable":read_int(p/"removable")})
    return {"devices":devices}

def disk_health(device):
    # Only existing local whole block disks, no arbitrary path or sudo.
    if not re.fullmatch(r"(?:sd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)",device):
        raise ValueError("Expected local whole-disk name")
    p=Path("/sys/class/block")/device
    if not p.exists() or (p/"partition").exists():raise ValueError("Unknown disk")
    tool=next((x for x in ("/usr/sbin/smartctl","/usr/bin/smartctl") if Path(x).is_file()),None)
    if tool is None:return {"device":device,"status":"unavailable","reason":"smartctl not installed"}
    try:
        r=subprocess.run([tool,"-j","-H","/dev/"+device],capture_output=True,timeout=8,
            env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},stdin=subprocess.DEVNULL)
        if len(r.stdout)>65536:raise ValueError("SMART output limit")
        data=json.loads(r.stdout)
        passed=data.get("smart_status",{}).get("passed")
        return {"device":device,"status":"ok" if isinstance(passed,bool) else "unavailable",
                "passed":passed,"exit_code":r.returncode}
    except (OSError,ValueError,subprocess.TimeoutExpired):
        return {"device":device,"status":"unavailable","reason":"SMART inaccessible or timed out"}

def thermal_metrics():
    sensors=[]
    for p in sorted(Path("/sys/class/hwmon").glob("hwmon*"))[:32]:
        chip=read_value(p/"name")
        for t in sorted(p.glob("temp*_input"))[:32]:
            val=read_int(t)
            if val is not None:sensors.append({"chip":chip,"sensor":read_value(t.with_name(t.name.replace("_input","_label"))) or t.name,"celsius":val/1000})
    return {"sensors":sensors[:128]}

def memory_inventory():
    fields={}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k,v=line.split(":",1)
            if k in {"MemTotal","MemAvailable","SwapTotal","SwapFree","Cached","Buffers","Slab"}:
                fields[k]=int(v.split()[0])*1024
    except (OSError,ValueError):pass
    modules=[]
    for p in sorted(Path("/sys/devices/system/edac/mc").glob("mc*/dimm*"))[:64]:
        modules.append({"slot":read_value(p/"dimm_label"),"size_mib":read_int(p/"size"),
                        "type":read_value(p/"dimm_mem_type")})
    return {"memory_bytes":fields,"modules":modules,"module_inventory_available":bool(modules)}

def privileged_diagnostics(config):
    runtime=Path("/run/user")/str(os.getuid())
    return {"enabled":config.privileged_enabled,"pkexec_installed":Path("/usr/bin/pkexec").is_file(),
            "zenity_installed":Path("/usr/bin/zenity").is_file(),"user_bus_present":(runtime/"bus").is_socket(),
            "native_prompt_verified":False,"allowed_system_units":len(config.privileged_system_units),
            "allowed_packages":len(config.privileged_packages),"apt_update_allowed":config.privileged_apt_update}
