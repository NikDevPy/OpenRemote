"""Read-only, bounded host diagnostics. Never probes remote hosts."""
from pathlib import Path
import ipaddress
import json
import os
import re
import subprocess

def read_value(p, limit=256):
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            return f.read(limit).strip()
    except OSError:
        return None

def network_inventory():
    interfaces = []
    for p in sorted(Path("/sys/class/net").glob("*"))[:64]:
        counters = {}
        for k in ("rx_bytes","tx_bytes","rx_packets","tx_packets","rx_errors","tx_errors","rx_dropped","tx_dropped"):
            v = read_value(p/"statistics"/k)
            if v is not None and v.isdigit():
                counters[k] = int(v)
        interfaces.append({"name":p.name,"state":read_value(p/"operstate"),
                           "mtu":read_value(p/"mtu"),"speed_mbps":read_value(p/"speed"),
                           "counters":counters})
    # Return local interface addresses only, no DNS, routes, peers or packets.
    addresses = {}
    if Path("/usr/sbin/ip").is_file() or Path("/usr/bin/ip").is_file():
        binary = "/usr/sbin/ip" if Path("/usr/sbin/ip").is_file() else "/usr/bin/ip"
        try:
            r = subprocess.run([binary,"-j","address","show"],capture_output=True,timeout=2,
                               env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},check=True)
            if len(r.stdout) <= 128*1024:
                for interface in json.loads(r.stdout)[:64]:
                    items = []
                    for item in interface.get("addr_info",[])[:32]:
                        try:
                            addr = str(ipaddress.ip_address(item["local"]))
                            items.append({"address":addr,"prefixlen":item["prefixlen"],
                                          "scope":item.get("scope")})
                        except (ValueError, KeyError):
                            continue
                    addresses[interface["ifname"]] = items
        except (OSError,ValueError,subprocess.SubprocessError,KeyError):
            pass
    for interface in interfaces:
        interface["addresses"] = addresses.get(interface["name"], [])
    return {"interfaces":interfaces}

def gpu_metrics():
    devices = []
    for p in sorted(Path("/sys/class/drm").glob("card*")):
        if not re.fullmatch(r"card[0-9]+",p.name) or len(devices)>=16:
            continue
        d=p/"device"
        if not d.exists():
            continue
        driver=d/"driver"
        item={"card":p.name,"vendor":read_value(d/"vendor"),"device":read_value(d/"device"),
              "driver":driver.resolve().name if driver.is_symlink() else None}
        for key in ("gpu_busy_percent","mem_info_vram_total","mem_info_vram_used"):
            v=read_value(d/key)
            if v and v.isdigit(): item[key]=int(v)
        temps=[]
        for sensor in sorted(d.glob("hwmon/hwmon*/temp*_input"))[:8]:
            v=read_value(sensor)
            if v and re.fullmatch(r"-?[0-9]+",v):
                temps.append({"sensor":sensor.name,"celsius":int(v)/1000})
        item["temperatures"]=temps
        devices.append(item)
    # NVIDIA-specific read-only metrics if the official local executable exists.
    nvidia=[]
    binary=Path("/usr/bin/nvidia-smi")
    if binary.is_file():
        try:
            fields="index,name,utilization.gpu,memory.total,memory.used,temperature.gpu"
            r=subprocess.run([str(binary),"--query-gpu="+fields,"--format=csv,noheader,nounits"],
                capture_output=True,text=True,timeout=3,check=True,
                env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"})
            if len(r.stdout)<32768:
                import csv
                for row in list(csv.reader(r.stdout.splitlines(),skipinitialspace=True))[:16]:
                    if len(row)==6:
                        item={"index":row[0],"name":row[1][:120]}
                        for key,val in zip(("utilization_percent","memory_total_mib","memory_used_mib","temperature_c"),row[2:]):
                            try:item[key]=float(val)
                            except ValueError:item[key]=None
                        nvidia.append(item)
        except (OSError,subprocess.SubprocessError):
            pass
    return {"drm":devices,"nvidia":nvidia}
