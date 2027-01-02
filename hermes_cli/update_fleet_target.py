"""Resolve a fleet update against one configured Git remote and branch."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import posixpath
import subprocess
import sys
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from hermes_cli._early_recovery import is_object_id


@dataclass(frozen=True)
class FleetTarget:
    remote: str
    branch: str
    partial_clone: bool

    @property
    def label(self) -> str:
        return f"{self.remote}/{self.branch}"

    @property
    def ref(self) -> str:
        return f"refs/heads/{self.branch}"

    def fetch_args(self, *, shallow: bool) -> list[str]:
        history = ["--unshallow"] if shallow else []
        objects = ["--refetch", "--no-filter"] if self.partial_clone else []
        return [
            "fetch", "--no-tags", "--no-prune", "--no-prune-tags",
            "--no-recurse-submodules", "--no-write-fetch-head", "--refmap=",
            *history, *objects, "--", self.remote, f"+{self.ref}:{FLEET_FETCH_REF}",
        ]


FLEET_FETCH_REF = "refs/hermes-update/fleet-target"


def _configured_name(updates: dict, key: str) -> str:
    value = updates.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"--fleet requires updates.{key} to be set.")
    return value.strip()


def _github_repository(url: str) -> tuple[str, str] | None:
    url = url.strip()
    if "://" not in url:
        endpoint, separator, path = url.partition(":")
        if not separator:
            return None
        url = f"ssh://{endpoint}/{path}"
    parsed = urlsplit(url)
    host = (parsed.hostname or "").rstrip(".")
    if host != "github.com" and not host.endswith(".github.com"):
        return None
    path = posixpath.normpath("/" + unquote(parsed.path).lstrip("/"))
    parts = path.strip("/").casefold().removesuffix(".git").split("/")
    if len(parts) == 2 and all(parts):
        return parts[0], parts[1]
    return None


def _remote_destination(url: str, root: Path) -> tuple[str, str]:
    if url.startswith("file://"):
        # Git's local file transport uses the path and ignores the authority.
        path = url2pathname(urlsplit(url).path)
    else:
        prefix, colon, _ = url.partition(":")
        if colon and "/" not in prefix and not os.path.isabs(url):
            return "url", url.rstrip("/")
        path = url
    return "path", os.path.normcase(os.path.realpath(root / path))


def _refuse_upstream_remote(git, root: Path, remote: str, remotes: list[str]) -> None:
    from hermes_cli.update_cmd import _git_run
    from hermes_cli.update_cmd_git import OFFICIAL_REPO_URL

    def effective_url(name: str) -> str:
        result = _git_run(git, ["ls-remote", "--get-url", "--", name], root)
        if result.returncode or not result.stdout.strip():
            raise ValueError(f"Could not resolve the fetch URL for Git remote {name!r}.")
        return result.stdout.strip()

    upstream = _github_repository(OFFICIAL_REPO_URL)
    candidate = effective_url(remote)
    destination = _remote_destination(candidate, root)

    def is_upstream(name: str) -> bool:
        raw = _git_run(git, ["config", "--get-all", f"remote.{name}.url"], root)
        if raw.returncode not in (0, 1):
            raise ValueError(f"Could not read the configured URLs for Git remote {name!r}.")
        return any(_github_repository(url) == upstream for url in raw.stdout.splitlines())

    if (_github_repository(candidate) == upstream or is_upstream(remote)
            or any(name != remote and is_upstream(name)
                   and _remote_destination(effective_url(name), root) == destination for name in remotes)):
        raise ValueError(f"updates.deploy_remote {remote!r} resolves to the official upstream repository.")


def _checkout_problem(git, root: Path) -> str | None:
    from hermes_cli._early_recovery import ZIP_SWAP_JOURNAL, interrupted_pull_marker
    from hermes_cli._subprocess_compat import windows_hide_flags
    from hermes_cli.update_custody import run_git

    def read(*args: str) -> str | None:
        try:
            result = run_git([*git, "--no-optional-locks", "-c", "core.fsmonitor=false"], args,
                             cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.DEVNULL, timeout=120, creationflags=windows_hide_flags(),
                             env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout if result.returncode == 0 else None

    if interrupted_pull_marker(root).is_file() or (root / ZIP_SWAP_JOURNAL).is_file():
        return "An interrupted update needs recovery. Relaunch Hermes before applying a fleet update."
    index = read("ls-files", "-v", "-z")
    if index is None:
        return "Could not verify the fleet checkout index."
    if any(entry and (entry[0] == "S" or entry[0].islower()) for entry in index.split("\0")):
        return "Fleet checkout entries must not use assume-unchanged or skip-worktree."
    status = read("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=none")
    if status is None:
        return "Could not verify that tracked files are clean."
    if status:
        return "The checkout has tracked changes. Commit or set them aside before deploying."
    return None


def read_update_settings() -> dict:
    """The ``updates`` mapping of the Hermes root config: every profile shares one checkout, so one policy."""
    from ruamel.yaml.error import YAMLError

    from hermes_cli.config_effective import load_user_config_effective
    from hermes_cli.update_channel import channel_config_path

    try:
        updates = load_user_config_effective(channel_config_path(), fail_closed=True, backup=False).get("updates")
    except (OSError, TypeError, ValueError, YAMLError) as exc:
        raise ValueError("Could not read update settings from config.yaml.") from exc
    if updates is not None and not isinstance(updates, dict):
        raise ValueError("The updates config must be a mapping.")
    return updates or {}


def _fleet_git(root: Path) -> list[str]:
    """Resolve Git as the ordinary updater does, and refuse a checkout Git resolves elsewhere."""
    from hermes_cli._subprocess_compat import expose_pm_git
    from hermes_cli.update_cmd import _base_git_cmd, _locate_real_git, _map_ssl_cert_file_for_git
    from hermes_cli.update_cmd_git import _enclosing_repo_of_checkout, _git_is_trampoline

    try:
        expose_pm_git(root)
    except Exception as exc:  # pm.ensure raises installer-specific errors
        raise ValueError(f"Could not provide Git for the fleet update: {exc}") from exc
    git = _base_git_cmd()
    if sys.platform == "win32" and _git_is_trampoline(git):
        # Fleet mode deploys an exact commit, so it has no ZIP fallback to offer.
        if (real_git := _locate_real_git()) is None:
            raise ValueError("Git on PATH is a broken Git-for-Windows trampoline and no real git was found; "
                             "install Git for Windows, then re-run the fleet update.")
        print(f"⚠ Detected a broken git trampoline; switching to real git at {real_git}")
        git = [str(real_git), *git[1:]]
    _map_ssl_cert_file_for_git(git)
    if enclosing := _enclosing_repo_of_checkout(git, root):
        raise ValueError(f"Git resolves this checkout to the enclosing repository {enclosing}; refusing the fleet update.")
    return git


def load_fleet_target(args, root: Path) -> FleetTarget:
    from hermes_cli.update_cmd import _git_run

    for option in ("branch", "channel", "set_channel", "install_id", "list_venv_holders"):
        value = getattr(args, option, None)
        if value is not None and value is not False:
            raise ValueError(f"--fleet cannot be combined with --{option.replace('_', '-')}.")
    updates = read_update_settings()
    remote = _configured_name(updates, "deploy_remote")
    branch = _configured_name(updates, "pinned_branch")
    if not (root / ".git").exists():
        raise ValueError("--fleet requires a Git checkout.")

    git = _fleet_git(root)
    if _git_run(git, ["check-ref-format", f"refs/heads/{branch}"], root).returncode:
        raise ValueError("updates.pinned_branch must name a valid Git branch.")
    remotes = _git_run(git, ["remote"], root, check=True).stdout.splitlines()
    if remote not in remotes or not _git_run(
        git, ["config", "--get", f"remote.{remote}.url"], root,
    ).stdout.strip():
        raise ValueError(f"updates.deploy_remote {remote!r} must name a configured Git remote with a URL.")

    _refuse_upstream_remote(git, root, remote, remotes)
    promisor = _git_run(
        git, ["config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$"], root,
    )
    if promisor.returncode not in (0, 1):
        raise ValueError("Could not verify the checkout's partial-clone configuration.")
    partial_clone = promisor.returncode == 0
    if partial_clone and _git_run([*git, "--no-lazy-fetch"], ["version"], root).returncode:
        raise ValueError("--fleet needs Git with --no-lazy-fetch support for partial clones.")
    return FleetTarget(remote, branch, partial_clone)


def _refuse_path_collisions(git, root: Path, pre: str, target: str) -> None:
    from stat import S_ISDIR

    from hermes_cli.update_cmd import _git_run

    def changed(kind: str) -> list[str]:
        out = _git_run(git, ["diff", "--name-only", "-z", "--no-renames",
                             f"--diff-filter={kind}", pre, target], root, check=True).stdout
        return [name for name in out.split("\0") if name]

    removed = set(changed("D"))  # tracked and verified clean, so the checkout itself clears them
    for added in changed("A"):
        path = PurePosixPath(added)
        for entry in (*reversed(path.parents[:-1]), path):
            try:
                mode = (root / entry).lstat().st_mode
            except FileNotFoundError:
                break
            if str(entry) in removed:
                break
            if entry == path or not S_ISDIR(mode):
                raise OSError(f"Fleet target would replace a pre-existing path at {str(entry)!r}. Move it aside first.")


def preview_fleet_target(target: FleetTarget, root: Path) -> None:
    from hermes_cli.update_cmd import _capture_head_sha, _git_run

    try:
        git = _fleet_git(root)
        result = _git_run(
            git, ["ls-remote", "--exit-code", "--heads", "--", target.remote, target.ref],
            root, network=True,
        )
        sha, _, ref = result.stdout.strip().partition("\t")
        if result.returncode or ref != target.ref or not is_object_id(sha):
            raise ValueError(f"Could not resolve fleet target {target.label}.")
        current = _capture_head_sha(git, root)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"✗ {exc}")
        raise SystemExit(1) from exc
    print(f"→ Fleet target: {target.label} @ {sha}")
    print("✓ Already up to date." if sha == current else "→ Fleet target differs from the current checkout.")


def pin_fleet_commit(fleet: FleetTarget, root: Path, *, force: bool) -> str:
    """Fetch one branch and validate its exact commit before the ordinary update writes the tree."""
    from hermes_cli.update_cmd import _git_run

    try:
        git = _fleet_git(root)
    except ValueError as exc:
        raise OSError(str(exc)) from exc
    if fleet.partial_clone:
        git.append("--no-lazy-fetch")
        # Ordinary completion converts legacy treeless origin clones by fetching from origin.
        origin_filter = _git_run(git, ["config", "--get", "remote.origin.partialclonefilter"], root)
        if origin_filter.returncode not in (0, 1) or origin_filter.stdout.strip() == "tree:0":
            raise OSError("Fleet deploy requires a checkout that can finish without converting a legacy treeless origin clone.")
    if problem := _checkout_problem(git, root):
        raise OSError(problem)
    shallow = _git_run(git, ["rev-parse", "--is-shallow-repository"], root, check=True).stdout.strip() == "true"
    if _git_run(git, fleet.fetch_args(shallow=shallow), root, network=True).returncode:
        raise OSError(f"Could not fetch fleet target {fleet.label}.")
    pre, target = (
        _git_run(git, ["rev-parse", "--verify", f"{ref}^{{commit}}"], root).stdout.strip()
        for ref in ("HEAD", FLEET_FETCH_REF)
    )
    if not is_object_id(pre) or not is_object_id(target):
        raise OSError(f"Could not resolve fleet target {fleet.label} and the current HEAD.")
    ancestry = _git_run(git, ["merge-base", "--is-ancestor", pre, target], root)
    if ancestry.returncode == 1 and not force:
        raise OSError("Fleet target is not a descendant of HEAD. Re-run with --force to deploy it.")
    if ancestry.returncode not in (0, 1):
        raise OSError("Could not verify the fleet target's ancestry.")
    if _git_run(git, ["cat-file", "-e", f"{target}:hermes_cli/update_fleet_target.py"], root).returncode:
        raise OSError("The selected commit lacks fleet update support. Deploy it externally.")
    _refuse_path_collisions(git, root, pre, target)
    print(f"→ Fleet target: {fleet.label} @ {target}")
    return target


def select_update_target(args, root: Path) -> None:
    """Set the fleet target for ``--fleet``, or default ``--branch`` to ``updates.pinned_branch``.

    The ordinary updater only reads ``origin``, so a pin that lives on another remote is refused here."""
    try:
        if getattr(args, "fleet", False):
            args._fleet_target = load_fleet_target(args, root)
            return
        if getattr(args, "branch", None) or getattr(args, "channel", None):
            return
        updates = read_update_settings()
        pinned, remote = ((updates.get(key) or "") for key in ("pinned_branch", "deploy_remote"))
        if not isinstance(pinned, str) or not pinned.strip():
            return
        if str(remote).strip() not in ("", "origin") and not updates.get("managed_externally"):
            raise ValueError(f"This host deploys {pinned.strip()} from remote '{remote}'. Run `hermes update --fleet`.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"✗ {exc}")
        sys.exit(2)
    args.branch = pinned.strip()
    print(f"→ Using pinned branch {args.branch} (updates.pinned_branch)")
