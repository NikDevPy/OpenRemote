# Gateway and desktop extensions (0.8.0)

## Copying between registered devices

copy_file relays binary chunks directly through the gateway process without
returning the bytes to ChatGPT. Source and target must be registered device IDs;
each endpoint enforces the existing workspace/role policy. For SSH peers, the
gateway opens one MCP session per distinct device and reuses it across chunks.
Maximum 4 MiB per synchronous copy, 55-second deadline. Larger files still
require the existing resumable transfer tools. The destination SHA-256 must
match the original source hash; the default is create-only. Replacements
require expected_existing_sha256. A failure before final commit attempts
upload cancellation; inspect the target after any uncertain result. An
unreachable endpoint can leave a pending upload eligible for expiry cleanup.
No ownership, executable mode or other metadata preservation is promised.

batch_query accepts up to 12 explicitly allowlisted read-only queries across
devices, with individual statuses and a combined 256 KiB result budget.
Maximum 45 seconds. Arguments cannot override the selected device. No
arbitrary commands, nested batches, clipboard, screenshots or mutation tools.
Some queries (Git/service diagnostics) require admin despite being read-only.
The operation is sequential and does not provide a consistent snapshot.

## Graphical access

On Linux GNOME/Wayland, the existing owner-confirmed XDG RemoteDesktop portal
remains the only graphical control backend. Each independent agent state
now has a distinct owner-private Unix socket and portal worker. Same-state
MCP clients can reuse a consent session. Distinct states request separate
native consent. This is not a security boundary between processes with the
same UID. A new source or additional permission requires reconnecting.

desktop_connect accepts source=monitor (default) or window (owner chooses in
the native dialog), and clipboard=false by default. Clipboard requires the
local configuration desktop_enabled=true and desktop_clipboard_enabled=true,
an explicit clipboard=true request before Start, and the portal's
clipboard_enabled result. Clipboard writes and window actions additionally
require desktop_input_enabled=true and the portal's input grant.
No user data is read automatically. Plain-text clipboard is bounded to 4096
UTF-8 bytes; no file/HTML clipboard, persistence or clipboard-history API.
The worker serves selection transfers while its consent session is active.
Clipboard owner changes and session revocation invalidate cached selection.
A compositor without the necessary portal support may refuse the operation.

desktop_window_action sends fixed GNOME shortcuts through the consented input
session: cycle, toggle_maximize, minimize, close. They act on the currently
focused window, not a window ID. The response means a shortcut was sent,
not that the requested GUI effect occurred. Verify visually; shortcut
bindings and compositor restrictions vary. There is no unrestricted window
enumeration, hidden activation, shell extension or input bypass.

Reference: https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Clipboard.html

## Verification boundaries

Local and independent stdio MCP peer transfers are tested. Actual remote SSH
peer transfer requires an online authorized peer and a test destination.
Desktop policy, socket separation, mocked portal calls and pipe-based
clipboard data transfer are tested. A live clipboard/window test requires
owner approval in the actual GNOME dialog; do not read existing clipboard
contents or close real user windows for a smoke test.
