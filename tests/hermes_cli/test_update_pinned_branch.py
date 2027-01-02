"""updates.pinned_branch defaults `hermes update --branch` (TH1-3200)."""

from types import SimpleNamespace

import pytest

from hermes_cli import config
from hermes_cli.update_fleet_target import select_update_target
from hermes_constants import get_hermes_home


def resolve(**target):
    args = SimpleNamespace(**{"branch": None, "channel": None, **target})
    select_update_target(args, get_hermes_home())
    return args.branch


def test_pinned_branch_defaults_branch_only_without_explicit_target():
    config.save_config({"updates": {"pinned_branch": " base/v0.23.4 "}})
    assert resolve() == "base/v0.23.4"
    assert resolve(branch="main") == "main"
    assert resolve(channel="stable") is None
    config.save_config({"updates": {"pinned_branch": ""}})
    assert resolve() is None


def test_named_profile_uses_the_root_pin(monkeypatch):
    config.save_config({"updates": {"pinned_branch": "base/v1"}})
    profile = get_hermes_home() / "profiles" / "work"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("updates:\n  pinned_branch: main\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(profile))
    assert resolve() == "base/v1"


def test_pin_on_another_remote_needs_a_fleet_update(capsys):
    config.save_config({"updates": {"pinned_branch": "base/v1", "deploy_remote": "fork"}})
    with pytest.raises(SystemExit) as exc:
        resolve()
    assert exc.value.code == 2 and "hermes update --fleet" in capsys.readouterr().out
