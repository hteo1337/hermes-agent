"""Replace a gateway left running by an older Hermes on this install's own home.

An upgrade client can pass the PID and published start time from its own discovery.
The stop path re-identifies the owner and validates that pin before writing a planned-stop
marker or sending a signal.

Refused, never stopped:
- a gateway that speaks a NEWER runtime protocol than this client (a downgrade must not kill it);
- a gateway of another install: its home resolves outside this install's root (a profile symlinked
  into another HERMES root), or the process serves another home than the socket that answered;
- anything whose ``identify`` cannot be pinned to one live process (pid/start time disagree, our
  own process, not a gateway).
"""
from __future__ import annotations

import errno
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Graceful drain before the guarded force kill; an idle old gateway exits in well under a second.
_GRACEFUL_STOP_SECONDS = 10.0
_FORCED_STOP_SECONDS = 5.0
OLDER_OWNER_DETAIL = "an older Hermes gateway owns this profile; run: hermes gateway attach --recover"

# One line each, short enough for the TUI's activity row after its "gateway incompatible: " prefix.
REFUSAL_DETAIL = {
    "owner_newer": "a newer Hermes's gateway owns this profile; update Hermes or run: hermes gateway stop",
    "foreign_install": "another Hermes install's gateway owns this profile; stop it there: hermes gateway stop",
    "owner_unverified": "an older Hermes gateway owns this profile and was not verified; run: hermes gateway stop",
    "owner_did_not_exit": "an older Hermes gateway owns this profile and did not stop; run: hermes gateway stop",
    "owner_unreachable": "an older Hermes gateway owns this profile; run: hermes gateway stop",
}


@dataclass(frozen=True)
class GatewayOwnerIdentity:
    pid: int
    start_time: int


def observed_older_owner(control: Path, payload: dict) -> GatewayOwnerIdentity | str:
    """Identify a replaceable owner, preserving the process fingerprint it published."""
    owner = _verified_owner(control, payload)
    if isinstance(owner, str):
        return owner
    recorded = payload.get("start_time")
    if type(recorded) is not int or recorded <= 0:
        return "owner_unverified"
    return GatewayOwnerIdentity(owner[0], recorded)


def _install_root() -> Path:
    from hermes_constants import get_default_hermes_root
    return Path(get_default_hermes_root()).resolve()


def _identify(home: Path, timeout: float) -> tuple[Path, dict] | None:
    """``(control_home, identify payload)`` of the process answering for *home*: its own socket, or
    the default multiplexer's for a served named profile (the same order discovery uses)."""
    from hermes_cli.gateway_runtime_discovery import query_identify
    from hermes_cli.gateway_runtime_multiplex import multiplexer_root_for
    for control in (home, multiplexer_root_for(home)):
        if control is None:
            continue
        try:
            return control, query_identify(control, timeout=timeout)
        except (FileNotFoundError, ConnectionRefusedError):
            continue
    return None


def _same(a: Any, b: Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(b.resolve()))
    except (OSError, TypeError, ValueError):
        return False


def _within_install(home: Path, root: Path) -> bool:
    home = home.resolve()
    return home == root or (home.parent == root / "profiles")


def _verified_owner(control: Path, payload: dict) -> tuple[int, Any] | str:
    protocol = payload.get("runtime_protocol")
    if protocol is not None and type(protocol) is not int:
        return "owner_unverified"
    if type(protocol) is int and protocol > 1:
        return "owner_newer"
    # Discovery can race a replacement that binds the same control route.
    owner = verify_local_owner(control, payload)
    if owner == "foreign_install":
        return owner
    if payload.get("state") == "starting" or (type(protocol) is int and protocol == 1):
        return "owner_changed"
    return owner


def verify_local_owner(control: Path, payload: dict) -> tuple[int, int] | str:
    """Verify that the control reply names a live gateway inside this install."""
    from gateway.status import _GATEWAY_KIND, _pid_exists, get_process_start_time, start_time_fingerprints_match

    if not _within_install(control, _install_root()) or not _same(payload.get("hermes_home"), control):
        return "foreign_install"
    pid, recorded = payload.get("pid"), payload.get("start_time")
    if (payload.get("kind") != _GATEWAY_KIND or type(pid) is not int or pid <= 1
            or pid in {os.getpid(), os.getppid()} or recorded is None or not _pid_exists(pid)):
        return "owner_unverified"
    current = get_process_start_time(pid)
    try:
        if current is None or not start_time_fingerprints_match(recorded, current):
            return "owner_unverified"
    except (TypeError, ValueError):
        return "owner_unverified"
    return pid, current


def _write_planned_stop(control: Path, pid: int, start_time: Any, *, strict: bool = False) -> bool:
    """The marker ``hermes gateway stop`` writes, in the OWNER's home (it reads its own), so the old
    gateway exits as a planned stop: clean exit, ``stopped`` persisted, no supervisor revival."""
    from gateway.status import _PLANNED_STOP_MARKER_FILENAME, _utc_now_iso, _write_marker
    record = {
        "target_pid": pid, "target_start_time": start_time,
        "stopper_pid": os.getpid(), "written_at": _utc_now_iso(),
    }
    if strict:
        record["strict_start_time"] = True
    return _write_marker(control / _PLANNED_STOP_MARKER_FILENAME, record)


def _wait_gone(pid: int, seconds: float) -> bool:
    from gateway.status import _pid_exists
    end = time.monotonic() + max(seconds, 0.0)
    while _pid_exists(pid):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def _open_pidfd(pid: int) -> int | None:
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        return None
    try:
        return os.pidfd_open(pid)
    except OSError as exc:
        if exc.errno != errno.ENOSYS:
            raise
        return None


def replace_incompatible_owner(home: Path, *, deadline: float, expected_owner: GatewayOwnerIdentity) -> str | None:
    """Stop the older-Hermes gateway answering for *home*; None once it is gone, else a refusal code
    (see :data:`REFUSAL_DETAIL`). Never starts anything: the caller's ensure loop does that."""
    from gateway.status import (
        START_TIME_DRIFT_TOLERANCE,
        get_process_start_time,
        start_time_fingerprints_match,
        terminate_pid,
    )
    budget = deadline - time.monotonic()
    if budget <= 0:
        return "owner_unreachable"
    try:
        found = _identify(home, timeout=min(2.0, budget))
    except (OSError, ValueError, TypeError):  # timeout, refused/denied peer, malformed reply
        return "owner_changed"
    if found is None:
        return "owner_changed"
    control, payload = found
    verdict = _verified_owner(control, payload)
    if isinstance(verdict, str):
        return verdict
    pid, _ = verdict
    recorded = payload.get("start_time")
    if type(recorded) is not int or GatewayOwnerIdentity(pid, recorded) != expected_owner:
        return "owner_changed"
    start_time = expected_owner.start_time

    def owner_matches_pin() -> bool:
        # macOS boot-time adjustments can shift readings of the same process's start time.
        current = get_process_start_time(pid)
        return current is not None and start_time_fingerprints_match(start_time, current)

    graceful = min(_GRACEFUL_STOP_SECONDS, max(deadline - time.monotonic() - _FORCED_STOP_SECONDS, 1.0))
    pidfd = None
    try:
        pidfd = _open_pidfd(pid)
        if pidfd is not None and not owner_matches_pin():
            return "owner_changed"
        _write_planned_stop(control, pid, start_time, strict=True)
        if pidfd is not None:
            signal.pidfd_send_signal(pidfd, signal.SIGTERM)
        elif os.name != "nt":
            # Numeric-PID delivery still has a small reuse window after this check.
            if not owner_matches_pin():
                return "owner_changed"
            terminate_pid(pid, expected_start_time=start_time)
        # On Windows the marker watcher handles the graceful stop.
        if _wait_gone(pid, graceful):
            return None
        if pidfd is not None:
            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
        else:
            # The numeric-PID race also applies to escalation, including taskkill on Windows.
            if not owner_matches_pin():
                return "owner_changed"
            terminate_pid(
                pid, force=True, expected_start_time=start_time,
                start_time_tolerance=START_TIME_DRIFT_TOLERANCE,
            )
    except ProcessLookupError:
        return None
    except OSError:
        return "owner_did_not_exit" if not _wait_gone(pid, 0) else None
    finally:
        if pidfd is not None:
            os.close(pidfd)
    return None if _wait_gone(pid, _FORCED_STOP_SECONDS) else "owner_did_not_exit"
