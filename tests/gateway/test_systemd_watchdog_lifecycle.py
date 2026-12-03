"""Gateway lifecycle contract for the opt-in systemd watchdog."""

from __future__ import annotations



from gateway.config import GatewayConfig
from gateway.run import GatewayRunner


class _FakeWatchdog:
    instances: list[_FakeWatchdog] = []

    def __init__(self, *, config_enabled: bool = True):
        self.config_enabled = config_enabled
        self.calls: list[str] = []
        self.__class__.instances.append(self)

    def start(self) -> bool:
        self.calls.append("start")
        return self.config_enabled

    async def stop(self) -> None:
        self.calls.append("stop")


def _bare_runner(*, seconds: int, running: bool = True) -> GatewayRunner:
    runner = object.__new__(GatewayRunner)
    runner.config = GatewayConfig(systemd_watchdog_seconds=seconds)
    runner._running = running
    runner._systemd_watchdog = None
    return runner


def test_runner_starts_watchdog_only_after_running(monkeypatch):
    _FakeWatchdog.instances.clear()
    monkeypatch.setattr("gateway.systemd_notify.SystemdWatchdog", _FakeWatchdog)
    runner = _bare_runner(seconds=120, running=True)

    assert runner._start_systemd_watchdog() is True

    watchdog = _FakeWatchdog.instances[-1]
    assert watchdog.config_enabled is True
    assert watchdog.calls == ["start"]




def test_required_ready_notification_retries_before_returning(monkeypatch):
    from gateway import systemd_notify

    monkeypatch.setenv("NOTIFY_SOCKET", "/test/notify")
    messages = []
    replies = iter((False, True))

    def notify(message):
        messages.append(message.splitlines()[0])
        return next(replies)

    monkeypatch.setattr(systemd_notify, "notify", notify)
    systemd_notify.require_ready_notification()
    assert messages == ["READY=1", "READY=1"]


def test_required_ready_notification_exits_after_three_failures(monkeypatch):
    import pytest
    from gateway import systemd_notify

    monkeypatch.setenv("NOTIFY_SOCKET", "/test/notify")
    messages = []
    monkeypatch.setattr(systemd_notify, "notify", lambda message: messages.append(message) or False)

    def fake_exit(status):
        raise SystemExit(status)

    monkeypatch.setattr(systemd_notify.os, "_exit", fake_exit)
    with pytest.raises(SystemExit) as exc_info:
        systemd_notify.require_ready_notification()
    assert exc_info.value.code == 75
    assert len(messages) == 3
