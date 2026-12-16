"""CLI fleet selection uses the configured fork and the ordinary update pipeline."""

import argparse
import subprocess
from types import SimpleNamespace

import pytest

from hermes_cli import config, main, update_cmd
from hermes_cli.subcommands.update import build_update_parser
from hermes_cli.update_inventory import UpdatePlan


def git(root, *args):
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(root, message):
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=Fleet",
        "-c",
        "user.email=fleet@example.invalid",
        "commit",
        "-qm",
        message,
    )
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "git-config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    origin, fork, checkout = (
        tmp_path / name for name in ("origin", "fork", "checkout")
    )
    origin.mkdir()
    git(origin, "init", "-qb", "main")
    module = "hermes_cli/update_fleet_target.py"
    (origin / module).parent.mkdir()
    (origin / module).write_text("# fleet support\n", encoding="utf-8")
    base = commit(origin, "base")
    git(tmp_path, "clone", "-q", str(origin), str(fork))
    git(tmp_path, "clone", "-q", str(origin), str(checkout))
    git(checkout, "checkout", "--detach", base)
    git(checkout, "remote", "add", "fork", str(fork))
    for repo, content in ((origin, "upstream"), (fork, "fleet")):
        (repo / "content.txt").write_text(content, encoding="utf-8")
        commit(repo, content)
    target = git(fork, "rev-parse", "HEAD")
    settings = dict(
        managed_externally="manual deployment",
        deploy_remote="fork",
        pinned_branch="main",
    )
    config.save_config({"updates": settings})

    monkeypatch.setattr(main, "PROJECT_ROOT", checkout)
    monkeypatch.setattr(
        "hermes_cli.update_owning_install.retarget_to_owning_install", lambda *_: None
    )
    monkeypatch.setattr(main, "_install_hangup_protection", lambda **_: None)
    monkeypatch.setattr(main, "_finalize_update_output", lambda *_: None)
    monkeypatch.setattr(main, "_resume_windows_gateways_after_update", lambda *_: None)
    monkeypatch.setattr(update_cmd, "_pause_gateways_for_update", lambda *_: None)
    monkeypatch.setattr(main, "_installed_desktop_apps", list)
    monkeypatch.setattr(
        "hermes_cli.update_inventory.collect_runtime_inventory", UpdatePlan
    )
    monkeypatch.setattr(main, "_run_pre_update_backup", lambda *_: "fleet-snapshot")
    requests = []

    def complete(request):
        requests.append(request)
        return {"exit_code": 0, "receipt": None}

    monkeypatch.setattr(update_cmd, "run_completion", complete)
    trace = tmp_path / "git.trace"
    monkeypatch.setenv("GIT_TRACE", str(trace))
    parser = argparse.ArgumentParser(prog="hermes")
    build_update_parser(parser.add_subparsers(), cmd_update=main.cmd_update)

    def invoke(*args):
        parsed = parser.parse_args(["update", *args])
        parsed.func(parsed)

    return SimpleNamespace(
        origin=origin,
        fork=fork,
        root=checkout,
        module=module,
        base=base,
        target=target,
        invoke=invoke,
        trace=trace,
        requests=requests,
        settings=settings,
    )


def test_fleet_previews_read_only_and_applies_pinned_fork(fleet, capsys, monkeypatch):
    monkeypatch.setattr(
        main,
        "_sync_with_upstream_if_needed",
        lambda *_, **__: pytest.fail("fleet deploy reached upstream sync"),
    )
    refs = git(fleet.root, "show-ref")
    index = (fleet.root / ".git/index").read_bytes()
    for flag in ("--plan", "--check"):
        fleet.invoke("--fleet", flag)
        assert f"fork/main @ {fleet.target}" in capsys.readouterr().out
        assert git(fleet.root, "rev-parse", "HEAD") == fleet.base
        assert git(fleet.root, "show-ref") == refs
        assert (fleet.root / ".git/index").read_bytes() == index
        assert not fleet.requests

    fleet.invoke("--fleet", "--yes")
    out = capsys.readouterr().out
    assert (
        "Deploying fleet target fork/main from remote 'fork'" in out
        and "Updating from fork" not in out
    )
    assert git(fleet.root, "rev-parse", "HEAD") == fleet.target
    assert git(fleet.root, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    assert git(fleet.root, "rev-parse", "origin/main") == fleet.base
    assert fleet.requests[0]["expected_sha"] == fleet.target
    assert fleet.requests[0]["snapshot_id"] == "fleet-snapshot"
    assert "fleet" not in fleet.requests[0]
    trace = fleet.trace.read_text(encoding="utf-8").splitlines()
    fetches = [line for line in trace if "built-in: git fetch " in line]
    assert len(fetches) == 1 and " fork +refs/heads/main:" in fetches[0]
    assert not any("built-in: git push " in line for line in trace)


@pytest.mark.parametrize(
    "args", [(), ("--branch", "main"), ("--channel", "main"), ("--check",)]
)
def test_managed_update_still_refuses(fleet, args, capsys):
    with pytest.raises(SystemExit) as exc:
        fleet.invoke(*args)

    assert exc.value.code == 2
    assert "manual deployment" in capsys.readouterr().out
    assert not fleet.requests


@pytest.mark.parametrize("key", ["deploy_remote", "pinned_branch"])
def test_fleet_requires_both_config_keys(fleet, key, capsys):
    config.save_config(
        {"updates": {k: v for k, v in fleet.settings.items() if k != key}}
    )
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--check")

    assert exc.value.code == 2
    assert f"updates.{key}" in capsys.readouterr().out
    assert git(fleet.root, "rev-parse", "HEAD") == fleet.base


def test_fleet_refuses_alias_of_upstream(fleet, capsys):
    upstream = "ssh://git@ssh.github.com:443/NousResearch/hermes-agent.git"
    git(fleet.root, "remote", "add", "upstream-mirror", upstream)
    git(fleet.root, "config", f"url.{fleet.fork.as_uri()}.insteadOf", upstream)
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--check")

    assert exc.value.code == 2
    assert "official upstream" in capsys.readouterr().out


@pytest.mark.parametrize("flag", [None, "--assume-unchanged", "--skip-worktree"])
def test_fleet_refuses_tracked_changes_before_fetch(fleet, flag, capsys):
    if flag:
        git(fleet.root, "update-index", flag, fleet.module)
    path = fleet.root / fleet.module
    path.write_text("# local edit\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--yes")

    assert exc.value.code == 1
    assert (
        "assume-unchanged or skip-worktree" if flag else "tracked changes"
    ) in capsys.readouterr().out
    assert "built-in: git fetch " not in fleet.trace.read_text(encoding="utf-8")
    assert path.read_text(encoding="utf-8") == "# local edit\n"


@pytest.mark.parametrize("ignored", [False, True])
def test_fleet_refuses_files_at_added_paths(fleet, ignored, capsys):
    path = fleet.root / "content.txt"
    path.write_text("local", encoding="utf-8")
    if ignored:
        (fleet.root / ".git/info/exclude").write_text("content.txt\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--yes")

    assert exc.value.code == 1
    assert "pre-existing path" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == "local"
    assert git(fleet.root, "rev-parse", "HEAD") == fleet.base


def test_fleet_divergence_requires_force(fleet, capsys):
    git(fleet.root, "fetch", "origin", "main")
    git(fleet.root, "checkout", "--detach", "FETCH_HEAD")
    before = git(fleet.root, "rev-parse", "HEAD")
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--yes")

    assert exc.value.code == 1
    assert "Re-run with --force" in capsys.readouterr().out
    assert git(fleet.root, "rev-parse", "HEAD") == before
    fleet.invoke("--fleet", "--yes", "--force")
    assert git(fleet.root, "rev-parse", "HEAD") == fleet.target


def test_fleet_refuses_target_without_fork_module(fleet, capsys):
    (fleet.fork / fleet.module).unlink()
    commit(fleet.fork, "no fleet support")
    with pytest.raises(SystemExit) as exc:
        fleet.invoke("--fleet", "--yes", "--force")

    assert exc.value.code == 1
    assert "lacks fleet update support" in capsys.readouterr().out
    assert git(fleet.root, "rev-parse", "HEAD") == fleet.base


def test_fleet_refuses_damaged_checkout_inside_another_repo(
    fleet, tmp_path, monkeypatch, capsys
):
    outer = tmp_path / "outer"
    outer.mkdir()
    git(outer, "init", "-qb", "main")
    git(outer, "remote", "add", "fork", str(fleet.fork))
    nested = outer / "hermes"
    (nested / ".git").mkdir(parents=True)
    monkeypatch.setattr(main, "PROJECT_ROOT", nested)
    for args in (("--fleet", "--plan"), ("--fleet", "--yes")):
        with pytest.raises(SystemExit) as exc:
            fleet.invoke(*args)
        assert exc.value.code == 2
        assert "enclosing repository" in capsys.readouterr().out
    assert (
        "refs/hermes-update"
        not in subprocess.run(
            ["git", "show-ref"], cwd=outer, capture_output=True, text=True
        ).stdout
    )


def test_root_guard_accepts_trailing_space_and_case_alias(tmp_path):
    from hermes_cli.update_cmd_git import _enclosing_repo_of_checkout

    root = tmp_path / "Checkout "
    root.mkdir()
    git(root, "init", "-q")
    assert _enclosing_repo_of_checkout(["git"], root) is None
    alias = tmp_path / "cHECKOUT "
    if alias.exists():  # case-insensitive filesystem (macOS, Windows)
        assert _enclosing_repo_of_checkout(["git"], alias) is None
    outer = tmp_path / "outer \n"  # Git prints this root followed by its own LF
    nested = outer / "hermes"
    (nested / ".git").mkdir(parents=True)
    git(outer, "init", "-q")
    assert _enclosing_repo_of_checkout(["git"], nested) == str(outer.resolve())
