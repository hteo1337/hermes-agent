"""Attaching to a READY owner leaves its service definition untouched."""
import pytest

from tests.hermes_cli import test_gateway_windows_dead_launcher as dead_launcher
from tests.hermes_cli.test_gateway_windows_dead_launcher import _interpreter

store_update = dead_launcher.store_update  # the Store-update fixture, on a default and a custom home


@pytest.mark.platforms("windows")
def test_ensure_leaves_a_ready_owners_launcher_unchanged(store_update, monkeypatch):
    from hermes_cli import gateway_runtime as runtime

    profile = store_update.home / "profiles" / "work"
    profile.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    endpoint = runtime.GatewayEndpoint(profile_id=str(profile), instance_id="running", authority_epoch=1,
                                       runtime_protocol=1, api_origin="http://127.0.0.1:9999", supervisor="windows",
                                       capabilities=frozenset(), control_home=str(store_update.home))
    monkeypatch.setattr(runtime, "_update_fenced", lambda *_: False)
    monkeypatch.setattr(runtime, "_observe_replacing_stale", lambda *_: runtime.GatewayDiscovery("ready", endpoint=endpoint))

    assert runtime.ensure_gateway_runtime(profile, timeout=1).state == "ready"
    assert _interpreter(store_update.vbs) == str(store_update.old)
