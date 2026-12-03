"""A delayed Desktop restart must leave the successor alone."""
from types import SimpleNamespace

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
