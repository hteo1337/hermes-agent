"""Button-driven approvals for cron output that asks a human to decide.

Cron jobs that find something actionable print a proposal and then a prose
instruction ("Approve: reply ok, fix it"). On Telegram that means the operator
has to type a sentence, and a typo silently does nothing. This module turns
that block into a persisted request with explicit actions, so the platform
adapter can render inline buttons and a tap resolves it:

    ✅ Approve  -> run the fenced command exactly as proposed
    ❌ Deny     -> record the refusal, run nothing

Design rules
------------
* **Only persisted, fenced commands run.** Approval execution never derives a
  command from model prose: ``detect_proposal`` accepts a ```bash block that
  sits under a ``Proposed repair:`` heading (or the first fenced block when the
  job only emits the approve/deny markers). Everything else is background text.
* **Only opted-in jobs get buttons.** ``APPROVAL_JOBS`` lists the job names
  whose proposals may become executable; ``HERMES_CRON_APPROVAL_JOBS`` extends
  it per host. Any other job's output is delivered untouched.
* **A request is claimed once.** Resolving happens under an exclusive file lock
  and moves ``pending -> running`` before the command starts, so a double tap,
  a second gateway process, or a stale tap after expiry can never run it twice.
* **Requests expire.** A pending request older than ``MAX_PENDING_HOURS`` is
  marked ``expired`` on the next read; its buttons answer "already resolved"
  instead of executing an old repair against a changed machine.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

try:  # fcntl is POSIX-only; Windows falls back to best-effort without locking.
    import fcntl
except ImportError:  # pragma: no cover - exercised on Windows hosts only
    fcntl = None  # type: ignore[assignment]

PENDING = "pending"
RUNNING = "running"
APPROVED = "approved"
DENIED = "denied"
COMPLETED = "completed"
FAILED = "failed"
EXPIRED = "expired"

OPEN_STATUSES = {PENDING}

# Job names whose proposals may become executable buttons. Matched case-insensitively.
APPROVAL_JOBS = {
    "hermes healthcheck",
    "openclaw healthcheck",
    "oauth-token-health",
}

# Whole-machine destruction is never a "repair" a button should fire.
BLOCKED_COMMAND_PATTERNS = (
    re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*/(\s|$)"),
    re.compile(r"\bmkfs(\.\w+)?\b"),
    re.compile(r"\bdd\b[^\n]*\bof=/dev/"),
    re.compile(r"\bshutdown\b|\breboot\b|\bhalt\b"),
    re.compile(r":\(\)\s*\{.*\}\s*;\s*:"),
    re.compile(r"\bchmod\s+-R\s+777\s+/\s*$"),
)

MAX_COMMAND_CHARS = 2000
MAX_OUTPUT_CHARS = 6000
MAX_PENDING_HOURS = 48
EXEC_TIMEOUT_SECS = 300
KEEP_RESOLVED_DAYS = 45
MAX_STORED_REQUESTS = 200

_FENCE_RE = re.compile(r"```(?:bash|sh|zsh|shell)?\s*\n(.*?)```", re.DOTALL)
_REPAIR_HEADING_RE = re.compile(r"^\s*proposed\s+repair\s*:?\s*$", re.IGNORECASE | re.MULTILINE)
_APPROVE_MARKER_RE = re.compile(r"^\s*approve\s*:", re.IGNORECASE | re.MULTILINE)
_DENY_MARKER_RE = re.compile(r"^\s*disapprove\s*:|\bdeny\b\s*:", re.IGNORECASE | re.MULTILINE)
_WHY_RE = re.compile(r"^\s*-\s*why\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_RISK_RE = re.compile(r"^\s*-\s*risk\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


# --------------------------------------------------------------------------- paths


def store_path() -> Path:
    """Path of the approval store (``<hermes home>/cron/approval_actions.json``)."""
    from hermes_constants import get_hermes_home

    return get_hermes_home() / "cron" / "approval_actions.json"


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def _lock_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".lock")


@contextlib.contextmanager
def _store_lock(path: Path) -> Iterator[None]:
    """Exclusive cross-process lock around a read-modify-write of the store."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = _lock_path(path)
    handle = open(lock_file, "a+", encoding="utf-8")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def _read_raw(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"requests": {}}
    except (json.JSONDecodeError, OSError):
        # A corrupt store must not stall every cron delivery: start clean, keep a copy.
        with contextlib.suppress(OSError):
            path.replace(path.with_suffix(path.suffix + f".corrupt-{int(_now().timestamp())}"))
        return {"requests": {}}
    if not isinstance(data, dict):
        return {"requests": {}}
    data.setdefault("requests", {})
    if not isinstance(data["requests"], dict):
        data["requests"] = {}
    return data


def _write_raw(path: Path, data: dict[str, Any]) -> None:
    data["updated_at"] = _iso(_now())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    payload = json.dumps(data, indent=2, sort_keys=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


# ----------------------------------------------------------------------- detection


def approval_jobs() -> set[str]:
    """Job names (lowercased) allowed to render approval buttons."""
    names = {_normalize_name(n) for n in APPROVAL_JOBS}
    extra = os.environ.get("HERMES_CRON_APPROVAL_JOBS", "")
    names.update(_normalize_name(part) for part in extra.split(",") if part.strip())
    return names


def _normalize_name(value: Any) -> str:
    """Job names compare the same whether written ``oauth-token-health`` or ``OAuth Token Health``."""
    return " ".join(re.split(r"[\s_-]+", str(value or "").strip().lower())).strip()


def job_eligible(job: dict[str, Any] | None) -> bool:
    """True when this job's output may be turned into an approvable request."""
    if not isinstance(job, dict):
        return False
    return _normalize_name(job.get("name")) in approval_jobs()


def detect_proposal(content: str) -> Optional[dict[str, Any]]:
    """Return the proposed action in ``content``, or None when there is nothing to approve.

    The command comes from a fenced block: the first one after a
    ``Proposed repair:`` heading, else the first fenced block when the output
    also carries an approve/deny marker line.
    """
    if not content or not content.strip():
        return None
    fences = [(m.start(), m.group(1).strip()) for m in _FENCE_RE.finditer(content)]
    heading = _REPAIR_HEADING_RE.search(content)
    command = ""
    if heading is not None:
        for start, body in fences:
            if start > heading.end() and body:
                command = body
                break
    if not command and _APPROVE_MARKER_RE.search(content):
        command = next((body for _, body in fences if body), "")
    if not command:
        return None
    if len(command) > MAX_COMMAND_CHARS:
        return None
    if any(pattern.search(command) for pattern in BLOCKED_COMMAND_PATTERNS):
        return None
    why = _WHY_RE.search(content)
    risk = _RISK_RE.search(content)
    return {
        "command": command,
        "why": (why.group(1).strip() if why else ""),
        "risk": (risk.group(1).strip() if risk else ""),
    }


def has_approval_markers(content: str) -> bool:
    """True when the output asks for an approve/deny decision in prose."""
    return bool(_APPROVE_MARKER_RE.search(content) or _DENY_MARKER_RE.search(content))


BUTTON_HINT = "Tap ✅ Approve to run the proposed command, or ❌ Deny to leave the machine untouched."


def strip_approval_prompt(content: str) -> str:
    """Drop the typed-reply instructions ("Approve: reply ok, fix it") the buttons replace."""
    lines = [
        line for line in (content or "").splitlines()
        if not (_APPROVE_MARKER_RE.match(line) or _DENY_MARKER_RE.match(line))
    ]
    return "\n".join(lines).rstrip()


# ------------------------------------------------------------------------- storage


def _new_id() -> str:
    return secrets.token_urlsafe(8).replace("-", "x").replace("_", "y")[:11]


def expire_stale(*, max_age_hours: int = MAX_PENDING_HOURS, path: Optional[Path] = None) -> int:
    """Mark pending requests older than ``max_age_hours`` as expired. Returns the count."""
    target = path or store_path()
    if not target.exists():
        return 0
    cutoff = _now() - timedelta(hours=max_age_hours)
    expired = 0
    with _store_lock(target):
        data = _read_raw(target)
        for request in data["requests"].values():
            if request.get("status") != PENDING:
                continue
            created = _parse_ts(request.get("created_at"))
            if created is not None and created < cutoff:
                request["status"] = EXPIRED
                request["resolved_at"] = _iso(_now())
                request["resolved_by"] = "expiry"
                expired += 1
        if expired:
            _write_raw(target, data)
    return expired


def _prune(data: dict[str, Any]) -> None:
    """Keep the store bounded: drop old resolved rows, then trim to the newest cap."""
    cutoff = _now() - timedelta(days=KEEP_RESOLVED_DAYS)
    requests = data.get("requests", {})
    for key in [
        key for key, row in requests.items()
        if isinstance(row, dict) and row.get("status") not in OPEN_STATUSES | {RUNNING}
        and (_parse_ts(row.get("finished_at") or row.get("resolved_at")) or _now()) < cutoff
    ]:
        del requests[key]
    if len(requests) > MAX_STORED_REQUESTS:
        newest = sorted(
            requests.items(), key=lambda kv: str(kv[1].get("created_at", "")), reverse=True)
        data["requests"] = dict(newest[:MAX_STORED_REQUESTS])


def create_request(
    job: dict[str, Any],
    content: str,
    *,
    platform: str,
    chat_id: str,
    thread_id: Optional[str] = None,
    path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Persist an approval request for ``job``'s output, or return None if there is none."""
    if not job_eligible(job):
        return None
    proposal = detect_proposal(content)
    if proposal is None:
        return None
    target = path or store_path()
    request = {
        "id": _new_id(),
        "job_id": str(job.get("id", "")),
        "job_name": str(job.get("name", "")),
        "platform": platform,
        "chat_id": str(chat_id),
        "thread_id": str(thread_id) if thread_id is not None else None,
        "command": proposal["command"],
        "why": proposal["why"],
        "risk": proposal["risk"],
        "status": PENDING,
        "created_at": _iso(_now()),
    }
    with _store_lock(target):
        data = _read_raw(target)
        # One open request per job+chat: a job that re-fires every 30m must not
        # stack a hundred live buttons for the same repair.
        for existing in data["requests"].values():
            if (
                existing.get("status") == PENDING
                and existing.get("job_id") == request["job_id"]
                and existing.get("chat_id") == request["chat_id"]
                and existing.get("command") == request["command"]
            ):
                return existing
        data["requests"][request["id"]] = request
        _prune(data)
        _write_raw(target, data)
    return request


def get_request(request_id: str, *, path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Read one request (expiring stale ones first so status can be trusted)."""
    target = path or store_path()
    expire_stale(path=target)
    data = _read_raw(target)
    request = data["requests"].get(request_id)
    return dict(request) if isinstance(request, dict) else None


def list_requests(
    *, status: Optional[str] = None, limit: int = 50, path: Optional[Path] = None
) -> list[dict[str, Any]]:
    """Recent requests, newest first."""
    target = path or store_path()
    expire_stale(path=target)
    data = _read_raw(target)
    rows = [r for r in data["requests"].values() if isinstance(r, dict)]
    if status:
        rows = [r for r in rows if r.get("status") == status]
    rows.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    return rows[:limit]


def claim_request(
    request_id: str,
    *,
    action: str,
    user_id: str,
    path: Optional[Path] = None,
) -> tuple[Optional[dict[str, Any]], str]:
    """Atomically claim a pending request for ``action``.

    Returns ``(request, "")`` when the caller now owns it, else ``(None, reason)``
    where reason is ``missing``, ``already_resolved``, or ``expired``.
    """
    target = path or store_path()
    if action not in {"approve", "deny"}:
        return None, "missing"
    with _store_lock(target):
        data = _read_raw(target)
        request = data["requests"].get(request_id)
        if not isinstance(request, dict):
            return None, "missing"
        status = request.get("status")
        if status == EXPIRED:
            return None, "expired"
        if status != PENDING:
            return None, "already_resolved"
        created = _parse_ts(request.get("created_at"))
        if created is not None and created < _now() - timedelta(hours=MAX_PENDING_HOURS):
            request["status"] = EXPIRED
            request["resolved_at"] = _iso(_now())
            request["resolved_by"] = "expiry"
            _write_raw(target, data)
            return None, "expired"
        request["resolved_at"] = _iso(_now())
        request["resolved_by"] = str(user_id)
        request["status"] = DENIED if action == "deny" else RUNNING
        _write_raw(target, data)
        return dict(request), ""


def _finish(
    request_id: str,
    *,
    status: str,
    output: str = "",
    exit_code: Optional[int] = None,
    path: Optional[Path] = None,
) -> None:
    target = path or store_path()
    with _store_lock(target):
        data = _read_raw(target)
        request = data["requests"].get(request_id)
        if not isinstance(request, dict):
            return
        request["status"] = status
        request["output"] = output[:MAX_OUTPUT_CHARS]
        if exit_code is not None:
            request["exit_code"] = exit_code
        request["finished_at"] = _iso(_now())
        _write_raw(target, data)


def execute_request(
    request_id: str,
    *,
    timeout: int = EXEC_TIMEOUT_SECS,
    path: Optional[Path] = None,
) -> tuple[bool, str]:
    """Run an already-claimed request's command. Returns ``(ok, output)``."""
    request = get_request(request_id, path=path)
    if not request:
        return False, "request not found"
    if request.get("status") not in {RUNNING, APPROVED}:
        return False, f"request is {request.get('status')}, nothing executed"
    command = str(request.get("command") or "")
    if not command:
        _finish(request_id, status=FAILED, output="no command stored", path=path)
        return False, "no command stored"
    try:
        proc = subprocess.run(
            ["bash", "-lc", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(Path.home()),
        )
    except subprocess.TimeoutExpired:
        output = f"timed out after {timeout}s"
        _finish(request_id, status=FAILED, output=output, path=path)
        return False, output
    except Exception as exc:  # noqa: BLE001 - surface any spawn failure to the chat
        output = f"failed to start: {exc}"
        _finish(request_id, status=FAILED, output=output, path=path)
        return False, output
    combined = ((proc.stdout or "") + (proc.stderr or "")).strip() or "(no output)"
    ok = proc.returncode == 0
    _finish(request_id, status=COMPLETED if ok else FAILED, output=combined, exit_code=proc.returncode, path=path)
    return ok, combined


# ------------------------------------------------------------------------ rendering


def buttons(request: dict[str, Any]) -> list[tuple[str, str]]:
    """``(label, callback_data)`` pairs for the platform adapter to render."""
    rid = str(request.get("id", ""))
    return [("✅ Approve", f"ca:a:{rid}"), ("❌ Deny", f"ca:d:{rid}")]


def resolve_summary(request: dict[str, Any], *, action: str, user: str) -> str:
    """One-line record of what the tap did, used to rewrite the original message."""
    when = _now().strftime("%Y-%m-%d %H:%M")
    if action == "deny":
        return f"❌ Denied by {user} — {when}\nProposed: `{request.get('command', '')}`"
    return f"✅ Approved by {user} — {when}\nRunning: `{request.get('command', '')}`"