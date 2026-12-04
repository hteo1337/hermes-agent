# TH1-3152 · Reap standalone gateway startup children and serialize the next PID claim

Design revision · Security lane · `dispatch/TH1-3152` · evidence base `289bff3125a`

## Decision and scope

Use a death pipe and a guardian inside each covered child group on standalone macOS, Linux and
WSL. TH1-2663 retains the hard deadline and the owner PID. Use run-side supervisor classification
after s6 redirect. The one-off GUI launchd job with `XPC_SERVICE_NAME=0` is standalone. The timestamp
wrapper is the owner's parent and keeps its existing drain budget. Managed launches and Windows
retain their child lifecycle. The ensure service rule below applies regardless of launch mode.

Coverage is limited to children started through the protected startup seam and descendants that
stay in its private group. A payload must stay in the foreground and preserve group membership for
coverage. Hostile daemonization, credential changes that impede signaling, arbitrary native forks,
external supervisors and remote work are outside that guarantee. An observed escape gets a
diagnostic and no cleanup signal. Post-READY spawns keep their current lifecycle. Guardians of
covered startup children remain responsible for those children after READY.

The Darwin base probe used the real SDK spawn and SIGALRM, with a file flock as the child resource
and a stub control listener. It reproduced a resource held past successor PID claim. See
`.th1-3152-scratch/MEASUREMENT.md`. Production socket, READY and ensure behavior still need testing.

### Review decisions

- **C1** · Publish POSIX reservation metadata atomically to a private `gateway.lock.json` beside
  the stable flock inode. Read legacy inode metadata for older writers and retain strict claim
  validation of both sources.
- **C2** · A smaller successor may read a referenced former generation's anchor outside its new
  reservation set. The former owner must be gone and the successor must acquire every old lease
  and prove group absence. Only the newly reserved homes may receive new publications.
- **C3** · Use the generation locator for managed Linux and macOS launches too. Their PID record
  marks them as managed so existing child lifecycle rules still apply. Legacy fixed paths remain
  untouched.

## Ensure authority

**E1 · Service requests.** Ensure may discover an installed service and attach or wait for its
owner. With an absent owner and an installed service, return a service-specific refusal if bounded
observation yields no attachable owner. Do not call `start_existing_gateway_service` from ensure,
including after a second absent observation or a successful pinned retirement. No service refresh,
systemd start/restart, launchd bootstrap/kickstart/bootout, s6 start or unmanaged fallback for that
service target. Even start-only requests can execute a generated `gateway run --replace` and stop
a racing owner. Apply this to the requested home and its resolved multiplexer target. Discovery
errors or inconclusive service state fail closed. Explicit service management remains available.

**E2 · Direct requests.** Unpinned ensure writes no stop marker and has no owner-stop path. With
definite absence and no installed service, it may start only a non-replacing unmanaged contender
that cannot redirect into a service start. The contender may lose the reservation and then ensure
observes the winner. Pinned protocol replacement and guarded restart retain their exact expected-owner
checks and existing delivery guarantees. After retirement, a new owner still follows the claim
procedure. Startup age, an ensure timeout and an inaccessible socket grant no stop authority.

## Owner-wide STARTING rules

**S1 · Admission and signals.** Install a process-wide startup policy before any startup spawn or
background worker, and before third-party startup callbacks. Carry it across thread hops and served
profiles. Once classified standalone, require every resource-holding or descendant-capable startup
command to use the protected factory. Only explicitly admitted bounded read-only probes with no
descendants or retained resources may use ordinary exec, with no legacy registration or group
cleanup. Run pre-classification probes under the same restriction. Move the toolchain warm-up
after reservation and use the protected factory. Defer unsupported optional startup hooks until
READY or refuse startup if they are required. The scope cut excludes unmanaged plugin subprocess
entry points from supported standalone STARTING.

`spawn_owned` checks the policy before Popen and routes to the protected factory or refuses.
Reject legacy registrations and supervisor creation at their common `process_identity` entry
points during STARTING, including from off-loop callers. Require an empty legacy registry and no
active shell supervisor when entering standalone startup. Disable generic child/group sweeps,
including MCP orphan cleanup, ledger reaping, scoped-lock takeover and gateway shutdown sweeps on
behalf of this STARTING generation. Takeover and restart callers may stop a separately authorized
owner, but cannot sweep its STARTING descendants or protected subtrees. For a covered group, only
its guardian sends TERM or KILL. Cancellation and shutdown go through its control channel.
Admission and the READY transition share one gate so a racing spawn stays on its admitted path.
After READY, legacy sweeps may target only positively tracked legacy children. Disable blanket
scans for this owner, including SDK numeric cleanup for protected transports. Losing a guardian
or adopting an unclassified descendant cannot put its group on the legacy list. The expiry
handler exits the owner and leaves the sweep to its guardians.

**S2 · Descriptor custody.** Arm the death pipe after acquiring all reservations. The owner alone
holds the writer and the reservation descriptors, all non-inheritable. Use one explicit descriptor
allowlist at each supported exec boundary, closing everything else in the child before user code
or exec failure handling. Ordinary probes and post-READY child execs may receive their stdio and
declared application descriptors. Guardian spawn additionally gets only the death reader, its
locked lease and its control endpoint. Guardian payload spawn strips all three and passes only
stdio and declared payload descriptors. Never put a writer or reservation FD in an allowlist.
Use spawn file actions or the subprocess close-FD path with no application pre-exec callback.
The transient fork-to-exec child may only perform those actions and exec or exit immediately.

After acquiring the first reservation, the supported owner path forbids fork-only children,
fork-based workers, arbitrary native spawn callbacks and owner re-exec through process exit.
Before reservation, supported bootstrap re-exec follows TH1-2663's original deadline and signal
setup. Required startup components that need an excluded primitive fail admission. Enforce this
in the Hermes launch paths and supported adapters. This is a contract for those paths, not a
sandbox for code invoking native primitives directly. EOF proves owner death within that boundary.
Keep the writer open through READY and graceful shutdown until OS exit. Reservation conflicts
are diagnosed at reservation time, independently of any later lease timeout.

**S3 · Guardian and receipt.** Before allowing a protected spawn, publish a boot generation and
canonical home-set reference under every reservation. Include uid, boot/PID namespace and owner
PID/start fingerprint. Validate references and leases relative to trusted directory FDs with
no symlink following and exact ownership, mode and scope checks. Retain the same lock inodes.
Create and flock a per-spawn lease before helper spawn. Transfer its open description and close
the owner's copy without unlocking. Start the helper as a fresh session leader and verify its
PID equals its SID and PGID. It aborts launch on EOF. Before any payload may execute, atomically
publish its group number and a phase of `may-have-executed`. Until then the receipt is
`never-authorized`. Interrupted publication must leave one complete phase. Keep helper start
fingerprint and SID in bounded diagnostics. Keep the PGID on disk solely for C2's absence probe.

On EOF or cancellation the helper ignores TERM itself, sends TERM to its own current group with
`killpg(0, SIGTERM)`, waits up to one second and collects direct-child status. The payload starts
with normal signal dispositions. If the group may still contain victims, record KILL intent
and send KILL to the same current group, including the helper. The helper is a live member at
each syscall. The SDK stdio command inherits that group instead of creating its own session.
Other commands requiring a separate group get a separate guardian. The OS adopter reaps orphaned
grandchildren. Normal payload completion returns its exit status; it cannot mark cleanup
confirmed solely from direct-child waitpid. Group exit can be delayed by the kernel.

**S4 · MCP preflight.** Preserve OSV preflight on the original command, then resolve cached npx.
`_run_stdio` → `_preflight_stdio_command` → `_packaged_npx_entry` can run a 600-second
shared-prefix install only when `pm.user_facing.applies()` selects a sealed Windows payload.
Keep that guard before any installer spawn. Exclude this installer from the POSIX guarantee
because the supported POSIX path cannot reach it. Any future POSIX installer must enter through
the protected factory. Ordinary POSIX npx cache misses execute inside the guarded stdio group.
Preserve the SDK framing, encoding, stderr, handshake deadline and cancellation via an explicit
process handle. Skip child snapshot deltas and preflight/reconnect sweeps for the protected path.

## Successor claim and teardown

**C1 · Reservation.** Discovery is read-only for PID, lock, control and receipt evidence.
Reserve the whole canonical home set in its existing sorted order, including served homes.
Snapshot old metadata before overwriting it. Refuse on live exact PID/start, live control
identify, foreign/maintenance holder, namespace mismatch, invalid scope or indeterminate
ownership. A live recognizable legacy bare PID stays protected. Definite absence or fingerprint
mismatch permits stale PID reconciliation only under all reservations. Preserve exclusive PID
publication, reread or refuse on an unexpected publication race, and clear liveness caches after
replacement. Legacy records without receipts carry no authority to clean up children.

**C2 · Claim gate.** With reservations held and the exact former owner proven gone, wait within
the existing startup budget for all validated old leases. Hold each acquired lease through the claim decision. A free lease permits claims for
`never-authorized` directly. For `may-have-executed`, require both a free lease and ESRCH from
a same-namespace `killpg(recorded_pgid, 0)` existence probe. The group number is observational
only. A live or reused group, EPERM, malformed evidence or other indeterminate result cannot
authorize claim. With the lease free, no helper can start another payload. Absence of the group
means the covered members have exited their group lifetime; resource acquisition itself still
uses the normal bounded startup path. A free lease, direct-child waitpid or KILL intent alone
never counts as cleanup. If the group stays present, refuse before publishing PID, preserve
receipts and report retryable cleanup pending. A later contender repeats the same gate.
Cut automatic recovery when an orphan survives helper loss or the recorded number is reused
throughout the budget. The successor never delivers TERM or KILL to resolve either case.

**C3 · Socket and pointer.** For a new Linux or macOS generation use a fresh mode-0700 socket
directory at a short trusted path and a generation-specific locator in the reserved home.
Publish the generation in the exclusive PID record and make new clients resolve only that
generation's locator when the record is present. A missing locator for a live owner under its held reservation
means STARTING. Consult legacy fixed paths only for legacy discovery, preserving legacy owner
checks and pins. This cuts in-place socket reclamation and old-client attach to the new locator.
Pre-bind a non-inheritable AF_UNIX socket with restrictive permissions and pass the listening FD
to asyncio via `sock=` with pathname cleanup disabled or absent. Bind fails on any collision.
Publish the locator exclusively only after listening and while holding every reservation.
Never unlink a pre-existing colliding socket or pointer, including a legacy fixed path.
Crash leftovers are inert generations. No automatic sweep of stale socket/locator paths.
Same-generation early identify remains STARTING until TH1-2663 commits READY.

**C4 · Exit order.** A single idempotent teardown owns the listener, locator, PID and reservations.
Normal exit revokes tickets, closes and quiesces the listener and publishing handlers, removes
only the generation's own socket and locator, then removes its exact PID record and releases
reservations last. Hold all reservations through the last mutation. Remove separate PID, lock
and control atexit hooks. One atexit fallback follows the same order if synchronous close and
quiescence are proven. Otherwise leave descriptors and records for OS exit and successor
reconciliation. Forced exits, including the shutdown watchdog and hard startup deadline,
perform no PID, pointer or socket deletion or explicit unlock. OS exit closes descriptors.
Do not assume the kernel closes the reservation after the listener. A successor checks exact
owner absence and uses a fresh locator and socket even if those closes overlap. A failed
claim before listener publication may release its reservations after rolling back only its
own publications. This ordering also applies to the POSIX legacy listener teardown paths.

## Implementation seams and acceptance

Wire policy and claim in `gateway/run_bootstrap.py` and `gateway/runtime_ownership.py`, with
read-only observation in `gateway/status.py`. Remove pre-reservation force-unlink on replacement.
Put socket ownership in `gateway/control_socket.py` and fix watchdog/forced-exit call sites.
Wire the service restriction in `hermes_cli/gateway_runtime{,_service}.py`, retaining explicit
service management. Put protected spawn admission in `hermes_cli/process_identity.py`, and wire
the MCP transport, config and lifecycle seams. Log bounded phase, identity and refusal evidence
without argv, tokens or child output.

1. Race both second-absent service observations with managed arrivals, including stale systemd
   and loaded launchd definitions. Assert zero manager mutations, stop markers and stop signals.
   Verify pinned direct replacement and guarded restart still require their exact pins.
2. Reproduce the SDK registration gap red on base. On the new path cover a same-group grandchild,
   TERM-ignoring child, cancellation, POSIX npx cache miss and the packaged installer platform
   guard. Exercise `spawn_owned`, direct legacy registration and sweeps on multiple threads.
   Assert zero legacy group signals during STARTING or to protected subtrees after READY.
3. Kill a helper before TERM with a live resource holder. The free lease must yield a bounded
   refusal, no successor PID and no signal replay. Separately pause victim exit after KILL
   intent and lease release. Assert no claim while the group remains, then verify resource
   acquisition and claim after exit. Inject PGID reuse and probe failures and require refusal.
4. Inject death before transfer, after lease inheritance, during claim and after listener bind.
   Test concurrent contenders, forbidden fork/re-exec, descriptor allowlists, live legacy/foreign
   publishers and injected socket/pointer collisions. Assert no collision unlink, stable lock
   inodes and ordered normal, atexit and forced teardown, including a wedged watchdog target.
5. On disposable macOS and Linux run real `hermes gateway ensure` and detached `gateway run`,
   including one-off launchd and Popen fallback, then repeat on WSL standalone before rollout.
   Observe SIGALRM/exit 75, old and new PID/lock/locator state, child resource release, and two
   ensures converging on one READY identity and ticket. Run relevant suites via
   `scripts/run_tests.sh`. Linux/WSL measurement is an acceptance gate, not a design revision gate.

## Review resolution

- Service-label stop after second absent observation → **E1–E2**.
- Uncovered `spawn_owned` and legacy numeric signals → **S1**.
- Socket collision and listener/locator/PID/lock teardown → **C3–C4**.
- Free lease with uncertain exit → **C2**, tested separately in acceptance item 3.
- Death writer and reservation custody → **S2–S3**.
- Packaged-npx preflight → **S4**.
- Receipt field cut → **S3**, with PGID retained only for **C2**.
