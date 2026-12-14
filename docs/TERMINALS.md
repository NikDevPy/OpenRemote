# Persistent interactive terminals (0.8.0)

Linux PTY sessions run as the agent OS user, not as root. The owner must
explicitly set role=admin, ad_hoc_enabled=true and terminal_enabled=true
in the device config. Default is disabled, including secondary profiles.
PTYs require a writable registered workspace; its directory is the initial
cwd, NOT a filesystem or command sandbox. An authorized admin can access
whatever the OS user can access.

Tools:
- terminal_start: absolute argv, workspace, rows/cols, optional resource,
  timeout 10–21600 seconds (default 3600).
- terminal_list / terminal_status: inspect sessions in the private agent state.
- terminal_read: bounded byte ranges, offset=-1 for tail; next_offset for polling.
  The output has UTF-8 text and lossless base64. Only the most recent 512 KiB
  is retained; truncated=true reports that earlier bytes were discarded.
- terminal_write: up to 8192 UTF-8 bytes, including newline and Ctrl-C.
  Returns actual accepted byte count; do not blindly repeat writes.
- terminal_resize: change PTY geometry.
- terminal_close: request hangup and escalation for the process group;
  poll status. A command that deliberately detaches can outlive a terminal.
- terminal_purge: delete a finished terminal's private retained state.

Four active and 32 retained sessions per agent state. Purge old finished
sessions before starting more. A detached worker survives MCP stdio disconnect,
but not necessarily tunnel service/cgroup restart, logout or reboot.
Output is held in memory while running and saved on normal worker exit;
an abruptly killed worker may lose it. Never send secrets in argv, terminal
input or logs; commands and their output may be visible to authorized clients.

## Shared resources (cooperative)

terminal_start and start_job accept an optional resource string, e.g.
firmware:watch-s3 or serial:/dev/ttyACM0. Serial paths and symlink aliases
normalize to the underlying character device major/minor. hardware_inventory
returns these resource keys and available device paths without opening ports.

The same named resource is exclusive while a cooperating PTY/job holds it.
A conflicting start returns terminal failed / resource_busy or a job status
resource_busy. Choose stable shared resource names for hardware or Git work.
Leases are local to the same host and Linux UID, even across agent state roots.
This is advisory coordination, NOT mandatory locking, an account security
boundary, or protection against run_argv, older agents, or external programs.
No permissions or device access are granted by the lease.
