# Development and diagnostics tools (0.8.0)

## Batch files and archives

All paths are relative to a registered workspace; writes require operator role
and write access. Directory traversal and symbolic-link traversal are refused.

- batch_read: 1–16 UTF-8 paths, up to 256 KiB combined content, per-item SHA-256
  and status.
- batch_edit: 1–16 explicit edits, each with path, content and expected_sha256
  (null means create-only). Defaults to dry_run=true. All entries are checked
  before any write, then the batch holds existing per-file advisory locks.
  Each file replacement is atomic. The entire batch is NOT a transaction;
  partial_failure reports applied, failed and not_attempted items. Changes
  made by non-cooperating processes may still race. Re-read hashes before retry.
- make_directory: one new directory, with an existing parent.
- archive_list: inspect supported safe ZIP entries.
- archive_create: explicit regular files, up to 256 entries / 64 MiB total.
  Creates a new ZIP and never overwrites an existing destination.
- archive_extract: new destination directory only; dry-run by default.
  Stored/deflated ZIP entries only; rejects absolute paths, traversal, links,
  special files, encrypted entries, duplicates, file/directory conflicts and
  excessive expanded size. A decompression or I/O failure may leave already
  extracted files in the newly created destination; no unsafe recursive cleanup.
  TAR, RAR, 7z, ownership and permission restoration are not supported.

## Git and systemd

git_inspect also supports head, diff_patch and staged_patch, subject to the
existing direct-command output limit. git_change supports stage (explicit
paths), commit (all staged files), branch_create and switch; no force, reset,
clean or push. Requires admin role, ad_hoc_enabled and git_write_enabled,
plus a writable approved repository root. Git runs as the agent OS user and
may execute repository hooks/configured helpers. Review staged changes before
committing. The cooperating repository lease does not prevent external Git
processes or other command mechanisms from racing.

service_control supports start/stop/restart of explicitly permitted systemd
user units, requires admin and ad_hoc_enabled. The unit name must appear in
owner-maintained user_service_units; no system-level service changes or sudo.
The result means the systemd request was accepted, not that activation
finished. Poll service_status to confirm. No service is allowed by default.

## Local diagnostics

network_inventory returns local interface names, addresses, counters, state
and speed when available; no packet capture or remote probing. gpu_metrics
returns Linux DRM information and, where available, local NVIDIA SMI
utilization, memory and temperature. Missing sensors are omitted or null.
Both are read-only viewer operations.

## Owner configuration

git_write_enabled defaults to false. user_service_units defaults to [].
No existing agent is granted new write permissions by upgrading the source.
These tools are not an OS sandbox for admin/ad-hoc commands.
