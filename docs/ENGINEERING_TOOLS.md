# Engineering tools (0.8.0)

## Serial monitor
serial_start uses a preapproved serial_ports entry and a Linux raw 8N1
termios bridge. Requires admin, ad_hoc_enabled and terminal_enabled.
Supported rates: 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600
where supported by termios. A /dev/serial/by-id alias must resolve to a
supported tty. The bridge takes TIOCEXCL and the cooperating serial
major/minor lease. Already-open handles and unrelated privileged programs
are not excluded. Use terminal_read with offsets and terminal_write for
UTF-8, terminal_write_bytes for binary base64 input (1–8192 bytes).
Close the terminal to release the port. No automatic reset/flash, DTR/RTS
control, parity or hardware flow-control options. Abrupt SIGKILL can prevent
restoring terminal attributes. Opening a physical port may affect attached
hardware; select the correct device before connecting.

## Workspace filesystem
file_stat reads metadata without following the final symlink. tree_change
copies or moves an explicit path within one writable workspace. Default is
dry_run; rejects existing destinations, links, special files, and moving
into descendants. Limits: 2048 entries, 64 MiB, 32 levels and a bounded
local walk. Move uses Linux renameat2 with RENAME_NOREPLACE; no cross-device
fallback. Copy creates private files/directories and does not preserve
ownership, timestamps or executable bits. A copy failure can leave partial
output in the destination; inspect it before retry. Advisory coordination
does not protect against non-cooperating writers changing the source.

## Background copy
copy_file_start accepts the same registered source/target device and
workspace names as copy_file, plus timeout (30–21600 seconds) and optional
idempotency_key. Requires admin/ad_hoc and a file-backed profile. The fixed
worker reloads the locally configured device policy; no user-supplied SSH
host or arbitrary worker argv. Uses existing binary upload verification;
up to 1 GiB. Progress (every 8 MiB and at completion), final SHA-256 and
outcome appear in job_snapshot/job_output. Use cancel_job to request
cancellation. A timeout/disconnect before upload commit may leave staging
data subject to the existing upload expiry. Check destination hash before
retry. The worker survives individual MCP requests; not necessarily machine
reboot or service cgroup shutdown. No automatic resume of the relay itself.
Do not poll faster than once per two seconds. File bytes do not traverse
the hosted GPT tunnel.

## Diagnostics
process_list reads own-UID /proc metadata (PID, PPID, process name, state,
RSS and cumulative CPU ticks), not arguments, environment or open files.
journal_tail and journal_follow require an exact locally allowed journal_units
entry, admin and ad_hoc. Existing OS permissions apply. Tail is bounded by
direct-command output size; follow runs as a job for 10–3600 seconds and uses
bounded job logs. Logs may contain secrets; use only for requested diagnostics.

## Docker
docker_enabled and docker_containers default to disabled/empty. Admin and
ad_hoc required. The agent targets the local rootless Docker socket if present,
otherwise /var/run/docker.sock. No permissions are added. docker_control
supports start, stop, restart, list and status; docker_diagnostics supports
list, status, bounded logs and resource statistics. Specific container actions
require an exact owner allowlist. No arbitrary exec, mount, create, image
pull, compose or privileged-container creation API. Docker daemon access
can be equivalent to root; do not grant socket access to an untrusted OS
user or assume these tool restrictions sandbox arbitrary admin commands.

## Debugging
debug_commands lists existing locally configured standard CommandSpec IDs.
debug_profiles exposes names and summaries; debug_start opens the approved
argv in the existing PTY with a cooperative hardware-debug lease. Profiles
can target installed GDB, OpenOCD, ST-Link/J-Link utilities as appropriate.
Use existing terminal I/O and close the session after use. This is profile
integration, not a bespoke debugger wire protocol or an automatic flasher.
Physical SWD/JTAG access, reset, memory writes and firmware operations require
the correct owner-approved profile and hardware. No additional device or
root permissions are granted.

## Verification
Tests cover virtual serial binary traffic, filesystem tree operations,
background copy of >5 MiB with SHA-256, policy gates and live job output.
Terra smoke tests use real Docker inventory, GDB prompt/version/exit and
a temporary systemd unit emitting a test marker. Physical UART/SWD/JTAG,
Docker mutations and Terra-to-Rock background relay are not yet verified.
