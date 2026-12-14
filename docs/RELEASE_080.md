# OpenRemote 0.8.0 release candidate runbook

## What is staged

84 MCP tools; current release candidates preserve the primary 0.7.1 service.
The GUI adds an Engineering page displaying policy flags and local session
metadata. Secondary gets independent window/preferences and no shared
autostart toggle. Use explicit --config for each profile. The GUI is a
dashboard, not a policy editor or a terminal/serial frontend.

Run scripts/audit_profiles.py with explicit primary and secondary config
paths before connecting the secondary account. It checks private file modes,
non-overlapping root/state, distinct device IDs, and the initial viewer
policy. The audit is not an OS security boundary; both profiles run under
the same UID. Do not grant the secondary arbitrary command or Docker access
unless the account owner trusts it with all data accessible to that UID.
Use separate Linux users for independent trust domains.

## Gates

- Full Python test suite including Qt offscreen tests.
- 84 structured MCP tool schemas under the 10 MiB hosted envelope.
- Two independent stdio MCP sessions: primary read/write and detached job
  reconnect; secondary cannot read primary's sandbox or launch mutations.
- Check real secondary --doctor and native GUI preview.
- Hosted test still requires an independent secondary tunnel ID and runtime
  key from that account's authorized Platform organization.
- No primary cutover before a verified alternate control path and explicit
  rollback plan. Do not restart the only management connection mid-request.
- Real Polkit review/authorization, UART, SWD/JTAG, and physical inter-device
  relay remain acceptance gates for those features.

## Secondary onboarding

Use the secondary account to create a private Secure MCP Tunnel. Store the
new restricted runtime key locally in the prepared secondary config folder
with mode 0600; do not paste it into ChatGPT, terminal history, or any
primary profile. The preflight does not create, display, or copy keys.
Use scripts/setup_agent_tunnel.sh with OPENREMOTE_PROFILE=openremote-agent-secondary,
OPENREMOTE_HEALTH_ADDR=127.0.0.1:18768, the prepared agent config, Python
with MCP installed, and tunnel-client 0.0.23. See docs/MULTI_ACCOUNT.md.
Then authorize the private MCP connection in the secondary account and
verify actual hosted tool discovery, a read-only request, and permission
denials. Only after those pass consider a separate owner-approved expansion
of secondary permissions and a controlled primary migration.

No claim of hosted compatibility is made by local stdio tests alone.
