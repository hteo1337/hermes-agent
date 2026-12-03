# TH1-2663 · Bound gateway startup with an owner-side kernel timer

Revision 4 · Security lane · `dispatch/TH1-2663` · base `5a21c09f8d3` · rev3 `a50c49a2fb3`

## Decision

Enforce one awake deadline per boot with POSIX `signal.setitimer(ITIMER_REAL, remaining)`,
SIGALRM unblocked and at SIG_DFL.
Its default action kills even under a GIL-held hang. Fleet delivery stays checkout plus restart, with no
native extension. Scope the gate to macOS and Linux (including WSL and s6). Keep Windows watchdog
behavior. Linux CLOCK_MONOTONIC and XNU microuptime/non-continuous callouts exclude suspend and ignore
settimeofday. Use `time.monotonic()` for the awake deadline.

Sample awake time at entry. Once classified as an owner, protect the minimal
config read with the remainder of the 1,200-second fallback. Before heavy
imports or conflict checks, read and validate the owning profile's
`gateway.startup_hard_timeout_seconds` and arm directly for its remaining
budget from entry. The fallback governs only between process entry and that
read or when the minimal read fails (an absent key uses the 1,200-second
default). If the selected deadline has elapsed, exit 75 immediately. Accept
positive, finite, timer-representable numbers, excluding booleans. Invalid
values use the fatal-config path. Round positive sub-resolution intervals up
to one tick. Keep the provisional timer live until replacement. Full config
load, progress leases, reloads and client retries never renew it.

The read-only bootstrap loader imports only stdlib plus PyYAML (an existing dependency; `import yaml` measured ~19 ms on m5), selecting the same profile, explicit file and
managed overlay precedence as the full loader. Share path resolution, scalar validation and effective
value rules. Parse with `yaml.safe_load`, the same parser as the full loader, so YAML semantics match by construction
(lead decision: no repository-owned YAML parser). A partial text scan cannot silently
treat an unresolved override as absent. Distinguish read/parse failure from a successfully read invalid
value, preserve existing fatal-config handling on the full path, and keep the early result fixed for this
boot. Verify parity against the full loader for explicit files, sticky and selected profiles, managed
overrides, environment expansion, valid YAML forms and invalid scalar types.

Python watchdogs retain progress diagnostics. Owner self-exit covers unattended expiry even without a
supervisor or a working Python thread. Preserve TH1-2662's exact expected-owner guard for verified
upgrades. Startup recovery uses existing ownership arbitration without a client stop or durable stop
claim.

## State machine

| Transition | Action |
| --- | --- |
| New → STARTING | On the main thread assert SIG_DFL, an unblocked SIGALRM and an unused timer slot before arming. Check the inherited mask without changing it. Fail explicitly if the invariants fail. Use the entry time and arm before spawning threads, with the selected budget in force as soon as the minimal read completes. Deduplicate entry hooks for the same boot. |
| STARTING → EXPIRED, Python | Under one process-local lock, claim EXPIRED once. Release the lock, then exit 75, with any existing bounded diagnostics or exit escort behind that claim. Leave the kernel timer armed through diagnostics and exit. Other contenders finding EXPIRED cannot publish readiness or initiate another exit path. |
| STARTING or EXPIRED → process death, kernel | ITIMER_REAL posts SIGALRM. If the default action wins, the owner dies by signal. There is no Python state transition or cleanup prerequisite. |
| STARTING → READY | After runner startup, API bind and preload, eligible secondary start or parking, and cron and housekeeping setup, require a live API task, a running runner and no drain. Perform the ordered commit below. |
| STARTING → ordinary failure or stop | Use the existing exit verdict, with the hard timer still active until process exit. During startup teardown keep admissions closed. |
| READY → ordinary lifecycle | Startup enforcement is retired. New post-ready loop probes, service watchdog, drain, manual stop and verified upgrades follow their existing contracts. |

The main thread runs the asyncio loop via `asyncio.run` at
`gateway/run.py:5069` and `hermes_cli/gateway.py:4529`. On that thread, with the
same lock used by both Python watchdogs, commit READY in this exact order.
In notify mode, first check eligibility and send READY=1 while STARTING with
the owner timer armed, outside the lock. Recheck state and deadline inside
the lock after sending. Expiry can win on either side of the send.

1. Check STARTING and compare `time.monotonic()` with the awake deadline computed from the original arm-time
   sample. At or after the deadline, claim EXPIRED and exit 75 without committing. If a Python watchdog already
   owns EXPIRED, leave admissions closed and allow that exit or the kernel deadline to finish.
2. Install `signal.signal(SIGALRM, _deadline_handler)`. The handler reads state without the lock (the main thread
   may already hold it), returns for READY, and otherwise calls `os._exit(75)`.
3. Cancel with `signal.setitimer(ITIMER_REAL, 0)`.
4. Store READY.
5. Release the lock. On the owner loop with no intervening await, publish the local descriptor and open
   admission. Start systemd watchdog feeding after the successful notification and local commit. Early identify
   reports starting until descriptor publication. Diagnostics and hosted-service startup follow the commit.

The swap through the READY store consists solely of the two signal operations and the state store.
Prepare arguments and use a plain state slot. There are no callbacks other than signal delivery, lock
acquisitions, I/O, logging or awaits. The calls update kernel signal/timer state without waiting for a
worker or peer. A GIL-held stall inside these few bytecodes is still unbounded by this design. Before the
swap the default action can kill without Python. A SIGALRM handled after the swap and before READY exits
75, including one pending at the swap or posted by XNU after cancellation. That covers the stale deadline
sample when the expiry signal is handled in the window. A signal first dispatched by Python after READY
returns, even if it was posted before READY. CPython dispatch can lag kernel posting, and a disarm before
posting can cancel the alarm. This is a deadline check plus signal arbitration, with a narrow handoff
window. Keep the caught disposition for the life of the image so tool execs get SIG_DFL. A waiting
startup watchdog rechecks state under the lock and drops a stale expiry after READY.

Reserve SIGALRM and ITIMER_REAL. The other Hermes SIGALRM use is the separate
`hermes_cli/cli_single_query.py` command. Check disposition and timer at READY
and periodically from existing Python watchdogs while STARTING, including after
loop bind when enabled. On change, claim EXPIRED before bounded critical logging
and exit 75. Integrity checks are best effort and `getsignal` can miss native
changes. Audit dependencies and test boot libraries for signal ownership.

Fork clears the timer but inherits mask and disposition. Discard inherited gate state in the child
without using its parent's lock or expiry authority. Exec preserves the timer and resets caught handlers.
A supported pre-ready gateway re-exec explicitly establishes SIG_DFL and an unblocked mask and re-arms
the original deadline's remainder before config or threads. A new boot after READY gets a fresh budget.
Audit ordinary child exec for default SIGALRM and no timer.

## Files and functions

- Add a small stdlib-only hard-gate module beside `hermes_startup_watchdog.py`. Arming and hard-config errors
  propagate outside existing soft-watchdog suppression. The hard gate remains active with soft-watchdog opt-out.
  Use a shared validator for the owning profile and explicit config files. Add the key to
  `hermes_cli/config_defaults.py` and the gateway config reference. Log provisional arm, configured arm and READY
  outside the handoff with PID and budget or elapsed time. The supervisor records signal death when app logging
  cannot run.
- In `StartupWatchdogHandle._fire` and its exit escort, and in
  `gateway/run_startup_liveness.py::start_loop_liveness_guards` and
  `gateway/shutdown_watchdog.py::start_loop_liveness_watchdog`, claim startup expiry before dumps, ledger updates
  or exit escort creation. Keep startup and runtime probe epochs distinct. Drop pre-ready strikes at READY and
  require fresh post-ready misses before a runtime liveness exit.
- Commit in `gateway/run_bootstrap.py::_start_gateway_runtime` at
  `gateway/run_runtime.py::publish_gateway_runtime_ready`. Audit `gateway/control_socket.py::_session_ticket`, the
  session API and inbound admission. Preserve early identify during store opens. Fence ticket minting and session
  work until publication.
- Preserve starting-owner protection on observation and replacement recheck, including legacy identify, in
  `hermes_cli/gateway_runtime.py::ensure_gateway_runtime` and
  `hermes_cli/gateway_runtime_replace.py::replace_incompatible_owner`. Preserve reservations, instance locking and
  PID/start fingerprints in `gateway/status.py`. Exercise two Desktop-equivalent callers and a CLI caller through
  isolated client code.

### Entry coverage

| Path into the gateway loop | Hard-arm site and config |
| --- | --- |
| `hermes gateway run` / `python -m hermes_cli.main … gateway run` → `_cmd_run` → `run_gateway` → `asyncio.run` (`hermes_cli/gateway.py:4529`) | Early `hermes_cli/main.py:63` argv hook classifies s6 first, then reads the effective hard config and arms confirmed owners before the soft watchdog and heavy imports. Idempotent backstop at the start of `run_gateway` precedes conflict checks. `_apply_startup_watchdog_config` remains soft-only. |
| Generated launchd and systemd services, the s6 supervised child, and detached launchers including Desktop/CLI `gateway ensure` and guarded restart successors | They launch `gateway run`, covered by the same hook and backstop. The s6 child has its own gate. The static s6 heartbeat does not run the loop. Windows keeps existing behavior. |
| `gateway start` with no installed manager, foreground branch of `_cmd_start` | `run_gateway` backstop. Managed or detached branches go through the service or child above. Web `ops.start_gateway` spawns the CLI `gateway start`, and the web restart route dispatches lifecycle commands. Neither web process becomes an owner. |
| `python -m gateway.run` / direct `gateway.run.main` → `asyncio.run` (`gateway/run.py:5069`) | Script/module `__main__` guard near the top after bootstrap, before the heavy imports, plus idempotent backstop at the start of `main`. Resolve profile or explicit `--config` in the minimal read before heavy imports. Library imports leave the gate alone. |
| Legacy `python cli.py --gateway` / `cli.main(gateway=True)` → `_run_legacy_gateway` → `asyncio.run` (`cli.py:1619`) | Arm in the legacy entry before importing `gateway.run` and before the soft watchdog. Use an early script-only check before heavy CLI imports for the advertised invocation, and read the shared profile override before arming. Retain the command because `cli_info_lines.py` advertises it and `gateway/run.py` documents it. Desktop's `update --gateway` flag is for update IPC. |
| `gateway.run.start_gateway` → `gateway.run_bootstrap.start_gateway` | These are coroutine lifecycle functions, covered by their process callers above. Embedded/test callers explicitly opt in at their own process entry. The remaining `asyncio.run` matches drive other coroutines, including gateway chat/connection clients. |

### s6 redirect and notify-mode publication

- Classify s6 redirect eligibility before arming via the shared s6 PID 1 predicate, parsed `--no-supervise`,
  `HERMES_GATEWAY_NO_SUPERVISE` and `HERMES_S6_SUPERVISED_CHILD`. Share the decision with
  `_maybe_redirect_run_to_s6_supervision`. Defer arming if classification needs late information, and arm at
  foreground entry only if it becomes an owner. The CMD process carries no owner timer during dispatch or either
  heartbeat. Keep the soft watchdog disarmed before entering the heartbeat.
- Split readiness notification from `SystemdWatchdog.start()`. Detect notify mode from the systemd socket and
  require success regardless of runtime watchdog availability. Use at most three immediate attempts through the
  nonblocking send in `gateway/systemd_notify.py`, then claim expiry and exit 75 on persistent failure. Keep the
  kernel alarm armed throughout. If expiry wins after a successful send, the owner exits and `Restart=always`
  retries even if systemd already marked it active. Local admission and watchdog feeding still wait for the local
  commit.
- Generate finite `TimeoutStartSec=ceil(max(1200, configured_ceiling) + 60)s` for notify units in both scopes
  (Linux/WSL), with the fallback included and representability checked. Remove boot-time `EXTEND_TIMEOUT_USEC`
  renewal. Preserve simple-unit, runtime watchdog, stop deadline and fatal-config policies. Deploy by regenerating
  the installed unit and running `systemctl --user daemon-reload` or `systemctl daemon-reload` in its scope before
  restart. Verify effective `TimeoutStartUSec` via `systemctl --user show -p TimeoutStartUSec <unit>` and the
  system-scope equivalent, including drop-ins, and confirm activation. This rollout check provides defense in
  depth. The owner bounds notification independently.
- In `hermes_cli/stderr_timestamp.py::main`, pump both streams on daemon threads. Keep signal forwarders installed
  through the main thread's `proc.wait()`. Drain both pumps against one bounded monotonic deadline using
  `_STDOUT_DRAIN_TIMEOUT_S` and return the mapped owner status. Let the pumps own their pipes so synchronous close
  cannot block on an inherited writer. This also covers ordinary owner crashes.

Assumption — bootstrap reader uses `yaml.safe_load` (lead decision), retain three immediate notify attempts and 60 seconds of
unit margin, and pin the m5 standalone fixture to the plain-child fallback.

## Retry and PR 4 failure modes

SIGALRM yields wrapper exit 142 under launchd (`SuccessfulExit=false` retries). systemd
(`Restart=always`) and s6 retry signal deaths. All three retry exit 75 and retain fatal-config policy.
The successor takes the existing lock with a fresh budget. Standalone recovers on fresh `ensure` after
rechecking service ownership and reservations. Client wait timeouts confer no stop authority.

| PR 4 class | Failure and closure |
| --- | --- |
| Readiness race | fa96f660287 C2 and 1ae716df8d6 §1: the owner can become ready after identify. The loop commits before advertising or accepting work, with default signal death before the swap and handler exit 75 on pre-READY dispatch. A queued signal dispatched after READY yields. Early identify stays available. A legacy owner already wedged needs an operator upgrade/restart. |
| Double stop | fa96f660287 C3 and 1ae716df8d6 §2: competing clients or a stale A observation could stop successor B. Startup expiry only ever kills its own process. There is one Python expiry claim, and the still-armed kernel timer backs that claim. Verified upgrade retains the exact-owner guard. |
| Crash with no retry | be5c254dfa9 #1–2 and 9fe5cf505f9 #1: a durable stop claim could outlive its stopper, and progress could keep an owner protected indefinitely. An armed owner self-expires without a durable claim. A supervisor observes death even if diagnostics stall. The launchd wrapper returns even if a descendant holds stderr. Failed notify stays under the owner timer, and expiry after successful notify still restarts. Standalone recovers on fresh demand. s6 dispatch and heartbeat stay alive independently of owner expiry. |
| Wall clock | fa96f660287 C4: wall-clock jumps could extend or shorten a client's inferred deadline. The owner's awake clock measures the budget. A PID/start fingerprint is solely identity. Suspend consumes none of the budget. |

## Out of scope, follow-up issue

Detached reaper and unattended standalone retry, launcher PID-contract changes, and PR 4 receipt
indexing, mirror rewrites, pruning, retention and import transactions belong in a follow-up issue. Ticket
replay remains an existing regression contract on both transports: one redial for definitive pre-mint
stale-instance refusal, zero replay on ambiguous submission.

## Test plan

1. **Unit and subprocess contracts.** Force both watchdogs' claims before and after READY, including deadline
   equality. Check one winner, no publication, mint or work after expiry, and no stale startup fatal action after
   READY. Hold the lock and test pending and injected pre-READY dispatch (75), plus a signal posted before READY
   and first dispatched after it (survives). With soft watchdogs disabled, hold the GIL via `ctypes.PyDLL` into
   libc sleep and observe kernel signal death. Block diagnostics after a Python EXPIRED claim and verify the timer
   still kills. Exercise mask, disposition and timer ownership, delayed config, shorter and longer overrides,
   invalid values and no renewal despite progress. Stall permanently before the old override site with a 5 s
   override and require death at about 5 s. Exhaust the override before full load and require immediate expiry,
   including when its remainder is already zero at arm. Check fork clears timer/state, exec preserves the timer
   and resets caught handlers, and gateway re-exec re-arms the original deadline's remainder.
2. **Existing entry paths.** Use `scripts/run_tests.sh` for focused startup, liveness, systemd, admission, guarded
   restart and ticket contracts. Verify notify/simple units, finite target-profile durations and no progress
   extensions. Test false then true notification, and persistent false → 75 without admission or watchdog feeds.
   Stall notification and expire after a successful notify but before local commit. Check retry for signal, exit
   75 and fatal configuration. Exercise `python cli.py --gateway` and direct module entry with delayed imports and
   an elapsed override. In isolated s6, hold dispatch beyond the former CMD alarm deadline and verify the CMD
   remains alive. Expire the owner during dispatch and just after successful dispatch in separate runs. Both CMD
   heartbeats (exec and exec-failure fallback) survive past the old deadline while s6 replaces the owner and
   the successor becomes ready. Verify awake time across suspend and isolated wall-clock changes, and verify
   interrupted store recovery.
3. **Isolated m5 acceptance after implementation.** Use a private short root under this worktree's
   `.th1-2663-scratch/` with separate HOME, HERMES_HOME, HERMES_RUNTIME_DIR and XDG dirs. Use the worktree entry
   point, a clean env, no live credentials or supervisor markers, a short hard budget, and a test-only latch in
   the startup path before READY. Give each run its own socket paths, check macOS length limits, and use only
   fixture PIDs and labels for cleanup. Never contact the live gateway or Desktop.
   - **(a) Supervised fixture.** Write a disposable launchd plist and logs inside the scratch home, with a unique
     test label and `SuccessfulExit=false`. Bootstrap only that fixture in the test user domain. Hold the first
     start, record SIGALRM and wrapper exit 142, let the supervisor spawn a different PID/fingerprint, then
     observe ready identify and successful admission. Use a unique prefix and a fixture descendant retaining
     stderr across owner death. Verify bounded wrapper exit and launchd successor for SIGALRM and an ordinary
     crash. Clean up only fixture labels and PIDs.
   - **(b) Standalone.** Pin the fixture's one-off launchd launcher to return unavailable, exercise the real
     `Popen` fallback through `hermes gateway ensure`, and record that backend. Hold the first boot, observe
     signal death and absence of a planned-stop marker. Issue a fresh ensure, observe a new PID/fingerprint and
     readiness, and check concurrent ensures converge on the same live owner.
   - **(c) Release before expiry.** Release the latch before the deadline, observe READY and successful admission,
     then prove the same PID/fingerprint still serves after the old ceiling. Capture fixture argv,
     arm/re-arm/READY times, supervisor exit status and identify evidence for all three cases.

## Residual risks and design evidence

Slow healthy startup can hit the ceiling. Measure first-index builds and other representative workloads
to size it. Persistent failures can exhaust restart budgets. Pre-arm hangs, uninterruptible kernel waits
and supervisor outages remain outside the guarantee. The swap-to-READY section has the CPython dispatch
and GIL limits described above. A dependency that replaces or masks SIGALRM can defeat the hard gate
before any Python integrity check runs. A stale systemd unit or a drop-in can preempt an otherwise
in-budget boot. After local commit, publication liveness relies on fresh runtime probes where enabled. A
GIL-held post-commit hang remains outside the startup guarantee.

On `teo-mbp-m5` (Darwin arm64, Python 3.11.15), a disposable
`./venv/bin/python -B -I -S -` probe held the lock across delivery. A real alarm
made pending before the swap and unblocked before READY exited 75. Injected
delivery after swap and disarm returned 75 before READY and survived (0) after
READY. The XNU late callout itself and product paths remain untested.

Rev2 review · `gpt-6.2-sol` · `01a23c0e-676e-7122-a60c-b8dbb4e2f023`. Rev3 review · `gpt-6.2-sol` ·
`01a23c14-bdaf-72d3-a212-666a48fc60e6`.

Model · `gpt-6.2-sol`

```dispatch-outcome
{"accomplished":"partial","evidence":{"artifacts":["handoffs/DESIGN-TH1-2663.md","handoffs/STATUS.md"],"commands":["git log -1 --oneline","source inspection of gateway entry, s6 dispatch, config, wrapper and ensure backend","git diff --check","wc -l handoffs/DESIGN-TH1-2663.md handoffs/STATUS.md"]},"blocker_category":"none","remaining_work":["Review revision 4","Implement and run focused and isolated supervisor and m5 acceptance tests"]}
```
