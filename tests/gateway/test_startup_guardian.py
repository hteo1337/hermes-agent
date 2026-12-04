"""Standalone startup guardian lease and group-lifetime contracts (TH1-3152)."""

from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

import pytest

from gateway import startup_guardian_receipts as receipts
from gateway.startup_guardian import StartupCleanupPending, cleared_startup_leases
from tests.waiting import wait_until

pytestmark = pytest.mark.platforms("linux", "macos")

_BOOT_SCOPE = ("test-single-boot", "test-local-namespace")
_OWNER = """
import os, signal, subprocess, sys, time, uuid
from pathlib import Path
import gateway.startup_guardian as guardian
from gateway.runtime_ownership import ProfileOwnership
from hermes_startup_deadline import arm, commit_ready, owner_ready
arm()
home = Path(sys.argv[1]).resolve()
reservation = ProfileOwnership()
reservation.reserve([home])
guardian._boot_scope = lambda: ('test-single-boot', 'test-local-namespace')
guardian._WORKER_ENTRY = sys.argv[3] + guardian._WORKER_ENTRY
owner = guardian.StartupGuardian([home], generation=uuid.uuid4().hex)
process = owner.spawn([sys.executable, '-c', sys.argv[2], str(home)],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
assert commit_ready() and owner_ready()
(home / 'helper').write_text(str(process.pid))
while command := sys.stdin.read(1):
    if command == 'x':
        process._process.kill()
        process._process.wait()
        (home / 'helper-reaped').touch()
    if command == 'v':
        deadline = time.monotonic() + 2
        while owner._processes and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not owner._processes
        assert process._control.fileno() == -1
        (home / 'control-closed').touch()
    if command == 'd':
        os.kill(os.getpid(), signal.SIGKILL)
"""
_DELAYED_KILL = """
import os, signal
_send_group_signal = os.killpg
def defer_victim_exit(group, sig):
    if group == 0 and sig == signal.SIGKILL:
        os._exit(137)
    _send_group_signal(group, sig)
os.killpg = defer_victim_exit
"""
_PAYLOAD = """
import fcntl, os, signal, sys, time
from pathlib import Path
home = Path(sys.argv[1]); available = home / 'release'
signal.signal(signal.SIGTERM, signal.SIG_IGN)
with (home / 'resource').open('w') as resource:
    fcntl.flock(resource, fcntl.LOCK_EX)
    (home / 'holding').write_text(str(os.getpgrp()))
    deadline = time.monotonic() + 10
    while not available.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
"""

_GRANDCHILD_PAYLOAD = f"""
import subprocess, sys
child = subprocess.Popen([sys.executable, '-c', {_PAYLOAD!r}, sys.argv[1]])
raise SystemExit(child.wait())
"""


def _resource_released(home):
    import fcntl

    with (home / "resource").open("r+") as resource:
        try:
            fcntl.flock(resource, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


@contextmanager
def _resource_owner(home: Path, *, payload: str = _PAYLOAD, worker_prefix: str = ""):
    with subprocess.Popen([sys.executable, "-c", _OWNER, str(home), payload, worker_prefix],
                          stdin=subprocess.PIPE, start_new_session=True) as owner:
        try:
            assert wait_until(lambda: (home / "holding").exists() and (home / "helper").exists(), timeout=6)
            yield owner
        finally:
            (home / "release").touch()


def _send_owner_command(owner, command):
    owner.stdin.write(command)
    owner.stdin.flush()


def test_guardian_finishes_group_cleanup_on_owner_death(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "_boot_scope", lambda: _BOOT_SCOPE)
    with _resource_owner(tmp_path, payload=_GRANDCHILD_PAYLOAD) as owner:
        assert (tmp_path / "holding").read_text() == (tmp_path / "helper").read_text()
        assert not _resource_released(tmp_path)
        _send_owner_command(owner, b"d")
        assert owner.wait(timeout=3) == -signal.SIGKILL
        with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 5):
            assert _resource_released(tmp_path)


def test_helper_loss_refuses_claim_while_payload_holds_resource(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "_boot_scope", lambda: _BOOT_SCOPE)
    real_killpg = os.killpg
    observations = []

    def observe_group(pgid, signum):
        observations.append((pgid, signum))
        assert signum == 0
        return real_killpg(pgid, signum)

    monkeypatch.setattr(os, "killpg", observe_group)
    with _resource_owner(tmp_path) as owner:
        _send_owner_command(owner, b"x")
        assert wait_until(lambda: (tmp_path / "helper-reaped").exists(), timeout=3)
        _send_owner_command(owner, b"d")
        owner.wait(timeout=3)
        with pytest.raises(StartupCleanupPending, match="group still present"):
            with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 0.1):
                pytest.fail("a free lease still had a live member")
        assert observations and not _resource_released(tmp_path)
        (tmp_path / "release").touch()
        with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 5):
            assert _resource_released(tmp_path)


def test_kill_intent_and_free_lease_do_not_authorize_early_claim(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "_boot_scope", lambda: _BOOT_SCOPE)
    # The fixture drops the helper immediately after KILL intent and lets a
    # TERM-ignoring payload hold the resource until we release its exit.
    with _resource_owner(tmp_path, worker_prefix=_DELAYED_KILL) as owner:
        _send_owner_command(owner, b"d")
        owner.wait(timeout=3)
        assert wait_until(lambda: any(tmp_path.glob("gateway-startup-*/*/kill-intent")), timeout=5)
        with pytest.raises(StartupCleanupPending, match="group still present"):
            with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 1):
                pytest.fail("observed members forbid PID publication")
        assert not _resource_released(tmp_path)
        (tmp_path / "release").touch()
        with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 5):
            assert _resource_released(tmp_path)


def test_live_owner_and_reused_group_receive_no_signals(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "_boot_scope", lambda: _BOOT_SCOPE)
    real_kill = os.kill
    real_killpg = os.killpg
    observations = []
    owner_observations = []

    def observe_owner(pid, signum):
        owner_observations.append((pid, signum))
        assert signum == 0
        return real_kill(pid, signum)

    def observe_group(pgid, signum):
        observations.append((pgid, signum))
        assert signum == 0
        return real_killpg(pgid, signum)

    monkeypatch.setattr(os, "killpg", observe_group)
    monkeypatch.setattr(os, "kill", observe_owner)
    with _resource_owner(tmp_path) as owner:
        with pytest.raises(StartupCleanupPending, match="owner is live"):
            with cleared_startup_leases([tmp_path], deadline=time.monotonic()):
                pytest.fail("a live owner still controls the group")
        assert not observations and owner_observations == [(owner.pid, 0)]
        _send_owner_command(owner, b"d")
        owner.wait(timeout=3)
        with cleared_startup_leases([tmp_path], deadline=time.monotonic() + 5):
            assert _resource_released(tmp_path)

    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                          stdin=subprocess.PIPE, start_new_session=True) as unrelated:
        reference = tmp_path / "gateway-startup.json"
        record = json.loads(reference.read_text())
        record.update(pid=unrelated.pid, start_time=1)
        reference.write_text(json.dumps(record))
        phase = next(tmp_path.glob("gateway-startup-*/*/receipt"))
        phase.write_text(json.dumps({"phase": "may-have-executed", "pgid": unrelated.pid}))
        with pytest.raises(StartupCleanupPending, match="group still present"):
            with cleared_startup_leases([tmp_path], deadline=time.monotonic()):
                pytest.fail("a reused group number grants no claim authority")
        assert owner_observations[-1] == observations[-1] == (unrelated.pid, 0)
        assert unrelated.poll() is None
        with suppress(BrokenPipeError):
            unrelated.stdin.close()


def test_smaller_successor_checks_leases_from_previous_multiplexer(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "_boot_scope", lambda: _BOOT_SCOPE)
    anchor = tmp_path / "a"
    home = tmp_path / "root"
    anchor.mkdir(mode=0o700)
    home.mkdir(mode=0o700)
    with _resource_owner(anchor):
        # Model the same generation's reference published in both reserved homes.
        source = anchor / receipts.REFERENCE
        record = json.loads(source.read_text())
        record["homes"] = [str(anchor), str(home)]
        reference = home / receipts.REFERENCE
        reference.write_text(json.dumps(record))
        reference.chmod(0o600)
        with pytest.raises(StartupCleanupPending, match="owner is live"):
            with cleared_startup_leases([home], deadline=time.monotonic()):
                pytest.fail("a live multiplexer still owns the generation")
        (anchor / "release").touch()
    with cleared_startup_leases([home], deadline=time.monotonic() + 5):
        assert _resource_released(anchor)


def test_last_helper_is_pruned_and_control_closed_after_ready(tmp_path):
    with _resource_owner(tmp_path) as owner:
        _send_owner_command(owner, b"xv")
        assert wait_until(lambda: (tmp_path / "control-closed").exists(), timeout=4)
        assert owner.poll() is None
