"""Process-local kernel deadline for gateway startup on macOS and Linux."""

import math
import os
import signal
import sys
import threading
import time

DEFAULT_SECONDS = 1200
# Darwin's timeval seconds field is signed 32-bit.
MAX_SECONDS = 2**31 - 1
_EXEC_DEADLINE = "_HERMES_STARTUP_EXEC_DEADLINE"
_ALARM = getattr(signal, "SIGALRM", None)
_TICK = 0.000001
_TIMER_SLOP = 0.02  # system call rounding and the replacement syscall boundary
_lock = threading.Lock()
_state = None
_started = 0.0
_deadline = 0.0
_configured_seconds = None
_fork_hook_installed = False


def gateway_entry(argv, module="hermes_cli.main"):
    """Match owner candidates without touching config, the filesystem or service managers."""
    args = list(argv)
    if args[:1] == ["--run-module"] and len(args) >= 2:
        module, args = args[1], args[2:]
    if "--help" in args or "-h" in args:
        return None
    if module == "gateway.run":
        return "run"
    if module == "cli":
        return "run" if "--gateway" in args else None
    if module != "hermes_cli.main":
        return None
    # argparse accepts unique long-option prefixes and attached short values.
    if any(
        (arg.startswith("-") and arg[1:].lstrip("Vw").startswith("z"))
        or (arg.startswith("--o") and "--oneshot".startswith(arg.partition("=")[0]))
        for arg in args
    ):
        return None
    # Match the CLI's pre-parser without importing argparse or resolving paths.
    value_flags = {
        "-p", "--profile", "-m", "--model", "--provider",
        "--reasoning", "-t", "--toolsets", "-r", "--resume", "-s", "--skills",
        "--usage-file", "--in", "--cpu-profile", "-c", "--continue",
    }
    while args and args[0].startswith("-") and args[0] != "--gateway":
        if args[0] == "--":
            args = args[1:]
            break
        args = args[2:] if args[0] in value_flags else args[1:]
    if args[:1] == ["gateway"]:
        args = args[1:]
        while args and (args[0] in ("-p", "--profile") or args[0].startswith("--profile=")):
            args = args[1:] if "=" in args[0] else args[2:]
        if not args or args[0] == "run" or args[0] in ("--no-supervise", "--quiet", "-q"):
            return "run"
        if args[0] == "restart" and "--detach" not in args and "--expected-owner" not in args:
            return "restart"
    return "run" if args[:1] == ["--gateway"] else None


def arm_gateway_entry():
    """Cover inline launchers that import bootstrap before dispatch."""
    if gateway_entry(sys.argv[1:]):
        arm()


def _check_signal_slot():
    if (signal.getsignal(_ALARM) != signal.SIG_DFL
            or _ALARM in signal.pthread_sigmask(signal.SIG_BLOCK, [])):
        raise RuntimeError("Gateway startup requires default, unblocked SIGALRM")


def _log(event, seconds):
    print(f"Gateway startup deadline {event}: pid={os.getpid()} seconds={seconds:.6f}",
          file=sys.stderr, flush=True)


def arm():
    """Arm the fallback or adopt the still-live timer from our launcher."""
    global _state, _started, _deadline, _fork_hook_installed
    if sys.platform not in ("darwin", "linux") or _ALARM is None:
        return
    if _state is None:
        _started = time.monotonic()
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("Gateway startup deadline requires the main thread")
        _check_signal_slot()
        remaining, interval = signal.getitimer(signal.ITIMER_REAL)
        inherited = os.environ.pop(_EXEC_DEADLINE, None)
        if remaining and inherited is not None and not interval:
            _deadline = float(inherited)
            if not math.isfinite(_deadline) or _deadline <= _started:
                os._exit(75)
            _started = _deadline - DEFAULT_SECONDS
        elif remaining or interval:
            raise RuntimeError("Gateway startup requires unused ITIMER_REAL")
        elif inherited is not None:
            os._exit(75)
        else:
            _deadline = _started + DEFAULT_SECONDS
            signal.setitimer(signal.ITIMER_REAL, max(_TICK, _deadline - time.monotonic()))
        _state = "starting"
        if not _fork_hook_installed:
            os.register_at_fork(after_in_child=_after_fork)
            _fork_hook_installed = True
        _log("provisional", _deadline - time.monotonic())


def exec_environment():
    """Export the deadline only to a supported in-place re-exec."""
    env = os.environ.copy()
    if _state == "starting":
        _check_signal_slot()
        env[_EXEC_DEADLINE] = str(_deadline)
    return env


def claim_budget_deadline() -> float:
    """Leave a small window to report a bounded cleanup refusal before SIGALRM."""
    now = time.monotonic()
    return max(now, _deadline - 0.1) if _state == "starting" else now + DEFAULT_SECONDS


def configured_seconds() -> float | None:
    return _configured_seconds


def needs_configuration():
    return _state == "starting" and _configured_seconds is None


def replace(seconds):
    """Charge the configured ceiling from the original entry sample."""
    global _configured_seconds, _deadline
    if _state != "starting" or _configured_seconds is not None:
        return
    deadline = _started + seconds
    with _lock:
        if _state != "starting":
            return
        now = time.monotonic()
        remaining = deadline - now
        if remaining <= 0 or now >= _deadline:
            os._exit(75)
        signal.setitimer(signal.ITIMER_REAL, max(_TICK, remaining))
        if time.monotonic() >= min(deadline, _deadline):
            os._exit(75)
        _deadline = deadline
        _configured_seconds = seconds
    _log("configured", seconds)


def _deadline_handler(_signum, _frame):
    if _state not in ("ready", "retired"):
        os._exit(75)


def retire(*, redirect=False):
    global _state
    if _state != "starting":
        return
    signal.signal(_ALARM, signal.SIG_IGN if redirect else _deadline_handler)
    signal.setitimer(signal.ITIMER_REAL, 0)
    _state = "retired"


def _intact():
    before = time.monotonic()
    remaining, interval = signal.getitimer(signal.ITIMER_REAL)
    after = time.monotonic()
    return (
        remaining > 0 and not interval
        and before + remaining - _TIMER_SLOP <= _deadline <= after + remaining + _TIMER_SLOP
        and signal.getsignal(_ALARM) == signal.SIG_DFL
    )


def check_integrity():
    global _state
    with _lock:
        if _state == "starting" and not _intact():
            _state = "expired"
            os._exit(75)


def owner_ready():
    return _state == "ready"


def startup_active():
    return _state in ("starting", "expired")


def claim_expiry(*, startup_only=False):
    """Claim the startup exit before diagnostics. Ungated legacy callers keep their behavior."""
    global _state
    with _lock:
        if _state == "starting":
            _state = "expired"
            return True
        return _state is None or (_state in ("ready", "retired") and not startup_only)


def readiness_eligible():
    global _state
    with _lock:
        if _state == "starting" and (not _intact() or time.monotonic() >= _deadline):
            _state = "expired"
            os._exit(75)
        return _state in (None, "starting")


def commit_ready():
    global _state
    with _lock:
        if _state is None:
            return True
        if _state != "starting":
            return _state == "ready"
        if not _intact() or time.monotonic() >= _deadline:
            _state = "expired"
            os._exit(75)
        signal.signal(_ALARM, _deadline_handler)
        signal.setitimer(signal.ITIMER_REAL, 0)
        _state = "ready"
    return True


def log_ready():
    if _state == "ready":
        _log("ready", time.monotonic() - _started)


def _after_fork():
    global _state, _lock, _configured_seconds
    if _state is not None:
        signal.signal(_ALARM, signal.SIG_DFL)
    _state = None
    _lock = threading.Lock()
    _configured_seconds = None
    os.environ.pop(_EXEC_DEADLINE, None)
