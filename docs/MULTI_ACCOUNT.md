# Independent secondary ChatGPT account
The primary service and private plugin are not modified by the secondary installation.
Use separate Platform tunnel ID and restricted runtime key, independent config,
state, workspace and health port. The account owner must authorize the plugin
from the second ChatGPT account. Never copy the primary auth.json, runtime key,
or browser cookies.

Run on the device as its owner:
1. Run scripts/prepare_secondary.py once. This starts no service and uses viewer
   role, no dynamic commands, no desktop and no peers. Review the resulting config.
2. In the second account's Platform organization, create a private Secure MCP
   Tunnel with the correct ChatGPT workspace association and restricted runtime key.
3. Save the new key locally at ~/.config/openremote-agent-secondary/runtime-key
   (mode 0600) without printing it or sending it in chat.
4. Run setup_agent_tunnel.sh with OPENREMOTE_PROFILE=openremote-agent-secondary,
   OPENREMOTE_HEALTH_ADDR=127.0.0.1:18768, the official TUNNEL_CLIENT path,
   OPENREMOTE_AGENT_PYTHON set to a Python with the MCP dependencies, and the new
   tunnel ID. The setup pins PYTHONPATH to this source checkout.
5. Check readiness at http://127.0.0.1:18768/readyz and connect the new private
   MCP server from the secondary account; inspect its actual tool list.

Separate profiles on the same Linux UID are NOT an operating-system security
boundary. Grant admin/ad_hoc only if that account is fully trusted with the
entire OS user's data. For genuinely independent trust domains use distinct
OS users or containers, not just separate profile files. Do not copy the
primary SSH peers or unrestricted workspaces by default. Cooperative
job/file coordination is scoped to the agent state; two separate state roots
do not share those locks. In 0.8.0, PTY and background jobs can opt into a shared
named resource lease across profiles on the same host and UID. See [TERMINALS](TERMINALS.md).
Other commands and external programs do not participate.

The new tools search_files and host_metrics are viewer operations. git_inspect
and service_status retain admin/ad_hoc policy. Existing tunnel clients are
not upgraded or restarted by the preparation script. Peer servers need the
new version for the new tool calls.
