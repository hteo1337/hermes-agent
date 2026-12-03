# TH1-2663 · Bound gateway startup with an owner-side kernel timer

Revision 6 · Security lane · `dispatch/TH1-2663` · base `5a21c09f8d3` · rev4 `83d1282686a`
## Decision

Enforce one awake deadline per boot with POSIX `signal.setitimer(ITIMER_REAL, remaining)`,
SIGALRM unblocked and at SIG_DFL.
Its default action kills even under a GIL-held hang. Fleet delivery stays checkout plus restart, with no
native extension. Scope the gate to macOS and Linux (including WSL and s6). Keep Windows watchdog
behavior. Linux CLOCK_MONOTONIC and XNU microuptime/non-continuous callouts exclude suspend and ignore
settimeofday. Use `time.monotonic()` for the awake deadline.

Arm the 1,200-second fallback in the first launcher code after resolving its Python source path,
before importing `hermes_bootstrap`. The no-I/O argv classifier covers bare `gateway`, `gateway run`,
foreground `gateway restart` and `gateway restart --all`, the legacy `--gateway` invocation, and
`--run-module gateway.run`, `--run-module hermes_cli.main` and `--run-module cli` with their gateway
arguments. Generated inline, source-install and sealed launchers share the classifier. At bootstrap
re-exec pass the absolute monotonic deadline in the exec environment. The new image adopts the active
timer and consumes the marker. In-place exec preserves both the interval timer and the monotonic clock.

The provisional interval lasts through successful timer replacement. Sample the remaining time from
the original entry immediately before replacement, then exit 75 if the absolute deadline has passed.
A read/parse failure leaves the fallback in force through the fatal exit. An absent key defaults to
1,200 seconds. Round positive sub-resolution intervals up to one tick. Full config load, progress leases,
reloads and client retries never renew the budget. A process classified as a non-owner retires its timer
safely. Inline launchers mark classification even for custom payloads. Bootstrap consumes the marker
before child processes can inherit it and arms legacy inline CLI commands before launch preparation.
Systemd checks unit freshness on boot. Launchd restart and install refresh the plist. Both use
the read-only `resolve_startup_hard_timeout` function. Use the existing
profile resolver (explicit selection, launch home and sticky selection) and config backend. Explicit
`--config` replaces the selected profile's default config source where supported and retains that
profile's env scope. Use `hermes_yaml.safe_load` (ruamel, measured 28 ms import on m5) for YAML sources.
Resolve dotenv interpolation via the existing read-only bootstrap env logic before expanding YAML
values: inherit the launch env, apply profile `.env`, eligible `.op.env` and project fallback with
their existing override rules, then managed `.env`. Both reads use the same launch snapshot for this
key. Later external secret hydration and env mutation are excluded from this startup-only setting.
Expand user and managed YAML values against that snapshot and let the managed key win at the leaf.
Accept positive, finite, timer-representable numbers, excluding booleans. A whole env reference may
supply a numeric scalar, validated with the same parser and range checks. Invalid values use the
fatal-config path. Keep read/parse failure distinct from absence and invalid value. Both readers
reject duplicate keys, and the full path consumes the same startup resolution without rearming.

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
  Keep timeout resolution in the shared config path. Add the key to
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
| Bare `hermes gateway`, `hermes gateway run` and their `python -m hermes_cli.main` equivalents → `_cmd_run` → `run_gateway` → `asyncio.run` (`hermes_cli/gateway.py:4529`) | The generated launcher arms before bootstrap. The `hermes_cli/main.py` entry hook arms old persisted commands and applies the remaining budget before the soft watchdog and heavy imports. Idempotent backstop at the start of `run_gateway` precedes conflict checks. `_apply_startup_watchdog_config` remains soft-only. |
| Generated launchd and systemd services, the s6 supervised child, and detached launchers including Desktop/CLI `gateway ensure` and guarded restart successors | They launch `gateway run`, covered by the same hook and backstop. The s6 child has its own gate. The static s6 heartbeat does not run the loop. Windows keeps existing behavior. |
| Foreground `gateway restart` (`gateway_supervised_restart.py:148`) and foreground `restart --all` (`gateway.py:5350`) | The `run_gateway` backstop covers the replacement owner. Detached and managed replacements launch as above. |
| `gateway start` and web lifecycle requests | Managed start delegates to the service. No-backend start exits (`gateway.py:5220`). Web start spawns the CLI and web restart dispatches lifecycle commands. The web process has no owner role. |
| `python -m gateway.run` / direct `gateway.run.main` → `asyncio.run` (`gateway/run.py:5069`) | Script/module `__main__` guard before bootstrap, followed by configuration before the heavy imports, plus idempotent backstop at the start of `main`. Resolve profile or explicit `--config` in the minimal read before heavy imports. Library imports leave the gate alone. |
| Legacy `python cli.py --gateway` / `cli.main(gateway=True)` → `_run_legacy_gateway` → `asyncio.run` (`cli.py:1619`) | Arm in the legacy entry before importing `gateway.run` and before the soft watchdog. Use an early script-only check before heavy CLI imports for the advertised invocation, then apply the shared profile override under the provisional alarm. Retain the command because `cli_info_lines.py` advertises it and `gateway/run.py` documents it. Desktop's `update --gateway` flag is for update IPC. |
| `gateway.run.start_gateway` → `gateway.run_bootstrap.start_gateway` | These are coroutine lifecycle functions, covered by their process callers above. Embedded/test callers explicitly opt in at their own process entry. The remaining `asyncio.run` matches drive other coroutines, including gateway chat/connection clients. |
### Early dispatch, s6 redirect and notify-mode publication

- The CLI checks the one-shot spellings before arming. Fast version and PM, Termux TUI/chat/one-shot/version, fast serve and chat, NixOS container forwarding, and parsed version, one-shot, default chat and other non-owner commands retire any armed timer before handing over. Argparse help and errors exit, and interrupted-update recovery re-execs the original command with its existing deadline.
- Classify bare `gateway` and `gateway run` under the provisional alarm using the shared s6 PID 1 predicate,
  parsed `--no-supervise` and the selected profile's dotenv. Freeze the result for that resolved home.
  A home change invalidates that decision. An unpinned container CMD keeps the root slot when both homes opt into supervision. If they disagree, the sticky profile decides.
  A redirect retires the timer via SIG_IGN then disarm before dispatch and skips the soft watchdog.
  The CMD execs the heartbeat or runs it in process. Dispatch failures retain the service error path.
  The supervised child owns its own timers. A stall classifying the redirect is bounded by the
  fallback, with recovery from the container restart policy.
- Split readiness notification from `SystemdWatchdog.start()`. Detect notify mode from the systemd socket and
  require success regardless of runtime watchdog availability. Use at most three immediate attempts through the
  nonblocking send in `gateway/systemd_notify.py`, then claim expiry and exit 75 on persistent failure. Keep the
  kernel alarm armed throughout. If expiry wins after a successful send, the owner exits and `Restart=always`
  retries even if systemd already marked it active. Local admission and watchdog feeding still wait for the local
  commit.
- Generate finite `TimeoutStartSec=ceil(max(1200, configured_ceiling) + 60)s` for notify units in both scopes
  (Linux/WSL) and apply the same bound to simple units. The owner alarm is the primary bound and systemd's timeout
  is defence in depth. Regenerate, daemon-reload in the owning scope and restart. At WSL rollout, check effective
  `TimeoutStartUSec` in both scopes including drop-ins, and observe activation and retry.
- In `hermes_cli/stderr_timestamp.py::main`, pump both streams on daemon threads. Keep signal forwarders installed
  through the main thread's `proc.wait()`. Drain both pumps against one bounded monotonic deadline using
  `_STDOUT_DRAIN_TIMEOUT_S` and return the mapped owner status. Let the pumps own their pipes so synchronous close
  cannot block on an inherited writer. This also covers ordinary owner crashes.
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
   invalid values and no renewal despite progress. Stall inside the reader and require kernel death at an
   injected short fallback. Separately stall immediately after a successful read and budget application
   and require death at the configured ceiling measured from entry (use 5 s). Exhaust the configured budget
   during the read and require immediate exit 75 on return. Compare both readers for duplicate-key rejection,
   explicit `--config`, selected/sticky profiles, profile `.env` interpolation and precedence over shell/project
   values, managed overlays, valid YAML forms and an invalid scalar. Verify the key keeps its bootstrap
   expansion despite later env changes. Check fork clears timer/state, exec preserves the timer
   and resets caught handlers, and gateway re-exec re-arms the original deadline's remainder.
2. **Existing entry paths.** Use `scripts/run_tests.sh` for focused startup, liveness, systemd, admission, guarded
   restart and ticket contracts. Verify notify/simple units, finite target-profile durations and no progress
   extensions. Test false then true notification, and persistent false → 75 without admission or watchdog feeds.
   Stall notification and expire after a successful notify but before local commit. Check retry for signal, exit
   75 and fatal configuration. Exercise `python cli.py --gateway` and direct module entry with delayed imports and
   an elapsed override. Test bare and explicit runs. In isolated s6, stall dispatch past both the soft
   deadline and former hard deadline and verify CMD survival. Expire the owner during dispatch and just after successful dispatch in separate runs. Both CMD
   heartbeats (exec and exec-failure fallback) survive past the old deadline while s6 replaces the owner and
   the successor becomes ready. Verify interrupted store recovery.
3. **Isolated m5 acceptance after implementation.** Use a private short root under this worktree's
   `.th1-2663-scratch/` with separate HOME, HERMES_HOME, HERMES_RUNTIME_DIR and XDG dirs. Use the worktree entry
   point, a clean env, no live credentials or supervisor markers, a short hard budget, and a test-only latch in
   the startup path before READY. Give each run its own socket paths, check macOS length limits, and use only
   fixture PIDs and labels for cleanup. Never contact the live gateway or Desktop.
   - **(a) Supervised fixture.** Render the production launchd plist with the generated
     `hermes_cli.stderr_timestamp` wrapper → CLI → owner chain, scratch paths, a unique fixture label and
     `SuccessfulExit=false`. Bootstrap only that fixture in the test user domain. Hold the first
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
to size it. Persistent failures can exhaust restart budgets. Uninterruptible kernel waits and supervisor outages
remain outside the guarantee. The provisional 1,200-second interval can outlast a shorter configured ceiling through timer replacement.
Suspend and clock steps rely on kernel semantics above, with optional disposable-VM verification. The swap-to-READY has the CPython dispatch
and GIL limits described above. A dependency that replaces or masks SIGALRM can defeat the hard gate
before any Python integrity check runs. Exact pre-deadline inline definitions are stale. The existing managed
refresh paths regenerate them. The caller's ensure deadline bounds service-manager waits and retries.
With under two seconds left, ensure leaves the stale job for the next call. A launchd refresh reserves
one second for restoration. After a bootout timeout, refresh checks registration before attempting
bootstrap. An unloaded job with unconfirmed restoration surfaces as a service-start error.
Legacy units arm after interpreter startup and the bootstrap import header. A stale systemd unit or
drop-in can preempt an in-budget boot. After local commit, fresh runtime probes establish liveness and a GIL-held hang remains outside the startup guarantee.
On `teo-mbp-m5` (Darwin arm64, Python 3.11.15), a disposable
`./venv/bin/python -B -I -S -` probe held the lock across delivery. A real alarm
made pending before the swap and unblocked before READY exited 75. Injected
delivery after swap and disarm returned 75 before READY and survived (0) after
READY. The XNU late callout itself remains untested.
## Design review closure

| Review | Finding | Design closure |
| --- | --- | --- |
| Rev2 | Handoff window | Lock-free handler exits 75 before READY, yields after READY. Minimal commit window and probe evidence above. |
| Rev2, rev3, rev4 | s6 redirect | Single classification after the fallback arm, reused by dispatch. Stall and both heartbeat fixtures cover survival. |
| Rev2, rev3 | systemd notify | Send with the owner alarm armed, then commit READY. Bounded failure and retry, finite unit, reload and rollout checks. |
| Rev2 | Legacy entry | Early arm for `cli.py --gateway`, shared override, and explicit coverage of loop entry paths. |
| Rev3 | launchd wrapper | Owner wait beats held-open pipes. Bounded drain and generated-wrapper acceptance. |
| Rev3, rev4 | Pre-override interval | Explicit fallback exception, elapsed budget charged from entry and separate stall tests. |
| Rev4 | Reader parity | Shared ruamel parser, profile and config selection, dotenv snapshot, overlay, validation and parity fixtures. |
