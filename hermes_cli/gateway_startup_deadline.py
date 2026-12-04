"""Read-only, profile-scoped configuration for the owner startup deadline."""

import math
import os
import re
import sys
from pathlib import Path

import hermes_startup_deadline as deadline

_KEY = "startup_hard_timeout_seconds"
_ENV_REF = re.compile(r"\$\{\s*(?:env:\s*)?([A-Za-z_][A-Za-z_0-9]*)\s*\}")
_s6_redirect = None  # (resolved home, decision)


def startup_environment(home):
    from hermes_cli.env_loader import _bootstrap_env

    return _bootstrap_env(home, Path(__file__).resolve().parents[1] / ".env")


def resolve_startup_hard_timeout(home, config_path=None, *, env=None):
    """Read the selected backend and overlay using a single launch env snapshot."""
    from hermes_cli.config_backend import BACKEND_ENV, _backend_for
    from hermes_cli.managed_scope import get_managed_dir
    from hermes_yaml import safe_load

    env = startup_environment(home) if env is None else env
    backend = _backend_for(env.get(BACKEND_ENV, "").strip().lower() or "file")
    try:
        if config_path is not None or backend.name == "file":
            path = Path(config_path) if config_path is not None else home / "config.yaml"
            with path.open(encoding="utf-8-sig") as stream:
                user = safe_load(stream)
        else:
            user = backend.read_user_doc(home)
    except FileNotFoundError:
        if config_path is not None:
            raise
        user = None
    managed = None
    if backend.honors_managed_config() and (managed_dir := get_managed_dir()) is not None:
        try:
            managed = safe_load((managed_dir / "config.yaml").read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            pass
    value = deadline.DEFAULT_SECONDS
    for layer in (user, managed):
        if isinstance(layer, dict) and isinstance(layer.get("gateway"), dict):
            value = layer["gateway"].get(_KEY, value)
    if isinstance(value, str) and (ref := _ENV_REF.fullmatch(value)):
        value = safe_load(env.get(ref[1], ""))
    if type(value) not in (int, float) or not 0 < value <= deadline.MAX_SECONDS or not math.isfinite(value):
        raise ValueError(f"gateway.{_KEY} must be a positive, finite number of seconds")
    return float(value)


def configure_direct_entry(config_path=None):
    """Select the same sticky profile for the standalone Python entry points."""
    deadline.arm()
    if not deadline.needs_configuration():
        return
    from hermes_cli.profiles import get_active_profile, resolve_profile_env
    from hermes_constants import get_default_hermes_root, get_process_hermes_home

    home = get_process_hermes_home()
    if home.parent.name != "profiles" and not any(
        os.environ.get(name) for name in ("HERMES_SUPERVISED_CHILD", "HERMES_GATEWAY_PROFILE_PIN")
    ):
        profile = get_active_profile(get_default_hermes_root())
        if profile != "default":
            try:
                os.environ["HERMES_HOME"] = resolve_profile_env(profile)
            except (FileNotFoundError, ValueError) as exc:
                print(f"Gateway startup profile failed: {exc}", file=sys.stderr, flush=True)
                raise SystemExit(78) from exc
    configure(config_path)


def configure(config_path=None, *, env=None):
    from hermes_constants import get_hermes_home
    deadline.arm()
    if not deadline.needs_configuration():
        return
    from hermes_yaml import YAMLError

    try:
        seconds = resolve_startup_hard_timeout(get_hermes_home(), config_path, env=env)
    except (OSError, YAMLError, ValueError) as exc:
        # Keep the fallback armed while delivering the fatal config verdict.
        print(f"Gateway startup configuration failed: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(78) from exc
    deadline.replace(seconds)


def classify_s6(argv, home, *, env=None):
    from hermes_cli._parser import gateway_run_no_supervise
    from hermes_cli.service_manager import _s6_running

    global _s6_redirect
    home = home.resolve()
    if _s6_redirect is None or _s6_redirect[0] != home:
        env = startup_environment(home) if env is None else env
        redirect = (
            not env.get("HERMES_S6_SUPERVISED_CHILD")
            and env.get("HERMES_GATEWAY_NO_SUPERVISE", "").lower() not in ("1", "true", "yes")
            and not gateway_run_no_supervise(argv)
            and _s6_running()
        )
        _s6_redirect = (home, redirect)
    return _s6_redirect[1]


def s6_redirect(home: Path) -> bool | None:
    if _s6_redirect is not None and _s6_redirect[0] == home.resolve():
        return _s6_redirect[1]
    return None


def prepare_run_startup_policy() -> bool:
    """Enter pre-reservation admission before run-side probes and workers."""
    from gateway.restart import is_supervised_gateway_launch
    from hermes_cli.process_identity import (
        begin_gateway_startup, classify_gateway_startup, gateway_startup_active,
    )

    standalone = (sys.platform in ("darwin", "linux")
                  and not os.environ.get("HERMES_DESKTOP_MANAGED")
                  and not is_supervised_gateway_launch())
    if not standalone or not deadline.startup_active():
        if gateway_startup_active():
            classify_gateway_startup()
        return False
    if not gateway_startup_active():
        begin_gateway_startup()
    return True
