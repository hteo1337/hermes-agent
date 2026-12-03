"""A delayed Desktop restart must leave the successor alone."""
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_restart_refuses_successor_across_supervisors(monkeypatch, tmp_path):
    from gateway import status
    from hermes_cli import gateway as gw, gateway_runtime_discovery
    from hermes_cli import gateway_lifecycle_guards, gateway_profile_lifecycle
    from hermes_cli import gateway_runtime_replace, gateway_supervised_restart

    stops = []
    results = {}
    monkeypatch.setattr(gw, "get_hermes_home", lambda: tmp_path)
    monkeypatch.setattr(gw, "_refuse_from_inside_gateway", lambda *a: None)
    monkeypatch.setattr(gateway_profile_lifecycle, "profile_lifecycle", lambda *a: False)
    monkeypatch.setattr(gw, "_guard_named_profile_under_multiplexer", lambda **k: None)
    monkeypatch.setattr(gateway_lifecycle_guards, "refuse_while_sessions_live", lambda *a, **k: None)
    monkeypatch.setattr(gw, "_dispatch_via_service_manager_if_s6", lambda *a: False)
    monkeypatch.setattr(gw, "_reap_unsupervised_gateway_orphans", lambda **k: None)
    monkeypatch.setattr(gw, "_owned_gateway_pid", lambda: 42002)
    monkeypatch.setattr(status, "get_running_pid", lambda: 42002)
    monkeypatch.setattr(gw, "is_windows", lambda: False)
    monkeypatch.setattr(gw, "_mark_planned_stop", lambda pid: stops.append(("marker", pid)))
    monkeypatch.setattr(gw.os, "kill", lambda pid, sig: stops.append((sig.name, pid)))
    monkeypatch.setattr(gateway_runtime_replace, "_write_planned_stop",
                        lambda home, pid, born: stops.append(("marker", pid)))
    monkeypatch.setattr(status, "_pid_exists", lambda pid: False)
    monkeypatch.setattr(gw, "_wait_for_gateway_exit", lambda **k: None)
    monkeypatch.setattr(gw, "_wait_for_api_server_port_free", lambda: None)
    monkeypatch.setattr(gw, "_forget_host_gateway_probe", lambda: None)
    monkeypatch.setattr(gateway_supervised_restart, "gateway_declares_external_supervisor", lambda pid: False)
    monkeypatch.setattr(gateway_supervised_restart, "refuse_restart_of_service_managed_gateway", lambda pid: None)
    monkeypatch.setattr(gateway_supervised_restart, "start_restart_replacement", lambda *a, **k: None)
    monkeypatch.setattr(gw, "_service_call", lambda kind, verb, system: stops.append((kind, verb)))

    for kind in ("launchd", "systemd", None):
        replacement = {"pid": 42002, "start_time": 2000, "kind": status._GATEWAY_KIND,
                       "hermes_home": str(tmp_path), "state": "starting", "supervisor": kind or "none"}
        monkeypatch.setattr(gateway_runtime_discovery, "query_identify", lambda *a, **k: replacement)
        monkeypatch.setattr(gw, "_installed_service_kind_for", lambda windows: kind)
        stops.clear()
        code = 0
        try:
            gw._cmd_restart(SimpleNamespace(detach=True, expected_owner=[42001, 1000]))
        except SystemExit as exc:
            code = exc.code
        results[kind] = (code, stops.copy())

    assert results == {kind: (8, []) for kind in ("launchd", "systemd", None)}, results

    # Even a ready successor reusing the numeric PID cannot satisfy the snapshot fingerprint.
    replacement.update(state="ready", runtime_protocol=1, pid=42001)
    monkeypatch.setattr(status, "_pid_exists", lambda pid: True)
    monkeypatch.setattr(status, "get_process_start_time", lambda pid: 2000)
    monkeypatch.setattr(gateway_runtime_replace, "_install_root", lambda: tmp_path)
    monkeypatch.setattr(gw, "_wait_for_pid_exit", lambda *a: True)
    stops.clear()
    with pytest.raises(SystemExit) as exited:
        gw._cmd_restart(SimpleNamespace(detach=True, expected_owner=[42001, 1000]))
    assert exited.value.code == 8
    assert not stops


@pytest.fixture
def guarded_restart(monkeypatch, tmp_path):
    import hermes_dir_acl
    from gateway import status
    from hermes_cli import gateway as gw, gateway_lifecycle_guards, gateway_runtime_discovery
    from hermes_cli import gateway_runtime_replace, gateway_runtime_start, gateway_windows, main_dashboard
    from tools.environments import local

    calls = []
    pid = 42001
    payload = {"pid": pid, "start_time": 1000, "kind": status._GATEWAY_KIND,
               "hermes_home": str(tmp_path), "state": "ready", "runtime_protocol": 1,
               "supervisor": "none"}
    monkeypatch.setattr(gw, "get_hermes_home", lambda: tmp_path)
    monkeypatch.setattr(gw, "_refuse_from_inside_gateway", lambda *a: None)
    monkeypatch.setattr(gw, "_running_under_s6", lambda: False)
    monkeypatch.setattr(gw, "_installed_service_kind", lambda: None)
    monkeypatch.setattr(gw, "_launchctl_supervised_pid", lambda label, **kwargs: 42002)
    monkeypatch.setattr(main_dashboard, "_pid_unified_cgroup_entries", lambda pid: iter(()))
    monkeypatch.setattr(gateway_lifecycle_guards, "refuse_while_sessions_live", lambda *a: None)
    monkeypatch.setattr(gateway_runtime_replace, "_install_root", lambda: tmp_path)
    monkeypatch.setattr(gateway_runtime_discovery, "query_identify", lambda *a, **k: payload)
    monkeypatch.setattr(status, "_pid_exists", lambda pid: True)
    monkeypatch.setattr(status, "get_process_start_time", lambda pid: 1001)
    monkeypatch.setattr(status, "_write_marker", lambda path, record: calls.append(record) or True)
    monkeypatch.setattr(gw, "_get_restart_exit_wait_budget", lambda: 10)
    monkeypatch.setattr(gw, "_wait_for_pid_exit", lambda *a: calls.append("wait") or True)
    monkeypatch.setattr(gw, "_service_call", lambda *a: pytest.fail("service action"))
    monkeypatch.setattr(gw.os, "kill", lambda *a: pytest.fail("unexpected signal"))
    monkeypatch.setattr(local, "gateway_child_env", lambda *a, **k: {})
    monkeypatch.setattr(hermes_dir_acl, "process_is_elevated", lambda: False)
    monkeypatch.setattr(gateway_windows, "windowless_gateway_restart_spec",
                        lambda command: (command, None, {"TEST_GATEWAY": "1"}))
    monkeypatch.setattr(gateway_runtime_start, "start_gateway_job", lambda *a, **k: None)
    monkeypatch.setattr(gateway_runtime_start.subprocess, "Popen",
                        lambda command, **kw: calls.append(("spawn", command)))
    return SimpleNamespace(args=SimpleNamespace(detach=True, expected_owner=[pid, 1000]),
                           gw=gw, payload=payload, calls=calls)


def test_strict_marker_requires_known_start_time(monkeypatch, tmp_path):
    import os

    from gateway import status

    marker = tmp_path / status._PLANNED_STOP_MARKER_FILENAME
    monkeypatch.setattr(status, "_get_planned_stop_marker_path", lambda: marker)
    monkeypatch.setattr(status, "_get_process_start_time", lambda pid: None)
    record = {
        "target_pid": os.getpid(),
        "target_start_time": 1000,
        "strict_start_time": True,
        "written_at": status._utc_now_iso(),
    }
    assert status._write_marker(marker, record)
    assert status.planned_stop_marker_targets_self() is False
    assert status.consume_planned_stop_marker_for_self() is False
    assert status._write_marker(marker, record)
    monkeypatch.setattr(status, "_get_process_start_time", lambda pid: 1001)
    assert status.planned_stop_marker_targets_self() is True
    assert status.consume_planned_stop_marker_for_self() is True


@pytest.mark.parametrize("installed_service", [None, "systemd", "launchd", "windows"])
def test_guarded_standalone_restart_accepts_fingerprint_drift(guarded_restart, monkeypatch, installed_service):
    case = guarded_restart
    monkeypatch.setattr(case.gw, "_installed_service_kind", lambda: installed_service)
    with pytest.raises(SystemExit) as exited:
        case.gw._cmd_restart(case.args)
    assert exited.value.code == 0
    marker, wait, spawn = case.calls
    assert marker["target_start_time"] == 1001
    assert marker["strict_start_time"] is True
    assert wait == "wait"
    action, command = spawn
    assert action == "spawn"
    assert command[-4:] == ["gateway", "run", "--quiet", "--no-supervise"]
    assert "--force" not in command
    assert "--replace" not in command


@pytest.mark.parametrize("raises", [False, True])
def test_guarded_restart_marker_failure_skips_wait(guarded_restart, monkeypatch, capsys, raises):
    from gateway import status

    def fail_write(*args):
        if raises:
            raise OSError("marker unavailable")
        return False

    monkeypatch.setattr(status, "_write_marker", fail_write)
    with pytest.raises(SystemExit) as exited:
        guarded_restart.gw._cmd_restart(guarded_restart.args)
    assert exited.value.code == 1
    assert not guarded_restart.calls
    assert "Could not write the guarded stop marker" in capsys.readouterr().err


@pytest.mark.platforms("linux", "macos")
def test_guarded_supervised_timeout_is_pending(guarded_restart, monkeypatch, capsys):
    import signal

    from gateway import status

    case = guarded_restart
    case.payload["supervisor"] = "launchd"
    readings = iter([1001, 1001, 1002])
    monkeypatch.setattr(status, "get_process_start_time", lambda pid: next(readings))
    monkeypatch.delattr(case.gw.os, "pidfd_open", raising=False)
    monkeypatch.setattr(case.gw.os, "kill", lambda pid, sig: case.calls.append((sig, pid)))
    monkeypatch.setattr(case.gw, "_wait_for_pid_exit", lambda *a: False)
    with pytest.raises(SystemExit) as exited:
        case.gw._cmd_restart(case.args)
    assert exited.value.code == 1
    assert case.calls == [(signal.SIGUSR1, 42001)]
    assert "restart pending" in capsys.readouterr().err


@pytest.mark.parametrize("manager", ["s6", "systemd", pytest.param("launchd", marks=pytest.mark.platforms("macos"))])
def test_guarded_restart_refuses_misreported_service_owner(guarded_restart, monkeypatch, capsys, manager):
    from hermes_cli import main_dashboard

    case = guarded_restart
    if manager == "s6":
        monkeypatch.setattr(case.gw, "_running_under_s6", lambda: True)
    elif manager == "launchd":
        monkeypatch.setattr(case.gw, "_launchctl_supervised_pid", lambda label, **kwargs: case.payload["pid"])
    else:
        monkeypatch.setattr(main_dashboard, "_pid_unified_cgroup_entries",
                            lambda pid: iter(("/system.slice/hermes-gateway.service",)))
        monkeypatch.setattr(main_dashboard, "_run_probe",
                            lambda *a, **k: SimpleNamespace(returncode=0, stdout=str(case.payload["pid"])))
    with pytest.raises(SystemExit) as exited:
        case.gw._cmd_restart(case.args)
    assert exited.value.code == 8
    assert capsys.readouterr().out == "owner_changed\n"
    assert not case.calls


@pytest.mark.platforms("macos")
@pytest.mark.parametrize(("returncode", "stderr", "exit_code"), [
    (None, "", 8),
    (5, "Input/output error", 8),
    (1, "Could not find service \"ai.hermes.gateway\" in domain for user gui: 501", 0),
])
def test_guarded_restart_launchd_probe(guarded_restart, monkeypatch, capsys, returncode, stderr, exit_code):
    from hermes_cli import gateway_launchd

    case = guarded_restart
    command = ["launchctl", "list", case.gw.get_launchd_label()]
    monkeypatch.setattr(case.gw, "_launchctl_supervised_pid", gateway_launchd._launchctl_supervised_pid)
    probe = Mock(
        side_effect=subprocess.TimeoutExpired(command, 10) if returncode is None else None,
        return_value=subprocess.CompletedProcess(command, returncode, "", stderr),
    )
    monkeypatch.setattr(gateway_launchd.subprocess, "run", probe)

    with pytest.raises(SystemExit) as exited:
        case.gw._cmd_restart(case.args)

    assert exited.value.code == exit_code
    assert probe.call_args.args == (command,)
    if exit_code == 8:
        assert capsys.readouterr().out == "owner_changed\n"
        assert not case.calls
    else:
        assert case.calls[0]["target_pid"] == case.payload["pid"]


@pytest.mark.parametrize(("returncode", "stderr", "exit_code"), [
    (None, "", 8),
    (1, "Failed to get properties: Access denied", 8),
    (1, "System has not been booted with systemd as init system (PID 1). Can't operate.", 0),
])
def test_guarded_restart_systemd_probe(guarded_restart, monkeypatch, capsys, returncode, stderr, exit_code):
    from hermes_cli import main_dashboard

    case = guarded_restart
    unit = "hermes-gateway.service"
    command = ["systemctl", "show", unit, "--property=MainPID", "--value"]
    monkeypatch.setattr(main_dashboard, "_pid_unified_cgroup_entries",
                        lambda pid: iter((f"/system.slice/{unit}",)))
    probe = Mock(
        side_effect=subprocess.TimeoutExpired(command, 10) if returncode is None else None,
        return_value=subprocess.CompletedProcess(command, returncode, "", stderr),
    )
    monkeypatch.setattr(main_dashboard, "_run_probe", probe)

    with pytest.raises(SystemExit) as exited:
        case.gw._cmd_restart(case.args)

    assert exited.value.code == exit_code
    probe.assert_called_once_with(command, timeout=10)
    if exit_code == 8:
        assert capsys.readouterr().out == "owner_changed\n"
        assert not case.calls
    else:
        assert case.calls[0]["target_pid"] == case.payload["pid"]
