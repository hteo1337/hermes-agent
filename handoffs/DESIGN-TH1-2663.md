# TH1-2663 · Bound gateway startup with an owner-side kernel timer

Revision 2 · Security lane · `dispatch/TH1-2663` at `5a21c09f8d3`

## Decision

Use the POSIX one-shot `signal.setitimer(ITIMER_REAL, ceiling)` with SIGALRM at
SIG_DFL and unblocked. The kernel's default action terminates the gateway even
when Python cannot acquire the GIL. Fleet delivery remains checkout plus restart,
with no native extension or build step. Scope the timer to macOS and Linux
(including WSL and s6); keep existing watchdog behavior on Windows.

Linux uses CLOCK_MONOTONIC for this timer. XNU uses microuptime and a
non-continuous callout. Both exclude suspend and ignore settimeofday. Use
`time.monotonic()` for the awake deadline comparison on these platforms. Sleep
pauses the budget and progress leases cannot move it.

The fallback is 1,200 awake seconds, armed at the earliest gateway-run entry
before config, heavy imports where the entry permits, and owner discovery. Read
`gateway.startup_hard_timeout_seconds` once for the owning profile. Accept a
finite positive numeric duration representable by the platform timer, reject
booleans and invalid or unrepresentable values via the fatal-config path.
Re-arm for configured duration minus elapsed time from the original arm-time
sample. A remaining duration at or below zero expires immediately with 75.
Keep the fallback active during config resolution and up to its replacement.
If the fallback has already expired, treat it as expiry even when the new value
would extend it. Round a positive sub-resolution duration up to a nonzero timer
tick. Later reloads, progress and retries by clients never renew this boot.

Python watchdogs still provide progress-sensitive diagnostics. A Python-only
deadline cannot cover a GIL-held hang. A supervisor-only timeout misses standalone
and does not provide a common readiness contract across managers. A client-side
guarded replacement still races the identified owner's transition to READY.
Keep TH1-2662's exact expected-owner guard for verified upgrades. Startup recovery
uses self-exit and existing ownership arbitration, without a client stop or a
durable stop claim.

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
2. Install `signal.signal(SIGALRM, _noop)`.
3. Cancel with `signal.setitimer(ITIMER_REAL, 0)`.
4. Set state READY.
5. Publish readiness and admit work. Update the descriptor on the owner loop
   without an intervening await, then send systemd READY and start its watchdog.
   Keep external publication and diagnostics outside the lock. Early identify
   continues to report starting, and externally visible admission opens only
   after the descriptor publication.

XNU can post SIGALRM after cancellation returns. If the kernel acted under
SIG_DFL before step 2, the process is dead. After the handler swap, a pending or
late signal is harmless. Leave the handler installed for the life of the image.
A caught disposition resets to SIG_DFL across execve. SIG_IGN would survive exec
and silently change the behavior of tool subprocesses. Keep the lock section
free of I/O, callbacks or awaits. A watchdog waiting on the lock after a
successful commit must abandon any pre-ready expiry.

Reserve SIGALRM and ITIMER_REAL for the gateway. The source scan found the
other Hermes SIGALRM use in `hermes_cli/cli_single_query.py`, a separate command.
Check the disposition and timer periodically from the existing Python watchdog
while STARTING, including after its normal loop-bind handoff where enabled.
A detected change claims EXPIRED before diagnostics, logs a critical error via
the bounded diagnostic path and exits 75. Also check at the READY boundary.
A periodic check is best effort, especially if Python is wedged or disabled.
Python's `getsignal` can miss a disposition changed directly by native code.
Reserve the signal in dependency review and test that boot libraries leave it
alone. A fork child inherits the disposition and mask but no interval timer.
It must discard inherited gate state and never use the parent's lock or expiry
authority. Exec preserves an active interval timer and resets caught handlers.
A supported gateway re-exec must explicitly establish SIG_DFL and an unblocked
mask and replace any inherited timer before config or threads. A same-boot
pre-ready exec carries the original awake deadline and re-arms only its remaining
time. A new boot after READY starts a fresh budget. Audit ordinary child exec
paths for default SIGALRM and no inherited timer.

## Files and functions

- `hermes_startup_watchdog.py` and a small stdlib-only sibling for hard-gate
  ownership. Place fallback arming at the early `hermes_cli/main.py`
  `_argv_is_gateway_run` hook ahead of the optional soft watchdog and its
  exception suppression. Cover `hermes_cli/gateway.py::run_gateway` and
  `gateway/run.py::main` before their config and ownership checks. Keep
  `gateway/run.py::start_gateway` delegating lifecycle; embedded or test runners
  must explicitly opt into process-wide ownership via their process entry.
- `hermes_cli/gateway.py::_apply_startup_watchdog_config` and the direct
  `gateway.run` entry apply the hard value with one shared validator, including
  explicit config-file launches. Add the key to `hermes_cli/config_defaults.py`
  and gateway config reference with awake-time, override and sizing semantics.
  Soft-watchdog opt-out does not disable the hard timer. Log arm, re-arm and
  READY outside the critical path, with PID and budget or elapsed time. The
  supervisor records the signal when kernel expiry prevents application logging.
- `hermes_startup_watchdog.py::StartupWatchdogHandle._fire` and its exit escort,
  plus `gateway/run_startup_liveness.py::start_loop_liveness_guards` and
  `gateway/shutdown_watchdog.py::start_loop_liveness_watchdog`'s fatal branch.
  Claim pre-ready expiry before dumps, ledger updates or exit escort creation.
  Keep startup and runtime probe epochs distinct. Drop pre-ready strikes at
  READY and require fresh post-ready misses before a runtime liveness exit.
- `gateway/run_bootstrap.py::_start_gateway_runtime` and
  `gateway/run_runtime.py::publish_gateway_runtime_ready` commit at the existing
  publication boundary. Audit `gateway/control_socket.py::_session_ticket`, the
  session API and inbound admission for early work. Preserve early identify
  during store opens and keep ticket minting and session work behind READY.
- `hermes_cli/gateway_runtime.py::ensure_gateway_runtime` and
  `hermes_cli/gateway_runtime_replace.py::replace_incompatible_owner` preserve
  starting-owner protection on both observation and replacement recheck,
  including legacy identify. Preserve profile reservations, instance locking,
  and PID/start fingerprint checks in `gateway/status.py`. Exercise two
  Desktop-equivalent callers and a CLI caller through isolated client code.
- `hermes_cli/gateway.py::generate_systemd_unit` currently emits `Type=notify`
  with `NotifyAccess=main` and `WatchdogSec` when watchdog is enabled, and
  inherits the manager's startup timeout. Emit `TimeoutStartSec=infinity` for
  notify mode on supported Linux/WSL. An arbitrary finite config override could
  exceed a static supervisor timeout. Preserve the existing READY notification,
  runtime watchdog, stop deadline, and restart/fatal-config policies. Verify the
  effective unit after rollout, including drop-ins.
  [systemd.service](https://www.freedesktop.org/software/systemd/man/255/systemd.service.html)

## Retry and PR 4 failure modes

launchd's wrapper reports signal death as 128 + signal, so SIGALRM yields 142
and `SuccessfulExit=false` restarts. systemd records SIGALRM and restarts under
`Restart=always`. The s6 finish policy restarts signal deaths, preserving its
fatal-config disposition. Python expiry 75 also retries on these supervisors.
The successor acquires ownership through the existing lock and starts its own
budget. For standalone, the next `ensure` observes the dead owner, rechecks
service ownership and reservations, and starts a fresh process. Client wait
timeouts confer no stop authority.

| PR 4 class | Failure and closure |
| --- | --- |
| Readiness race | fa96f660287 C2 and 1ae716df8d6 §1: the owner can become ready after identify. The loop commits before advertising or accepting work, with the kernel disposition swap arbitrating signal death. Early identify stays available. A legacy owner already wedged needs an operator upgrade/restart. |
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

1. **Unit and subprocess contracts.** Use barriers to force READY before either
   Python watchdog's claim and expiry before READY, including equality at the
   deadline. Assert one winner, no ready publication, mint or work after expiry,
   and no stale startup fatal action after READY. In disposable children check
   a pending SIGALRM across the handler swap and one delivered after
   cancellation. Use a test-only GIL-holding call such as `ctypes.PyDLL` into
   libc sleep, with Python watchdogs disabled, and observe signal death
   externally. Block Python expiry after EXPIRED is claimed and prove the
   unchanged hard timer still kills it. Exercise mask, disposition and timer
   ownership checks. Delay config, test shorter and longer valid overrides,
   an elapsed override and invalid values, and assert one re-arm against the
   original deadline despite repeated progress. Verify fork clears timers and
   resets logical ownership, exec preserves a live timer and resets a caught
   handler, and gateway re-exec explicitly re-arms the correct remaining budget.
2. **Existing entry paths.** Use `scripts/run_tests.sh` for focused startup,
   liveness, systemd unit, readiness/admission, guarded restart and ticket
   contracts. Check generated notify and simple units and retry classification
   for signal death versus exit 75 and fatal configuration. Verify suspend on
   the target hosts with elapsed awake time and check clock adjustment only in
   an isolated VM. Verify an interrupted store transaction can recover.
3. **Isolated m5 acceptance after implementation.** Use a private short root
   under this worktree's `.th1-2663-scratch/` with separate HOME, HERMES_HOME,
   HERMES_RUNTIME_DIR and XDG dirs. Use the worktree entry point, a clean env,
   no live credentials or supervisor markers, a short hard budget, and a
   test-only latch in the startup path before READY. Give each run its own
   socket paths, check macOS length limits, and use only fixture PIDs and labels
   for cleanup. Never contact the live gateway or Desktop.
   - **Supervised fixture.** Write a disposable launchd plist and logs inside
     the scratch home, with a unique test label and `SuccessfulExit=false`.
     Bootstrap only that fixture in the test user domain. Hold the first start,
     record SIGALRM and wrapper exit 142, let the supervisor spawn a different
     PID/fingerprint, then observe ready identify and successful admission.
     Boot out only the fixture label and confirm cleanup.
   - **Standalone.** Launch through `hermes gateway ensure`, hold the first
     boot, observe signal death and absence of a planned-stop marker. Issue a
     fresh ensure, observe a new PID/fingerprint and readiness, and check
     concurrent ensures converge on the same live owner.
   - **Release before expiry.** Release the latch before the deadline, observe
     READY and successful admission, then prove the same PID/fingerprint still
     serves after the old ceiling. Capture fixture argv, arm/re-arm/READY times,
     supervisor exit status and identify evidence for all three cases.

## Residual risks and design evidence

A finite ceiling can abort slow healthy startup, including first-index builds.
Measure representative workloads and document how to size the override.
Persistent failures can consume the supervisor's restart budget indefinitely.
Pre-arm loader or interpreter hangs, uninterruptible kernel waits and supervisor
outage remain outside the guarantee. The READY critical section cannot tolerate
blocking between the handler swap and commit, since the timer is already
nonfatal at that point. A dependency that replaces or masks SIGALRM can defeat
the hard gate before any Python integrity check runs. An operator systemd
drop-in can restore an earlier start timeout.

On `teo-mbp-m5` (Darwin arm64, Python 3.11.15), a `./venv/bin/python -B`
probe spawned two disposable children. One held a timer-generated SIGALRM
pending, installed the handler, cancelled the timer and unblocked it. The other
sent itself SIGALRM after the handler swap and cancellation to model late delivery.
Each handler ran once and each child exited 0. This verifies handler delivery
and survival. The probe did not reproduce the XNU callout race or run the
gateway, launchd fixture, Desktop or product tests.
