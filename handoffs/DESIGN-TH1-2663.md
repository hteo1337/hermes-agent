# TH1-2663 · Bound gateway startup with an owner-side kernel timer

Revision 3 · Security lane · `dispatch/TH1-2663` · base `5a21c09f8d3` · rev2 `5650dcb8566`

## Decision

Arm POSIX `signal.setitimer(ITIMER_REAL, ceiling)` once per boot with SIGALRM
unblocked and at SIG_DFL. Its default action kills even under a GIL-held hang.
Fleet delivery stays checkout plus restart, with no native extension. Scope the
gate to macOS and Linux (including WSL and s6). Keep Windows watchdog behavior.
Linux CLOCK_MONOTONIC and XNU microuptime/non-continuous callouts exclude
suspend and ignore settimeofday. Use `time.monotonic()` for the awake deadline.

Arm 1,200 awake seconds before config, heavy imports where possible, and owner
discovery. Read `gateway.startup_hard_timeout_seconds` once for the owning profile.
Accept positive, finite, timer-representable numbers, excluding booleans. Invalid
values use the fatal-config path. Apply configured duration minus original elapsed
time, with immediate exit 75 if the fallback or the new deadline already elapsed.
Round positive sub-resolution intervals up to one tick. Keep the fallback live
until replacement. Progress leases, reloads and client retries never renew it.

Python watchdogs retain progress diagnostics. Owner self-exit covers unattended
expiry even without a supervisor or a working Python thread. Preserve TH1-2662's
exact expected-owner guard for verified upgrades. Startup recovery uses existing
ownership arbitration without a client stop or durable stop claim.

## State machine

| Transition | Action |
| --- | --- |
| New → STARTING | On the main thread assert SIG_DFL, an unblocked SIGALRM and an unused timer slot before arming. Check the inherited mask without changing it. Fail explicitly if the invariants fail. Record the original monotonic start and arm the fallback before spawning threads. Deduplicate entry hooks for the same boot. |
| STARTING → EXPIRED, Python | Under one process-local lock, claim EXPIRED once. Release the lock, then exit 75, with any existing bounded diagnostics or exit escort behind that claim. Leave the kernel timer armed through diagnostics and exit. Other contenders finding EXPIRED cannot publish readiness or initiate another exit path. |
| STARTING or EXPIRED → process death, kernel | ITIMER_REAL posts SIGALRM. If the default action wins, the owner dies by signal. There is no Python state transition or cleanup prerequisite. |
| STARTING → READY | After runner startup, API bind and preload, eligible secondary start or parking, and cron and housekeeping setup, require a live API task, a running runner and no drain. Perform the ordered commit below. |
| STARTING → ordinary failure or stop | Use the existing exit verdict, with the hard timer still active until process exit. During startup teardown keep admissions closed. |
| READY → ordinary lifecycle | Startup enforcement is retired. New post-ready loop probes, service watchdog, drain, manual stop and verified upgrades follow their existing contracts. |

The main thread runs the asyncio loop via `asyncio.run` at
`gateway/run.py:5069` and `hermes_cli/gateway.py:4529`. On that thread, with the
same lock used by both Python watchdogs, commit READY in this exact order.

1. Check STARTING and compare `time.monotonic()` with the awake deadline computed
   from the original arm-time sample. At or after the deadline, claim EXPIRED and
   exit 75 without committing. If a Python watchdog already owns EXPIRED, leave
   admissions closed and allow that exit or the kernel deadline to finish.
2. Install `signal.signal(SIGALRM, _deadline_handler)`. The handler reads
   state without the lock (the main thread may already hold it), returns for
   READY, and otherwise calls `os._exit(75)`.
3. Cancel with `signal.setitimer(ITIMER_REAL, 0)`.
4. Store READY.
5. Release the lock. Publish on the owner loop with no intervening await.
   In notify mode send READY=1 successfully before publishing the local
   descriptor and opening admission. Start systemd watchdog feeding only after
   successful notification. Early identify reports starting until descriptor
   publication. Diagnostics and hosted-service startup follow the commit.

The swap through the READY store consists solely of the two signal operations
and the state store. Prepare arguments and use a plain state slot. There are no
callbacks other than signal delivery, lock acquisitions, I/O, logging or awaits.
The calls update kernel signal/timer state without waiting for a worker or peer.
A GIL-held stall inside these few bytecodes is still unbounded by this design.
Before the swap the default action can kill without Python. A SIGALRM handled
after the swap and before READY exits 75, including one pending at the swap or
posted by XNU after cancellation. That covers the stale deadline sample when
the expiry signal is handled in the window. A signal first handled after READY
returns. CPython dispatch can lag kernel posting, and a disarm before posting
can cancel the alarm. This is a deadline check plus signal arbitration, with a
narrow handoff window. Keep the caught disposition for the life of the image
so tool execs get SIG_DFL. A waiting startup watchdog rechecks state under the
lock and drops a stale expiry after READY.

Reserve SIGALRM and ITIMER_REAL. The other Hermes SIGALRM use is the separate
`hermes_cli/cli_single_query.py` command. Check disposition and timer at READY
and periodically from existing Python watchdogs while STARTING, including after
loop bind when enabled. On change, claim EXPIRED before bounded critical logging
and exit 75. Integrity checks are best effort and `getsignal` can miss native
changes. Audit dependencies and test boot libraries for signal ownership.

Fork clears the timer but inherits mask and disposition. Discard inherited gate
state in the child without using its parent's lock or expiry authority. Exec
preserves the timer and resets caught handlers. A supported pre-ready gateway
re-exec explicitly establishes SIG_DFL and an unblocked mask and re-arms the
original deadline's remainder before config or threads. A new boot after READY
gets a fresh budget. Audit ordinary child exec for default SIGALRM and no timer.

## Files and functions

- Add a small stdlib-only hard-gate module beside `hermes_startup_watchdog.py`.
  Arming and hard-config errors propagate outside existing soft-watchdog
  suppression. The hard gate remains active with soft-watchdog opt-out.
  Use a shared validator for the owning profile and explicit config files.
  Add the key to `hermes_cli/config_defaults.py` and the gateway config reference.
  Log arm, re-arm and READY outside the handoff with PID and budget or elapsed
  time. The supervisor records signal death when app logging cannot run.
- In `StartupWatchdogHandle._fire` and its exit escort, and in
  `gateway/run_startup_liveness.py::start_loop_liveness_guards` and
  `gateway/shutdown_watchdog.py::start_loop_liveness_watchdog`, claim startup
  expiry before dumps, ledger updates or exit escort creation. Keep startup and
  runtime probe epochs distinct. Drop pre-ready strikes at READY and require
  fresh post-ready misses before a runtime liveness exit.
- Commit in `gateway/run_bootstrap.py::_start_gateway_runtime` at
  `gateway/run_runtime.py::publish_gateway_runtime_ready`. Audit
  `gateway/control_socket.py::_session_ticket`, the session API and inbound
  admission. Preserve early identify during store opens. Fence ticket minting
  and session work until publication.
- Preserve starting-owner protection on observation and replacement recheck,
  including legacy identify, in `hermes_cli/gateway_runtime.py::ensure_gateway_runtime`
  and `hermes_cli/gateway_runtime_replace.py::replace_incompatible_owner`.
  Preserve reservations, instance locking and PID/start fingerprints in
  `gateway/status.py`. Exercise two Desktop-equivalent callers and a CLI caller
  through isolated client code.

### Entry coverage

| Path into the gateway loop | Hard-arm site and config |
| --- | --- |
| `hermes gateway run` / `python -m hermes_cli.main … gateway run` → `_cmd_run` → `run_gateway` → `asyncio.run` (`hermes_cli/gateway.py:4529`) | Early `hermes_cli/main.py:63` argv hook before the soft watchdog and heavy imports. Idempotent backstop at the start of `run_gateway` before conflict checks. Apply the shared hard override once alongside `_apply_startup_watchdog_config`, independently of its best-effort soft logic. |
| Generated launchd and systemd services, the s6 supervised child, and detached launchers including Desktop/CLI `gateway ensure` and guarded restart successors | They launch `gateway run`, covered by the same hook and backstop. The s6 child has its own gate. The static s6 heartbeat does not run the loop. Windows keeps existing behavior. |
| `gateway start` with no installed manager, foreground branch of `_cmd_start` | `run_gateway` backstop. Managed or detached branches go through the service or child above. Web `ops.start_gateway` spawns the CLI `gateway start`, and the web restart route dispatches lifecycle commands. Neither web process becomes an owner. |
| `python -m gateway.run` / direct `gateway.run.main` → `asyncio.run` (`gateway/run.py:5069`) | Script/module `__main__` guard near the top after bootstrap, before the heavy imports, plus idempotent backstop at the start of `main`. Apply profile or explicit `--config` override before starting the loop. Library imports leave the gate alone. |
| Legacy `python cli.py --gateway` / `cli.main(gateway=True)` → `_run_legacy_gateway` → `asyncio.run` (`cli.py:1619`) | Arm in the legacy entry before importing `gateway.run` and before the soft watchdog. Use an early script-only check before heavy CLI imports for the advertised invocation, and use the shared profile override. Retain the command because `cli_info_lines.py` advertises it and `gateway/run.py` documents it. Desktop's `update --gateway` flag is for update IPC. |
| `gateway.run.start_gateway` → `gateway.run_bootstrap.start_gateway` | These are coroutine lifecycle functions, covered by their process callers above. Embedded/test callers explicitly opt in at their own process entry. The remaining `asyncio.run` matches drive other coroutines, including gateway chat/connection clients. |

### s6 redirect and notify-mode publication

- In `hermes_cli/gateway.py:4818`, after successful s6 start dispatch and before
  printing or entering either heartbeat, retire under the startup lock. Honor
  a prior expiry claim or an elapsed deadline. Swap SIGALRM to SIG_IGN, then
  cancel ITIMER_REAL and mark the redirect retired so queued Python watchdog
  actions yield. Stop the soft startup watchdog too. SIG_IGN discards pending
  delivery and covers a late callout. It is confined to this terminal redirect:
  service dispatch is already complete and the only exec is the same-PID
  `sleep infinity` heartbeat. The OSError fallback parks in-process and neither
  heartbeat path spawns tool subprocesses. Retain SIG_IGN on both paths.
- At `gateway/run_shutdown.py:1611`, separate readiness notification from
  `SystemdWatchdog.start()`. Detect notify mode from systemd's notification
  socket and require success regardless of runtime watchdog availability.
  Use `gateway/systemd_notify.py:21`'s nonblocking send result. Make at most
  three immediate attempts after READY commit, then `os._exit(75)` if all fail.
  Keep descriptor/admission closed until success. A successful send means the
  datagram was queued. The manager's activation deadline covers missing
  acceptance. Outside notify mode publish without a notification.
- Generate finite `TimeoutStartSec=ceil(max(1200, configured_ceiling) + 60)s`
  for notify units in `generate_systemd_unit` (Linux/WSL, user and system).
  Read the target profile's value with the same validator. Verify the computed
  duration is representable as a finite systemd timeout. The 60-second margin
  covers pre-arm work and publication. Refresh/reload the unit for ceiling
  increases before starting with the new override. Remove boot-time
  `EXTEND_TIMEOUT_USEC` renewal in `gateway/run_adapters.py`; keep simple-unit,
  runtime watchdog, stop deadline and restart/fatal-config policies.
  Check the loaded setting after rollout with
  `systemctl --user show -p TimeoutStartUSec <unit>` (omit `--user` for system
  units), including any drop-ins, and confirm the unit becomes active.
- Assumption: size the supervisor margin at 60 seconds and use three immediate
  nonblocking notification attempts. For a post-READY publish hang, rely on
  enabled runtime loop liveness with fresh probes and on systemd activation
  timeout before the manager receives READY=1. Hard bounds on post-commit
  publication, including a GIL-held hang outside those supervisor guarantees,
  are out of scope.

## Retry and PR 4 failure modes

SIGALRM yields wrapper exit 142 under launchd (`SuccessfulExit=false` retries).
systemd (`Restart=always`) and s6 retry signal deaths. All three retry exit 75
and retain fatal-config policy. The successor takes the existing lock with a
fresh budget. Standalone recovers on fresh `ensure` after rechecking service
ownership and reservations. Client wait timeouts confer no stop authority.

| PR 4 class | Failure and closure |
| --- | --- |
| Readiness race | fa96f660287 C2 and 1ae716df8d6 §1: the owner can become ready after identify. The loop commits before advertising or accepting work, with default signal death before the swap and handler exit 75 on pre-READY dispatch. Early identify stays available. A legacy owner already wedged needs an operator upgrade/restart. |
| Double stop | fa96f660287 C3 and 1ae716df8d6 §2: competing clients or a stale A observation could stop successor B. Startup expiry only ever kills its own process. There is one Python expiry claim, and the still-armed kernel timer backs that claim. Verified upgrade retains the exact-owner guard. |
| Crash with no retry | be5c254dfa9 #1–2 and 9fe5cf505f9 #1: a durable stop claim could outlive its stopper, and progress could keep an owner protected indefinitely. An armed owner self-expires without a durable claim. A supervisor observes death even if diagnostics stall. Standalone recovers on fresh demand. |
| Wall clock | fa96f660287 C4: wall-clock jumps could extend or shorten a client's inferred deadline. The owner's awake clock measures the budget. A PID/start fingerprint is solely identity. Suspend consumes none of the budget. |

## Out of scope, follow-up issue

Detached reaper and unattended standalone retry, launcher PID-contract changes,
and PR 4 receipt indexing, mirror rewrites, pruning, retention and import
transactions belong in a follow-up issue. Ticket replay remains an existing
regression contract on both transports: one redial for definitive pre-mint
stale-instance refusal, zero replay on ambiguous submission.

## Test plan

1. **Unit and subprocess contracts.** Force both watchdogs' claims before and
   after READY, including deadline equality. Check one winner, no publication,
   mint or work after expiry, and no stale startup fatal action after READY.
   Hold the lock and test pending and injected pre-READY SIGALRM (75), plus
   post-READY delivery (survives). With soft watchdogs disabled, hold the GIL
   via `ctypes.PyDLL` into libc sleep and observe kernel signal death. Block
   diagnostics after a Python EXPIRED claim and verify the timer still kills.
   Exercise mask, disposition and timer ownership, delayed config, shorter and
   longer overrides, elapsed/invalid values and the one re-arm despite progress.
   Check fork clears timer/state, exec preserves the timer and resets caught
   handlers, and gateway re-exec re-arms the original deadline's remainder.
2. **Existing entry paths.** Use `scripts/run_tests.sh` for focused startup,
   liveness, systemd, admission, guarded restart and ticket contracts. Verify
   notify/simple units, finite target-profile durations and no progress
   extensions. Test false then true notification, and persistent false → 75
   without admission or watchdog feeds. Check retry classification for signal,
   exit 75 and fatal configuration. Exercise legacy script and direct module
   entry with delayed imports and an elapsed override. In an isolated Linux s6
   fixture, run both heartbeat paths past the old deadline while s6 replaces an
   expired owner and the successor becomes ready. Verify suspend via awake
   elapsed time on target hosts, clock changes in an isolated VM, and interrupted store recovery.
3. **Isolated m5 acceptance after implementation.** Use a private short root
   under this worktree's `.th1-2663-scratch/` with separate HOME, HERMES_HOME,
   HERMES_RUNTIME_DIR and XDG dirs. Use the worktree entry point, a clean env,
   no live credentials or supervisor markers, a short hard budget, and a
   test-only latch in the startup path before READY. Give each run its own
   socket paths, check macOS length limits, and use only fixture PIDs and labels
   for cleanup. Never contact the live gateway or Desktop.
   - **(a) Supervised fixture.** Write a disposable launchd plist and logs inside
     the scratch home, with a unique test label and `SuccessfulExit=false`.
     Bootstrap only that fixture in the test user domain. Hold the first start,
     record SIGALRM and wrapper exit 142, let the supervisor spawn a different
     PID/fingerprint, then observe ready identify and successful admission.
     Boot out only the fixture label and confirm cleanup.
   - **(b) Standalone.** Launch through `hermes gateway ensure`, hold the first
     boot, observe signal death and absence of a planned-stop marker. Issue a
     fresh ensure, observe a new PID/fingerprint and readiness, and check
     concurrent ensures converge on the same live owner.
   - **(c) Release before expiry.** Release the latch before the deadline, observe
     READY and successful admission, then prove the same PID/fingerprint still
     serves after the old ceiling. Capture fixture argv, arm/re-arm/READY times,
     supervisor exit status and identify evidence for all three cases.

## Residual risks and design evidence

Slow healthy startup can hit the ceiling. Measure first-index builds and other
representative workloads to size it. Persistent failures can exhaust restart
budgets. Pre-arm hangs, uninterruptible kernel waits and supervisor outages
remain outside the guarantee. The swap-to-READY section has the
CPython dispatch and GIL limits described above. A dependency that replaces or
masks SIGALRM can defeat the hard gate before any Python integrity check runs.
A stale systemd unit or a drop-in can preempt an otherwise in-budget boot.

On `teo-mbp-m5` (Darwin arm64, Python 3.11.15), a disposable
`./venv/bin/python -B -I -S -` probe held the lock across delivery. A real alarm
made pending before the swap and unblocked before READY exited 75. Injected
delivery after swap and disarm returned 75 before READY and survived (0) after
READY. The XNU late callout itself and product paths remain untested.

Rev2 review model `gpt-6.2-sol`, thread `01a23c0e-676e-7122-a60c-b8dbb4e2f023`.

```dispatch-outcome
{"accomplished":"partial","evidence":{"artifacts":["handoffs/DESIGN-TH1-2663.md","handoffs/STATUS.md"],"commands":["./venv/bin/python -B -I -S - (pending=75, between=75, after=0)","rg -n -- --gateway","rg -n 'start_gateway\\(|asyncio.run\\(' gateway hermes_cli cli.py","git diff --check"]},"blocker_category":"none","remaining_work":["Review revision 3","Implement and run focused and isolated supervisor and m5 acceptance tests"]}
```
