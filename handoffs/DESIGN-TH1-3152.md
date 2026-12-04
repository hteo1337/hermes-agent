# TH1-3152 · Reap standalone gateway startup children and serialize the next PID claim

Design for review · Security lane · `dispatch/TH1-3152` · base `289bff3125a`

## Decision

Use an owner-death pipe and a small guardian **inside each private child process group** for
standalone POSIX startup work that can hold resources. Establish the guardian before running the
payload. The owner keeps TH1-2663's timer and remains the PID in identify and on disk. A successor
waits for cleanup under the ordinary profile reservations. It sends zero cleanup signals.

The base already has the right death notification in `hermes_cli/process_identity.py` and
`process_supervisor.sh`: a sole write end belongs to the owner, and EOF survives SIGALRM and
`_exit(75)`. The current helper accepts bare PGIDs, prunes them opportunistically, and escalates
after a delay. `spawn_owned` registers after Popen, and MCP tracks the SDK child after stdio spawn
using a child-list delta. There are both unregistered-spawn and recycled-group windows. Reuse
the pipe model for this path and use a live group member as the signal authority.

Use the same implementation on macOS, Linux and WSL. An explicit managed launch (launchd
KeepAlive, systemd, s6, external supervisor) retains its existing lifecycle. Use run-side
supervisor classification after s6 redirect, never service availability or PPID. The one-off
GUI launchd job deliberately sets XPC_SERVICE_NAME=0 and is standalone. The timestamp wrapper
on the generated launchd path is the owner's parent. Its child is the owner, and TH1-2663
already bounds wrapper drain. A manual timestamp wrapper needs no separate descendant sweep.
Windows retains the existing job-object and ownership paths.

A postmortem PPID scan loses provenance after adoption. A successor killpg after a PID/start
or SID check has a check-to-signal race, including between TERM and KILL. A private gateway
group alone misses the SDK's own session and risks the foreground caller if isolation fails.
Linux subreaping handles adoption, with extra tracking needed for safe signaling, and has no
macOS equivalent. PDEATHSIG is Linux-only, follows the spawning thread, and does not contain
grandchildren. kqueue NOTE_EXIT detects death on macOS but supplies no descendant identity.
Neither OS needs a new kernel facility for the pipe or private group.

## Base evidence

- `gateway/run_bootstrap.py` starts the environment/toolchain probe before the profile claim.
  MCP discovery runs after PID claim and bootstrap control, before adapter startup and READY.
  Short launch probes also include Git and interpreter checks. Other possible pre-READY children
  depend on the enabled adapters, plugins, and MCP commands. HTTP/SSE MCP uses remote endpoints.
- The shipped SDK path starts stdio MCP in a separate session. The existing helper can cover
  a group once registration completes. A private gateway session by itself cannot cover this.
- See `.th1-3152-scratch/MEASUREMENT.md` for macOS commands, outputs, substitutions and Linux
  measurement limits. Linux/WSL behavior above is source analysis pending a disposable-host run.
- Base observations can delete stale `gateway.pid` before the winner reserves the profile.
  `ProfileOwnership.reserve` takes the flock and overwrites `gateway.lock` metadata immediately.
  Reservation lifetime is the open lock descriptor, not the JSON record. A stale Unix socket
  pathname is normally replaced by the PID winner at bind. Observation and bind are distinct.

## Spawn and cleanup state

1. After profile reservations and before startup payloads, establish an owner-scoped write end
   and a private receipt directory. Publish an atomic reference in each reserved home to the
   same boot receipt. Use canonical launch home, reservation set, uid, boot/PID-namespace
   discriminator, owner PID and exact start fingerprint, plus a random generation. Incomplete
   publication cannot precede a payload spawn. Open references and leases relative to trusted
   directory FDs with O_NOFOLLOW, verifying regular file, uid, mode and reserved-home scope. Move the parallel toolchain warm-up behind this
   fence. Inventory earlier subprocess calls at the implementation gate. Move any resource-
   holding startup call behind the fence or convert it to an in-process query.
2. Before each covered spawn, create a private per-spawn receipt and take its flock. Pass the
   locked open file description and read end to a small helper via explicit fd inheritance.
   The owner closes its copy of the lease **without unlocking** after spawn, including verified
   failure handling. The helper uses a fresh session (PID = SID = PGID) and verifies it before
   spawning. Record helper PID/start, SID/PGID and phase; publish this and confirm inheritance
   before executing the payload. Pass stdio, cwd and sanitized tool env through. No payload
   inherits its lease, death pipe, profile locks or control listener. The owner keeps the death writer immutable until OS teardown.
   Audit native fork/pre-exec paths as well as Python fork: CLOEXEC only closes at exec. Use
   close-on-spawn actions or prove that a fork path closes the writer immediately. A retained
   duplicate delays EOF and leads to a bounded pending-cleanup refusal. Never signal READY by
   closing the writer. Require bootstrap re-execs to precede receipt activation. Afterward,
   a same-PID exec must first drain the guarded startup children. A helper that starts after
   owner death sees EOF and declines launch. Death during spawn leaves the helper and lease
   in place. A payload cannot execute between an unprotected Popen and a later registration.
3. On EOF, signal TERM to the helper's **current private group** with `killpg(0, SIGTERM)`
   while ignoring TERM in the helper. Ensure the executed payload starts with normal signal
   dispositions. Wait at most one second, collecting direct-child exit via waitpid. Issue
   KILL to the same current group if potentially occupied, including the helper. A current
   member pins the group for both syscalls and no outside session can join it. Neither the
   owner nor the next owner is a member. On normal payload cancellation use the same
   per-helper control channel and bounded teardown. Return normal payload exit status when
   the group has drained. Keep helpers for pre-READY payloads that live past READY, through
   their normal lifetime. A pre-READY child that was still owned when the owner died after
   READY receives the same cleanup. Post-READY spawns keep their current path.
4. Distinguish never started, cleanly drained, and unresolved in receipts. A self-inclusive
   KILL releases the lease but does not prove all victims have finished exiting. Record
   escalation intent before the syscall and report it as such. A released lease with a
   nonterminal receipt means cleanup settled with an uncertain result. Permit normal startup
   to retry resource acquisition, within its existing budget. A busy lease means cleanup is
   pending. A wedged helper gives a bounded retryable startup refusal. A dead helper does
   not authorize replaying its numeric IDs. A successor crash releases its reservations;
   the helpers continue independently and the next contender reads the same receipts.

A process that calls setsid or changes its group leaves that helper's signal scope. MCP's
known setsid is handled at the wrapper boundary: the helper is the new session leader and
the actual MCP server inherits its group. Known separately grouped startup commands use
their own helper. An uncooperative third-party payload that daemonizes beyond the group must
run in foreground mode to receive this guarantee. If it escapes, log loss of coverage when
observable and leave it alone. Apply the same rule to privilege changes. POSIX waitpid only
reaps direct children. The OS adopter collects orphaned grandchildren. A zombie owns no
resource and never authorizes another signal. The OS may defer KILL for uninterruptible tasks.

## Successor claim and races

1. Discovery is read-only for PID, lock and receipt evidence. Preserve early compatible
   attach, live-owner and supervisor decisions. Startup age, an ensure timeout, a refused
   socket and an unreadable fingerprint grant no authority. The TH1-3142 unpinned ensure
   stops nobody. Pinned ensure and TH1-2662 restart retain their existing exact expected-owner
   verification and stop authority, then take the same successor path after that owner exits.
   New recovery never enters explicit stop paths or changes their existing signal-delivery
   guarantees, including the macOS numeric-PID delivery window.
2. Reserve the complete canonical home set in its existing sorted lock order. A held flock
   or foreign/maintenance holder refuses or waits only under the existing reservation rules.
   Keep the inodes. Snapshot old lock metadata under the flock before overwriting it, and
   read PID/boot receipts under the same reservation, including references in served homes.
   A contender must hold every required reservation before any stale-record mutation.
3. Validate record scope and identity. Exact live PID/start, live control identify, or
   inconclusive same-home ownership refuses the claim even with a free lock. Definite
   absence or PID/start mismatch permits stale **file** reconciliation under the locks.
   Namespace mismatch, malformed identity, or ambiguous I/O refuses with a diagnostic.
   Legacy records without receipts take the existing conservative file reconciliation,
   with no child cleanup. A recognizable legacy bare PID that is alive stays protected.
4. Under the reservations wait boundedly for any validated old standalone cleanup leases,
   using nonblocking flock attempts and the existing startup budget. Helpers require no
   profile lock to finish. A second ensure can observe a start or lose the lock, and cannot
   race cleanup or unlink the winner's PID. Match receipt owner generation and canonical
   reservation membership before consuming it. Preserve unfinished receipts across failed
   claims. A dead owner with a recycled PID is stale metadata; the process at that PID
   receives zero signals even if argv looks like Hermes.
5. Under the same reservations publish the new lock metadata and replace only the stale PID
   classified above. Retain the exclusive PID creation fence, using fully written private
   data and atomic exclusive publication on POSIX. If an unexpected record appears, reread
   ownership or refuse. Clear liveness caches after replacement. Remove only the new
   owner's own record on graceful teardown while still holding its lock, then release.
   Only the winner binds control. Verify existing path type, owner and pointer scope and
   refuse a live listener; reclaim an inert reserved-home socket and publish its pointer
   after bind. Recheck socket inode after the liveness probe. No scanning or arbitrary pointer-based unlink. Early identify stays starting
   until TH1-2663 commits READY. Recovery of a killed claimant repeats these checks.

## Files and functions

- `gateway/run_bootstrap.py`: wire classification, receipts, and claim into
  `_start_gateway_reserve_profiles` and `_start_gateway_claim_pid_file` before MCP and adapters.
  Keep reservations through PID teardown. Move `_start_gateway_early_environment_probe`.
- `gateway/runtime_ownership.py::ProfileOwnership.reserve`, `gateway/status.py`: add an
  acquire/observe/publish path for startup claims. Make all PID observation free of unlocked
  stale deletion, including legacy callers of `get_running_pid`. Remove the pre-reservation
  force-unlink in `_start_gateway_replace_existing_instance` and route it through the claim.
  Audit all teardown callers, including the shutdown watchdog, for exact-generation deletion
  under the held reservation. Keep maintenance callers and Windows behavior. `gateway/control_socket.py::_bind_posix` owns socket validation.
- `hermes_cli/process_identity.py`: add a startup-only protected spawn variant and a small
  stdlib helper entry. Reuse the existing pipe ownership concept. No bare-PGID fallback for
  protected children. Audit `tools/env_probe.py` and enabled adapter startup calls for wiring.
- `tools/mcp_tool_transport.py::_run_stdio`: use a startup-only stdio process factory with
  explicit fd passing. Preserve SDK stream framing, encoding, stderr, handshake timeout and
  cancellation. Track the returned protected process handle in `mcp_tool_lifecycle.py`.
  Exclude it from both snapshot-delta/legacy registration and the SDK's numeric stop fallback.
  All normal scoped teardown uses the helper control handle and waits for acknowledgement.
  Exclude protected subtrees from generic descendant snapshots and `reap_gateway_children`,
  including scoped-lock takeover and guarded restart. Prune at the protected root before
  traversing descendants. Keep the helper alive to handle EOF after an authorized owner stop.
- `hermes_cli/gateway_runtime{,_replace}.py` and detached launch/restart: preserve pins and
  bounded observation. No new stop mode, launcher PID contract, or public knob.
- Emit bounded records in the profile's startup/stdio logs and existing gateway logs:
  owner PID/start, generation, spawn class, helper identity, EOF, TERM, KILL intent, and
  lease wait/timeout or uncertain cleanup. Omit argv, tokens and child output. Capture
  signal exit or 75 from the launcher where available. EOF alone identifies owner death.

## Test plan and review gate

1. Red on the base: real stdio MCP begins holding a private resource, pause after payload exec
   before legacy registration, then hard-expire the owner. Its resource remains held through
   the next PID claim. Include an ordinary start probe and a same-group grandchild. Green:
   observe resource release within the bounded sweep and successful successor claim. Include
   a TERM-ignoring child, a normal cancellation, and the known MCP session boundary.
2. Negative controls: release before expiry and observe the same ready owner and live child
   across concurrent unpinned ensures. Exercise a genuine still-starting lock holder, managed
   and foreign owners, and a live unrelated process with a mismatched fingerprint behind an
   injected reused PID/PGID mapping. Assert zero signals, no stop marker and unchanged
   ownership. Repeat across TERM/KILL and crash injection, without attempting host PID churn.
3. Failpoints: kill owner before transfer, after inherited lease but before exec, and during
   registration, claim and publication. Kill the helper mid-sweep and kill a contender
   while waiting. Verify uncertainty, bounded retry, no numeric fallback, stable lock
   inodes, no extra owner or leaked fds, and teardown by exact generation. Test an inherited
   writer, same-PID re-exec, pinned restart with live protected children, and a delayed replacer resuming after
   the next owner claims the PID and socket. Cover birth
   read failure, early identify, socket/pointer collision and a deliberate setsid escape.
4. On disposable macOS and Linux, run a clean-env test through real `hermes gateway ensure`
   and detached `gateway run`, including macOS one-off launchd and Popen fallback. Repeat
   for WSL standalone before rollout. Capture actual children and fingerprints, SIGALRM
   and exit 75, old/new lock and PID state, socket and reservation, resource loss, and two
   ensures converging on one ready identify and successful ticket mint. Use sandbox-owned
   fixture labels only. Run the existing startup, pin, restart, ownership and MCP suites
   via `scripts/run_tests.sh`. Get design and security-lane review before implementation.

## Out of scope

General-purpose orphan scanning, retroactive cleanup for legacy launches, hostile daemonization
containment, external service and remote subprocess cleanup, post-READY spawn conversion,
automatic standalone respawn, managed service changes, and Windows changes.
