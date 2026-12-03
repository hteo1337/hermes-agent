"""Owner bootstrap resolution from scoped config, dotenv, and managed policy."""

import pytest

@pytest.fixture
def resolve_startup_hard_timeout():
    from hermes_cli.gateway_startup_deadline import resolve_startup_hard_timeout

    return resolve_startup_hard_timeout


def test_explicit_config_uses_profile_dotenv_and_managed_policy(tmp_path, monkeypatch, resolve_startup_hard_timeout):
    home = tmp_path / "profile"
    home.mkdir()
    managed = tmp_path / "managed"
    managed.mkdir()
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(managed))
    monkeypatch.setenv("STARTUP_CAP", "80")
    (home / ".env").write_text("STARTUP_CAP=12.25\n", encoding="utf-8")
    (home / "config.yaml").write_text("gateway: {startup_hard_timeout_seconds: 30}\n", encoding="utf-8")
    explicit = tmp_path / "alternate.yaml"
    explicit.write_text("gateway: {startup_hard_timeout_seconds: '${STARTUP_CAP}'}\n", encoding="utf-8")
    assert resolve_startup_hard_timeout(home) == 30
    assert resolve_startup_hard_timeout(home, explicit) == 12.25
    (managed / ".env").write_text("MANAGED_CAP=18\n", encoding="utf-8")
    (managed / "config.yaml").write_text(
        "gateway: {startup_hard_timeout_seconds: '${env:MANAGED_CAP}'}\n",
        encoding="utf-8",
    )
    assert resolve_startup_hard_timeout(home, explicit) == 18


@pytest.mark.parametrize("value", ["false", ".inf", "0", "2147483648", "'42'"])
def test_non_timer_values_are_rejected(tmp_path, value, resolve_startup_hard_timeout):
    (tmp_path / "config.yaml").write_text(
        f"gateway: {{startup_hard_timeout_seconds: {value}}}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="positive, finite"):
        resolve_startup_hard_timeout(tmp_path)


def test_duplicate_deadline_keys_are_a_parse_failure(tmp_path, resolve_startup_hard_timeout):
    from hermes_yaml import YAMLError

    (tmp_path / "config.yaml").write_text(
        "gateway:\n  startup_hard_timeout_seconds: 4\n  startup_hard_timeout_seconds: 5\n",
        encoding="utf-8",
    )
    with pytest.raises(YAMLError):
        resolve_startup_hard_timeout(tmp_path)


def test_dotenv_no_supervise_decision_stays_frozen(tmp_path, monkeypatch):
    from hermes_cli import gateway_startup_deadline, service_manager

    monkeypatch.setattr(gateway_startup_deadline, "_s6_redirect", None)
    monkeypatch.setattr(service_manager, "_s6_running", lambda: True)
    dotenv = tmp_path / ".env"
    dotenv.write_text("HERMES_GATEWAY_NO_SUPERVISE=1\n", encoding="utf-8")
    assert gateway_startup_deadline.classify_s6(["gateway"], tmp_path) is False
    dotenv.unlink()
    assert gateway_startup_deadline.classify_s6(["gateway"], tmp_path) is False
