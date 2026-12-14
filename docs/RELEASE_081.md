# OpenRemote 0.8.1

This release extends the 0.8.0 engineering agent from 84 to 92 MCP tools.
It also addresses findings from a real hosted Secure MCP Tunnel smoke test.

| New tool | Purpose |
| --- | --- |
| cpu_inventory | CPU model, topology and available scaling frequency |
| disk_inventory | Local block devices, partitions and sizes |
| disk_health | SMART health via installed smartctl, subject to OS permissions |
| thermal_metrics | Available Linux hwmon temperature sensors |
| memory_inventory | RAM/swap totals and EDAC module details, if exposed |
| list_commands | Configured command names, summaries and risk classification |
| tunnel_metrics | Recent local audit duration/outcome statistics |
| privileged_diagnostics | Local prerequisites and owner policy for Polkit |

All are read-only. Missing sensor data is reported as unavailable; no package
installation, privileged SMART access, or automatic authentication is attempted.
The tunnel metrics describe local execution, not hosted RTT, current cloud
quotas or queue depth.

Changes:
- list_workspaces now reports effective access in access and the configured
  limit in configured_access. Viewer cannot write even if a workspace is
  configured for write.
- Permission errors preserve MCP isError=true and include a structured
  PERMISSION_DENIED error and an operation_id. Hosted clients may remap the
  outer error code or only expose the text representation.
- batch_query includes local elapsed milliseconds for the whole batch and
  each item. These exclude hosted transport latency.
- Control Center displays effective workspace rights and recent local audit
  timings alongside profile policy and session metadata.
- All existing owner policies remain opt-in. Admin plus arbitrary commands
  is not a filesystem sandbox, and two profiles under one OS UID are not
  independent OS security domains. Separate keys and states are necessary
  but insufficient for mutual distrust. Do not copy credentials between
  profiles or include them in issues or release files.

See [RELEASE_080](RELEASE_080.md) and [PRIVILEGED_TUNNEL](PRIVILEGED_TUNNEL.md)
for independent tunnel setup and acceptance gates. A new local release does
not automatically refresh a ChatGPT plugin's cached tool manifest. Refresh
the plugin after switching its server version and test capabilities.
