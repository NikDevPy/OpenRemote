# Privileged operations and Secure MCP Tunnel (0.8.0)

## Native local approval

The gateway remains an ordinary Linux user process and the tunnel unit keeps
NoNewPrivileges=true. A separate local user reviewer requests native Polkit
authorization only after an explicit command-review dialog (Cancel by default).
The reviewer invokes pkexec --disable-internal-agent with a fixed, protected
system executable and exact validated argv. No root shell, custom root service,
sudoers change, password argument, password prompt in chat, or stdin capture.
Polkit may use a valid existing authorization according to host policy; the
separate local review is still required. No authentication policy is altered.

Set privileged_enabled=true only in a trusted admin device profile. Allowed
actions: diagnostic (id -u), service_start/stop/restart for exact names in
privileged_system_units, apt_update if privileged_apt_update=true, and apt_install
for exact package names in privileged_packages. Defaults are disabled/empty.
APT can install dependencies and run normal package maintainer scripts. Review
the actual operation locally. No arbitrary argv with root privileges.

privileged_request returns a request ID promptly after submitting a local
user-service reviewer. privileged_list/status report metadata only.
privileged_cancel can cancel an unclaimed pending request, not an executing root
operation. A review expires after 300 seconds; execution may outlast the
review expiry or MCP deadline. Status authorizing_or_running deliberately does
not claim the password was entered or the command started. If the reviewer
disappears after approval, interrupted_unknown blocks further requests in that
profile until an owner checks the system and acknowledges the ambiguous result.
Do not retry mutations blindly.

On a supported GNOME desktop, systemd --user starts the reviewer in the normal
user context with the desktop session environment. If the display or graphical
Polkit agent is unavailable, the operation must fail closed; there is no
textual authentication fallback. The real graphical prompt requires local
verification. The owner can run the reviewer manually from the desktop using
the same Python interpreter and source checkout, when a pending request exists:

    cd ~/Projects/OpenRemote-v08
    PYTHONPATH=$PWD ~/Projects/OpenRemote/.venv/bin/python -m openremote_agent.privileged --state /absolute/agent/state --review REQUEST_ID

Local maintenance: --purge-finished, or --acknowledge-unknown REQUEST_ID only
after independently checking that the uncertain system operation is over.

Cooperating 0.8 agents on the same host/UID lock out MCP desktop capture/input
and clipboard while a privileged review is active. The old 0.7 agent and
arbitrary OS user programs do not participate. Close all remote desktop
sessions before entering credentials. Same-UID profiles and admin/ad-hoc
execution do not form an OS security boundary; use a separate OS user/container
for an independently trusted account. Do not enable privileged or ad-hoc
permissions in Secondary by default.

## Tunnel constraints verified 2026-12-14

Official reference:
https://developers.openai.com/api/docs/guides/secure-mcp-tunnels

Default service limits: 120s absolute request deadline including hosted queue
time; 10 MiB serialized envelope, including protocol overhead; 600 requests/min
per tunnel/calling application; 1000 queued requests per tunnel. Multiple client
processes do not multiply that allowance. Progress does not reset deadlines.

capabilities returns these documented reference limits, not live quotas, with
agent policy flags and local budgets. Use direct commands up to 60s, copy_file
up to 55s/4 MiB, batch_query up to 45s/256 KiB, binary chunks up to 128 KiB,
resumable transfers up to 1 GiB, jobs up to 6h and paced status polls (at least
2s recommended). Never use repeated calls to bypass platform limits or approvals.
The full tool discovery contract is tested for structured schemas, annotations
and a 1 MiB local budget, well below the platform envelope ceiling.

## Tunnel-client 0.0.23 migration

https://github.com/openai/tunnel-client/releases/tag/v0.0.23

The December 11 release disables embedded admin UI by default. Local /readyz
and /healthz remain available; explicitly enable admin UI only if needed on
loopback. Poll and response uploads must not be redirected. Keep the existing
0.0.20 binary and working profile until an isolated 0.8 canary passes discovery,
read/write confirmation, a detached job, reconnection, and rollback tests.
Do not copy the primary runtime key to Secondary. Its own Platform tunnel and
local private key file are required. No live tunnel upgrade was performed here.
