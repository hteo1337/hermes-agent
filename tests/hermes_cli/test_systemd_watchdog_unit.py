"""Generated service behavior for the opt-in systemd watchdog."""

from __future__ import annotations

import pytest

from gateway.config import GatewayConfig
from hermes_cli import gateway as gateway_cli




def test_positive_watchdog_config_generates_notify_unit(monkeypatch):
    monkeypatch.setattr(
        gateway_cli,
        "load_gateway_config",
        lambda: GatewayConfig.from_dict({"systemd_watchdog_seconds": 120}),
        raising=False,
    )

    unit = gateway_cli.generate_systemd_unit(system=False)

    assert "Type=notify" in unit
    assert "NotifyAccess=main" in unit
    assert "WatchdogSec=120s" in unit






def test_system_unit_reads_watchdog_from_target_home(tmp_path, monkeypatch):
    caller_home = tmp_path / "caller"
    target_home = tmp_path / "target"
    caller_home.mkdir()
    target_home.mkdir()
    (caller_home / "config.yaml").write_text(
        "gateway:\n  systemd_watchdog_seconds: 0\n",
        encoding="utf-8",
    )
    (target_home / "config.yaml").write_text(
        "gateway:\n  systemd_watchdog_seconds: 75\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HERMES_HOME", str(caller_home))
    monkeypatch.setattr(
        gateway_cli,
        "_system_service_identity",
        lambda _user: ("service", "service", str(tmp_path / "account"), 1001),
    )
    monkeypatch.setattr(
        gateway_cli,
        "_hermes_home_for_target_user",
        lambda _home: str(target_home),
    )

    unit = gateway_cli.generate_systemd_unit(system=True, run_as_user="service")

    assert "Type=notify" in unit
    assert "WatchdogSec=75s" in unit




@pytest.mark.parametrize(("ceiling", "expected"), [(17, 1260), (1500, 1560)])
def test_start_timeout_covers_provisional_and_configured_bounds(tmp_path, monkeypatch, ceiling, expected):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / ".env").write_text(f"TEST_GATEWAY_CEILING={ceiling}\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "gateway:\n  startup_hard_timeout_seconds: '${TEST_GATEWAY_CEILING}'\n",
        encoding="utf-8",
    )
    for watchdog_seconds, unit_type in ((0, "simple"), (120, "notify")):
        monkeypatch.setattr(gateway_cli, "_systemd_watchdog_seconds", lambda _: watchdog_seconds)
        unit = gateway_cli.generate_systemd_unit()
        assert f"Type={unit_type}\nTimeoutStartSec={expected}s\n" in unit
