"""updates.pinned_branch defaults `hermes update --branch` (TH1-3200)."""

from types import SimpleNamespace

from hermes_cli import config
from hermes_cli.main import _apply_pinned_branch


def test_pinned_branch_defaults_branch_only_without_explicit_target(monkeypatch):
    monkeypatch.setattr(config, "load_config", lambda: {"updates": {"pinned_branch": " base/v0.23.4 "}})

    bare = SimpleNamespace(branch=None, channel=None)
    _apply_pinned_branch(bare)
    assert bare.branch == "base/v0.23.4"

    explicit = SimpleNamespace(branch="main", channel=None)
    _apply_pinned_branch(explicit)
    assert explicit.branch == "main"

    channel = SimpleNamespace(branch=None, channel="stable")
    _apply_pinned_branch(channel)
    assert channel.branch is None

    monkeypatch.setattr(config, "load_config", lambda: {"updates": {"pinned_branch": ""}})
    empty = SimpleNamespace(branch=None, channel=None)
    _apply_pinned_branch(empty)
    assert empty.branch is None
