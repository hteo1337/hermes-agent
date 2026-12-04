"""The standalone startup admission fence is process-wide and survives READY."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from hermes_cli import process_identity


@pytest.mark.platforms("posix")
def test_threads_share_guarded_admission_and_only_observed_legacy_spawns_register(monkeypatch, tmp_path):
    monkeypatch.setattr(process_identity, "_gateway_phase", "legacy")
    monkeypatch.setattr(process_identity, "_gateway_guarded_factory", None)
    monkeypatch.setattr(process_identity, "_gateway_protected_fds", None)
    guarded = SimpleNamespace(pid=7465)
    legacy = SimpleNamespace(pid=1234)
    admitted = []
    registrations = []

    def factory(argv, **kwargs):
        admitted.append((argv, kwargs))
        return guarded

    def legacy_spawn(argv, **kwargs):
        admitted.append((argv, kwargs))
        return legacy

    monkeypatch.setattr(process_identity, "_update_supervised_pgids",
                        lambda verb, pgids: registrations.append((verb, list(pgids))))
    monkeypatch.setattr(process_identity, "_register_child",
                        lambda pid, purpose: registrations.append((purpose, [pid])))

    process_identity.begin_gateway_startup()
    with pytest.raises(PermissionError, match="requires protected process admission"):
        subprocess.run([sys.executable, "-c", "pass"], timeout=2, check=True)
    with pytest.raises(PermissionError, match="bounded service observation"):
        process_identity.run_gateway_service_probe(["systemctl", "restart", "fixture"], timeout=2)
    monkeypatch.setattr(process_identity.subprocess, "Popen", legacy_spawn)
    with ThreadPoolExecutor(max_workers=1) as worker, (tmp_path / "reservation").open("w+b") as reservation:
        def direct_registration():
            process_identity.own_process_groups([guarded.pid])
            assert not process_identity.register_child(guarded.pid, "startup")

        with pytest.raises(RuntimeError, match="requires a classified owner"):
            worker.submit(process_identity.spawn_owned, ["payload"], purpose="test").result()
        process_identity.fence_gateway_owner_descriptors()
        process_identity.classify_gateway_startup(factory, protected_fds=lambda: (reservation.fileno(),))
        worker.submit(direct_registration).result()
        assert worker.submit(process_identity.spawn_owned, ["payload"], purpose="test").result() is guarded
        assert process_identity._spawn_supervisor() is None
        with pytest.raises(RuntimeError, match="in-place exec"):
            os.execv(os.fspath(tmp_path / "does-not-exist"), ["does-not-exist"])
        process_identity.finish_gateway_startup()
        worker.submit(direct_registration).result()
        with os.fdopen(os.dup(reservation.fileno()), "wb") as alias:
            with pytest.raises(RuntimeError, match="overlaps owner custody"):
                worker.submit(process_identity.spawn_owned, ["payload"], purpose="test", stdout=alias).result()
            with pytest.raises(RuntimeError, match="overlaps owner custody"):
                worker.submit(process_identity.spawn_owned, ["payload"], purpose="test",
                              pass_fds=(alias.fileno(),)).result()
        assert worker.submit(process_identity.spawn_owned, ["post-ready"], purpose="test").result() is legacy

    assert admitted == [(["payload"], {}), (["post-ready"], {"start_new_session": True})]
    assert registrations == [("register", [legacy.pid]), ("test", [legacy.pid])]


@pytest.mark.parametrize("active", [False, True])
def test_service_probe_accepts_explicit_check(monkeypatch, active):
    monkeypatch.setattr(process_identity, "gateway_startup_active", lambda: active)
    monkeypatch.setattr(process_identity, "_readonly_gateway_service_probe", lambda *_: True)
    monkeypatch.setattr(process_identity.Path, "is_file", lambda _path: True)

    def run(argv, *, check, **kwargs):
        return argv, check

    monkeypatch.setattr(process_identity.subprocess, "run", run)
    argv, check = process_identity.run_gateway_service_probe(["launchctl", "list"], timeout=1, check=False)

    assert argv[-1] == "list"
    assert check is False
