"""The owner deadline is enforced by the kernel and retired by readiness."""

import signal
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.platforms("macos", "linux")


def run_owner(code):
    return subprocess.run([sys.executable, "-B", "-c", textwrap.dedent(code)],
                          capture_output=True, timeout=4, check=False)


def test_default_action_kills_gil_held_owner():
    owner = run_owner("""
        import ctypes
        import hermes_startup_deadline as gate

        gate.arm()
        gate.replace(0.25)
        ctypes.PyDLL(None).sleep(2)
    """)
    assert owner.returncode == -signal.SIGALRM, owner.stderr  # windows-footgun: ok — POSIX test marker


def test_pending_alarm_dispatched_during_commit_exits_75():
    owner = run_owner("""
        import os
        import signal
        import hermes_startup_deadline as gate

        gate.arm()
        install_handler = signal.signal

        def deliver_pending(signum, handler):
            signal.pthread_sigmask(signal.SIG_BLOCK, {signum})
            os.kill(os.getpid(), signum)
            assert signum in signal.sigpending()
            install_handler(signum, handler)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signum})

        signal.signal = deliver_pending
        gate.commit_ready()
    """)
    assert owner.returncode == 75, owner.stderr


def test_late_dispatch_of_posted_signal_yields_to_ready():
    owner = run_owner("""
        import os
        import signal
        import time
        import hermes_startup_deadline as gate

        gate.arm()
        gate.replace(0.5)
        install_handler = signal.signal

        def defer_dispatch(signum, handler):
            signal.pthread_sigmask(signal.SIG_BLOCK, {signum})
            os.kill(os.getpid(), signum)
            assert signum in signal.sigpending()
            install_handler(signum, handler)

        signal.signal = defer_dispatch
        assert gate.commit_ready()
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
        assert not gate.claim_expiry(startup_only=True)
        time.sleep(0.6)
    """)
    assert owner.returncode == 0, owner.stderr


def test_exec_adopts_original_deadline():
    owner = run_owner("""
        import os
        import sys
        import hermes_startup_deadline as gate

        gate.DEFAULT_SECONDS = 1
        gate.arm()
        os.execve(sys.executable, [sys.executable, "-B", "-c",
            "import time, hermes_startup_deadline as gate; gate.arm(); time.sleep(2)"],
            gate.exec_environment())
    """)
    assert owner.returncode == -signal.SIGALRM, owner.stderr  # windows-footgun: ok — POSIX test marker


def test_elapsed_override_exits_without_replacing_alarm():
    owner = run_owner("""
        import time
        import hermes_startup_deadline as gate

        gate.arm()
        time.sleep(0.1)
        gate.replace(0.05)
    """)
    assert owner.returncode == 75, owner.stderr


def test_fork_clears_startup_authority_and_timer():
    owner = run_owner("""
        import os
        import signal
        import hermes_startup_deadline as gate

        gate.arm()
        child = os.fork()
        if child == 0:
            assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
            assert not gate.startup_active()
            os._exit(0)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        assert gate.startup_active()
    """)
    assert owner.returncode == 0, owner.stderr


def test_control_ticket_mint_waits_for_ready(tmp_path):
    from gateway.control_socket import GatewayControlServer
    from gateway.runtime_bootstrap import TicketStore

    home = str(tmp_path.resolve())
    descriptor = {"state": "starting"}
    server = GatewayControlServer(tmp_path)
    server.ticket_ready = lambda: descriptor["state"] == "ready"
    server.ticket_store = TicketStore("owner", frozenset({home}))
    request = {
        "protocol": 1, "verb": "session-ticket",
        "params": {"profile_id": home, "instance_id": "owner", "purpose": "interactive"},
    }
    with pytest.raises(PermissionError, match="starting"):
        server._session_ticket(request, "uid:fixture")
    descriptor["state"] = "ready"
    assert server._session_ticket(request, "uid:fixture")["instance_id"] == "owner"
