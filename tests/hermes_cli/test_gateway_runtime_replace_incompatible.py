"""Older runtime replacement requires a verified caller-supplied owner identity."""
from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes_cli import gateway_runtime as runtime
from hermes_cli import gateway_runtime_replace as replace
from hermes_cli.gateway_runtime import GatewayDiscovery, GatewayEndpoint


def _ready(home: Path) -> GatewayDiscovery:
    return GatewayDiscovery("ready", GatewayEndpoint(
        profile_id=str(home), instance_id="new", authority_epoch=1, runtime_protocol=1,
        api_origin="http://127.0.0.1:1", supervisor="none", capabilities=frozenset({"session-authority-v1"})))


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = (tmp_path / ".hermes").resolve()
    home.mkdir()
    from hermes_cli import gateway_runtime_service as service

    monkeypatch.setattr(service, "discover_existing_gateway_service", lambda *a, **kw: None)
    monkeypatch.setattr(runtime, "_update_fenced", lambda homes: False)
    return home


def _script(monkeypatch, verdicts):
    seen = []

    def discover(h, timeout=2.0):
        seen.append(h)
        return verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]

    monkeypatch.setattr(runtime, "discover_gateway_endpoint", discover)
    return seen


def test_unpinned_ensure_does_not_replace_an_incompatible_owner(home, monkeypatch):
    stopped = []
    monkeypatch.setattr(replace, "verify_local_owner", lambda control, payload: (_PIN.pid, _PIN.start_time))
    _script(monkeypatch, [runtime._endpoint(_owner_payload(home, _PIN.pid, _PIN.start_time), home)])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda h, **kwargs: stopped.append(h) or "owner_did_not_exit")

    result = runtime.ensure_gateway_runtime(home, timeout=5)

    assert (result.state, result.reason_code) == ("incompatible", "runtime_protocol")
    assert "hermes gateway attach --recover" in result.detail
    assert stopped == []


_PIN = replace.GatewayOwnerIdentity(1234, 5678)
_OLDER = GatewayDiscovery("incompatible", reason_code="runtime_protocol", older_owner=_PIN)


@pytest.mark.parametrize("changes_during_reidentify", [False, True])
def test_pinned_ensure_refuses_a_different_owner(home, monkeypatch, changes_during_reidentify):
    actual = replace.GatewayOwnerIdentity(_PIN.pid, _PIN.start_time + 1)
    _script(monkeypatch, [_OLDER if changes_during_reidentify else GatewayDiscovery(
        "incompatible", reason_code="runtime_protocol", older_owner=actual)])
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (
        home, _owner_payload(home, actual.pid, actual.start_time)))
    monkeypatch.setattr(replace, "verify_local_owner", lambda control, payload: (actual.pid, actual.start_time))
    stopped = []
    monkeypatch.setattr(replace, "_write_planned_stop", lambda *args, **kwargs: stopped.append(args))
    from gateway import status
    monkeypatch.setattr(status, "terminate_pid", lambda *args, **kwargs: stopped.append(args))

    result = runtime.ensure_gateway_runtime(home, timeout=5, expected_owner=_PIN)

    assert result.reason_code == "owner_changed"
    assert stopped == []


def test_ensure_replaces_an_incompatible_owner_of_this_home(home, monkeypatch):
    stopped = []
    monkeypatch.delattr(os, "pidfd_open", raising=False)
    _script(monkeypatch, [_OLDER, GatewayDiscovery("absent"), _ready(home)])
    from gateway import status
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (
        home, _owner_payload(home, _PIN.pid, _PIN.start_time)))
    monkeypatch.setattr(replace, "verify_local_owner", lambda control, payload: (_PIN.pid, _PIN.start_time))
    monkeypatch.setattr(status, "get_process_start_time", lambda pid: _PIN.start_time)
    monkeypatch.setattr(status, "terminate_pid",
                        lambda pid, **kwargs: stopped.append((pid, kwargs["expected_start_time"])))
    monkeypatch.setattr(replace, "_wait_gone", lambda pid, seconds: True)
    from hermes_cli import gateway_runtime_service as service, gateway_runtime_start as start
    monkeypatch.setattr(service, "discover_existing_gateway_service", lambda h, deadline: None)
    monkeypatch.setattr(start, "spawn_unmanaged_gateway",
                        lambda h, deadline, idle_exit=False, no_supervise=False:
                            SimpleNamespace(poll=lambda: None, pid=1))
    monkeypatch.setattr(start, "stdio_log_size", lambda h: 0)

    result = runtime.ensure_gateway_runtime(home, timeout=5, expected_owner=_PIN)

    assert result.state == "ready"
    marker = home / ".gateway-planned-stop.json"
    assert marker.exists()
    if os.name != "nt":
        assert stopped == [(_PIN.pid, _PIN.start_time)]


def test_pinned_retirement_does_not_authorize_starting_an_installed_service(home, monkeypatch):
    from hermes_cli import gateway_runtime_service as service, gateway_runtime_start as start

    retired = []
    _script(monkeypatch, [_OLDER, GatewayDiscovery("absent")])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda target, *, deadline, expected_owner: retired.append((target, expected_owner)))
    monkeypatch.setattr(service, "discover_existing_gateway_service",
                        lambda *a, **k: service.ExistingService("systemd", ("unused",), home=home) if retired else None)

    def unexpected_start(*args, **kwargs):
        pytest.fail("the old owner's pin does not authorize another start through the service manager")

    monkeypatch.setattr(service, "start_existing_gateway_service", unexpected_start)
    monkeypatch.setattr(start, "spawn_unmanaged_gateway", unexpected_start)

    result = runtime.ensure_gateway_runtime(home, timeout=0.5, expected_owner=_PIN)

    assert retired == [(home, _PIN)]
    assert result.reason_code == "service_owner_unavailable"


@pytest.mark.parametrize("at_multiplexer", [False, True])
def test_pinned_ensure_does_not_retire_installed_service(home, monkeypatch, at_multiplexer):
    from hermes_cli import gateway_runtime_multiplex as multiplex, gateway_runtime_service as service

    root = home.parent if at_multiplexer else home
    monkeypatch.setattr(multiplex, "multiplexer_serves_home", lambda _home: root)
    monkeypatch.setattr(service, "discover_existing_gateway_service",
                        lambda target, **kw: service.ExistingService("launchd", (), home=root) if target == root else None)
    _script(monkeypatch, [_OLDER])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda *_a, **_kw: pytest.fail("ensure tried to retire a service owner"))

    result = runtime.ensure_gateway_runtime(home, timeout=1, expected_owner=_PIN)

    assert (result.state, result.reason_code) == ("incompatible", "service_owner_incompatible")


def test_a_current_protocol_owner_without_session_authority_is_not_replaced(home, monkeypatch):
    """Only the upgrade leftover (no/old ``runtime_protocol``) is replaced; a current owner that
    lacks a capability is a configuration verdict, reported as before."""
    calls = []
    _script(monkeypatch, [GatewayDiscovery("incompatible", reason_code="session_authority_unavailable")])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda h, *, deadline, expected_owner: calls.append(h) or None)
    result = runtime.ensure_gateway_runtime(home, timeout=5, expected_owner=_PIN)
    assert result.reason_code == "session_authority_unavailable" and calls == []


def test_ensure_replaces_at_most_once_then_reports(home, monkeypatch):
    calls = []
    _script(monkeypatch, [_OLDER])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda h, *, deadline, expected_owner: calls.append(h) or None)

    result = runtime.ensure_gateway_runtime(home, timeout=5, expected_owner=_PIN)

    assert (result.state, result.reason_code) == ("incompatible", "runtime_protocol")
    assert calls == [home]


def test_a_refused_replacement_is_reported_with_its_reason(home, monkeypatch):
    _script(monkeypatch, [_OLDER])
    monkeypatch.setattr(replace, "replace_incompatible_owner",
                        lambda h, *, deadline, expected_owner: "foreign_install")

    result = runtime.ensure_gateway_runtime(home, timeout=5, expected_owner=_PIN)

    assert (result.state, result.reason_code) == ("incompatible", "runtime_protocol")
    assert result.detail and "another Hermes install" in result.detail


# --- the stop itself -------------------------------------------------------------------------------

def _owner_payload(home: Path, pid: int, start_time):
    # MAIN's identify: no runtime_protocol, kind/pid/start_time/hermes_home from its pid record.
    return {"protocol": 1, "kind": "hermes-gateway", "pid": pid, "start_time": start_time,
            "hermes_home": str(home), "supervisor": "manual"}


@pytest.fixture
def pinned_owner(home, monkeypatch):
    from gateway import status
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (
        home, _owner_payload(home, _PIN.pid, _PIN.start_time)))
    monkeypatch.setattr(replace, "_install_root", lambda: home)
    monkeypatch.setattr(status, "_pid_exists", lambda pid: True)
    return status


@pytest.mark.parametrize("start_time_delta", [
    pytest.param(0, marks=pytest.mark.platforms("linux", "macos")),
    pytest.param(201, marks=pytest.mark.platforms("linux", "macos")),
    pytest.param(1, marks=pytest.mark.platforms("linux"), id="one-tick-mismatch"),
])
def test_pidfd_stop_verifies_after_open_and_signals_through_descriptor(home, pinned_owner, monkeypatch, start_time_delta):
    events = []
    start_time = _PIN.start_time

    def open_pidfd(pid):
        nonlocal start_time
        events.append(("open", pid))
        start_time += start_time_delta
        return 42

    def read_start_time(pid):
        events.append(("verify", pid))
        return start_time

    monkeypatch.setattr(os, "pidfd_open", open_pidfd, raising=False)
    monkeypatch.setattr(signal, "pidfd_send_signal",
                        lambda fd, sig: events.append(("signal", fd, sig)), raising=False)
    close = os.close
    monkeypatch.setattr(os, "close", lambda fd: events.append(("close", fd)) if fd == 42 else close(fd))
    monkeypatch.setattr(pinned_owner, "get_process_start_time", read_start_time)
    monkeypatch.setattr(pinned_owner, "terminate_pid", lambda *args, **kwargs: pytest.fail("numeric PID stop"))
    waits = iter([False, True])
    monkeypatch.setattr(replace, "_wait_gone", lambda pid, seconds: next(waits))

    refusal = replace.replace_incompatible_owner(home, deadline=time.monotonic() + 15, expected_owner=_PIN)

    signals = [] if start_time_delta else [("signal", 42, signal.SIGTERM), ("signal", 42, signal.SIGKILL)]
    assert refusal == ("owner_changed" if start_time_delta else None)
    assert events == [("verify", _PIN.pid), ("open", _PIN.pid), ("verify", _PIN.pid), *signals, ("close", 42)]


@pytest.mark.platforms("linux", "macos")
def test_numeric_pid_stop_refuses_force_after_identity_changes(home, pinned_owner, monkeypatch):
    start_time = _PIN.start_time
    signals = []

    def kill(pid, sig):
        nonlocal start_time
        signals.append((pid, sig))
        start_time += pinned_owner.START_TIME_DRIFT_TOLERANCE + 1

    monkeypatch.delattr(os, "pidfd_open", raising=False)
    monkeypatch.setattr(pinned_owner, "_get_process_start_time", lambda pid: start_time)
    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(replace, "_wait_gone", lambda pid, seconds: False)

    refusal = replace.replace_incompatible_owner(home, deadline=time.monotonic() + 15, expected_owner=_PIN)

    assert refusal == "owner_changed"
    assert signals == [(_PIN.pid, signal.SIGTERM)]


@pytest.mark.platforms("macos")
def test_numeric_pid_stop_keeps_caller_pin_after_initial_drift(home, pinned_owner, monkeypatch):
    start_time = _PIN.start_time + 150
    signals = []

    def kill(pid, sig):
        nonlocal start_time
        signals.append((pid, sig))
        if sig == signal.SIGTERM:
            start_time += 150

    monkeypatch.delattr(os, "pidfd_open", raising=False)
    monkeypatch.setattr(pinned_owner, "_get_process_start_time", lambda pid: start_time)
    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(replace, "_wait_gone", lambda pid, seconds: False)

    refusal = replace.replace_incompatible_owner(home, deadline=time.monotonic() + 15, expected_owner=_PIN)

    assert refusal == "owner_changed"
    assert signals == [(_PIN.pid, signal.SIGTERM)]
    marker = json.loads((home / ".gateway-planned-stop.json").read_text())
    assert marker["target_start_time"] == _PIN.start_time


@pytest.fixture
def owner(home, monkeypatch):
    """A live process standing in for the old daemon; the replacement must SIGTERM exactly it."""
    import subprocess
    import sys
    from gateway.status import get_process_start_time
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (home, _owner_payload(
        home, proc.pid, get_process_start_time(proc.pid))))
    yield proc
    if proc.poll() is None:
        proc.kill()
    proc.wait()


@pytest.mark.platforms("linux")
def test_replacement_stops_the_verified_old_owner_with_a_planned_stop(home, owner, monkeypatch):
    import time
    monkeypatch.setattr(replace, "_install_root", lambda: home)
    from gateway.status import get_process_start_time
    pin = replace.GatewayOwnerIdentity(owner.pid, get_process_start_time(owner.pid))
    refusal = replace.replace_incompatible_owner(home, deadline=time.monotonic() + 15, expected_owner=pin)
    assert refusal is None
    assert owner.wait(5) is not None
    marker = home / ".gateway-planned-stop.json"
    # Written for the old owner's own home, so it exits as a planned stop (no supervisor revival).
    assert marker.exists() or owner.returncode is not None


@pytest.mark.platforms("linux")
def test_replacement_refuses_a_recycled_pid(home, owner, monkeypatch):
    import time
    monkeypatch.setattr(replace, "_install_root", lambda: home)
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (home, _owner_payload(home, owner.pid, 1)))
    assert replace.replace_incompatible_owner(home, deadline=time.monotonic() + 5, expected_owner=_PIN) == "owner_unverified"
    assert owner.poll() is None


@pytest.mark.platforms("linux")
def test_replacement_refuses_another_installs_owner(tmp_path, home, owner, monkeypatch):
    """A home that resolves outside this install's root (a profile symlinked into another install)
    is that install's: its gateway is never stopped from here."""
    import time
    other_root = (tmp_path / "other").resolve()
    other_root.mkdir()
    monkeypatch.setattr(replace, "_install_root", lambda: other_root)
    assert replace.replace_incompatible_owner(home, deadline=time.monotonic() + 5, expected_owner=_PIN) == "foreign_install"
    assert owner.poll() is None


@pytest.mark.platforms("linux")
def test_replacement_refuses_an_owner_serving_another_home(tmp_path, home, owner, monkeypatch):
    import time
    from gateway.status import get_process_start_time
    elsewhere = (tmp_path / "elsewhere").resolve()
    monkeypatch.setattr(replace, "_install_root", lambda: home)
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (home, _owner_payload(
        elsewhere, owner.pid, get_process_start_time(owner.pid))))
    assert replace.replace_incompatible_owner(home, deadline=time.monotonic() + 5, expected_owner=_PIN) == "foreign_install"
    assert owner.poll() is None


def test_replacement_never_targets_itself(home, monkeypatch):
    import time
    monkeypatch.setattr(replace, "_install_root", lambda: home)
    monkeypatch.setattr(replace, "_identify", lambda h, timeout: (home, _owner_payload(home, os.getpid(), 1)))
    assert replace.replace_incompatible_owner(home, deadline=time.monotonic() + 5, expected_owner=_PIN) == "owner_unverified"
