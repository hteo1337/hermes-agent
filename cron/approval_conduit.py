"""Conduit (phone) cards for cron repair proposals.

Telegram gets ✅/❌ inline buttons for a cron job's proposed repair. When Teo is
away from the machine, the same proposal also needs to reach his phone, and a
phone answer has to work *without* anything staying alive between the push and
the tap — the gateway may restart, the tick is the only reliable clock.

So this is deliberately pull-based, mirroring the plugin's clarify loop:

1. first tick after a request is created → push one card (``input.needed``,
   choices Approve/Deny) and remember the card id on the request record;
2. later ticks → poll the relay for that id. An answer, once sealed by the
   paired phone, lands in the same store the buttons use and is applied through
   ``claim_request``/``execute_request`` — one code path, one owner of the
   command, no second executor.

Everything here is best-effort: no plugin, no pairing, or a relay outage must
leave the Telegram buttons working exactly as before.
"""
from __future__ import annotations

import contextlib
import sys
import time
from pathlib import Path
from typing import Any, Optional

from cron import approval_actions as approvals

PLUGIN_PARENT = Path.home() / ".hermes" / "plugins"
HERMES_TREE = Path(__file__).resolve().parents[1]

APPROVE_CHOICES = ("Approve", "Deny")
_APPROVE_WORDS = {"approve", "approved", "yes", "ok", "once", "allow", "run"}
_DENY_WORDS = {"deny", "denied", "no", "reject", "rejected", "cancel", "block"}
_MAX_PUSH_ATTEMPTS = 3


def _plugin() -> Optional[dict[str, Any]]:
    """Import the Conduit plugin lazily; None when it is not installed/paired."""
    if not PLUGIN_PARENT.is_dir():
        return None
    if str(PLUGIN_PARENT) not in sys.path:
        sys.path.insert(0, str(PLUGIN_PARENT))
    if str(HERMES_TREE) not in sys.path:
        sys.path.append(str(HERMES_TREE))
    try:
        from conduit_push import client as conduit_client  # type: ignore[import-not-found]
        from conduit_push import events as conduit_events  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        state = conduit_client.load_state()
    except Exception:
        return None
    if not state:
        return None
    return {
        "client": conduit_client,
        "events": conduit_events,
        "state": state,
    }


def available() -> bool:
    return _plugin() is not None


def _card_id(request_id: str) -> str:
    # The relay's sealed envelope allows [A-Za-z0-9_-] only in the bound request
    # id (dots are rejected as invalid_e2e), so never build this from the raw id.
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in request_id)
    return f"cron-approval-{safe}"[:128]


def _card_text(request: dict[str, Any]) -> tuple[str, str]:
    job = str(request.get("job_name") or request.get("job_id") or "cron job")
    why = str(request.get("why") or "").strip()
    risk = str(request.get("risk") or "").strip()
    command = str(request.get("command") or "").strip()
    title = f"Cron repair: {job}"[:120]
    parts = [p for p in (why, risk) if p]
    body = " — ".join(parts) if parts else command
    if command and command not in body:
        body = f"{body}\n$ {command}" if body else f"$ {command}"
    return title, body[:480]


def _store_card(request_id: str, card_id: str, *, path: Optional[Path] = None) -> None:
    target = path or approvals.store_path()
    with approvals._store_lock(target):
        data = approvals._read_raw(target)
        request = data["requests"].get(request_id)
        if not isinstance(request, dict):
            return
        request["conduit_id"] = card_id
        request["conduit_pushed_at"] = approvals._iso(approvals._now())
        request["conduit_pushes"] = int(request.get("conduit_pushes") or 0) + 1
        approvals._write_raw(target, data)


def _answer_to_action(answer: Any, answers: Any) -> Optional[str]:
    value = answer
    if value is None and isinstance(answers, dict):
        value = next(iter(answers.values()), None)
    if value is None:
        return None
    word = str(value).strip().lower()
    if word in _APPROVE_WORDS:
        return "approve"
    if word in _DENY_WORDS:
        return "deny"
    return None


def _push(plugin: dict[str, Any], kind: str, identifier: str, title: str, body: str,
          decision: Optional[dict[str, Any]] = None) -> None:
    event = plugin["events"].push_event(
        kind,
        identifier=identifier,
        title=title,
        body=body,
        decision=decision,
    )
    plugin["client"].send_now(event)


def apply_answer(request_id: str, answer: Any, *, path: Optional[Path] = None,
                 user: str = "conduit") -> tuple[bool, str, str]:
    """Apply a phone answer to one request. Returns (handled, action, detail)."""
    action = _answer_to_action(answer, None)
    if action is None:
        return False, "", f"unrecognised answer {answer!r}"
    request, reason = approvals.claim_request(request_id, action=action, user_id=user, path=path)
    if request is None:
        return False, action, f"not claimed: {reason}"
    if action == "deny":
        return True, action, "denied from Conduit"
    ok, output = approvals.execute_request(request_id, path=path)
    head = (output or "").strip().splitlines()
    detail = head[-1][:200] if head else ("ran" if ok else "no output")
    return ok, action, detail


def sync(*, path: Optional[Path] = None) -> list[str]:
    """Push cards for fresh pendings, apply answers for the rest. Best-effort."""
    target = path or approvals.store_path()
    with contextlib.suppress(Exception):
        approvals.expire_stale(path=target)
    try:
        data = approvals._read_raw(target)
    except Exception:
        return []
    pending = [r for r in (data.get("requests") or {}).values()
               if isinstance(r, dict) and r.get("status") == approvals.PENDING]
    if not pending:
        return []

    plugin = _plugin()
    if plugin is None:
        return []

    lines: list[str] = []
    for request in pending:
        request_id = str(request.get("id") or "")
        if not request_id:
            continue
        card_id = str(request.get("conduit_id") or "")
        if card_id:
            try:
                status = plugin["client"].poll_decision(card_id)
            except Exception as exc:  # relay hiccup: try again next tick
                lines.append(f"{request_id}: poll failed ({type(exc).__name__})")
                continue
            state = str(status.get("status") or "")
            if state == "answered":
                handled, action, detail = apply_answer(
                    request_id, status.get("answer"), path=target)
                if handled:
                    lines.append(f"{request_id}: {action} from Conduit — {detail}")
                    with contextlib.suppress(Exception):
                        title = ("Cron repair approved" if action == "approve"
                                 else "Cron repair denied")
                        _push(plugin, "response.ready", f"{card_id}-done",
                              title, f"{request.get('job_name') or request_id}: {detail}"[:480])
            elif state == "rejected":
                lines.append(f"{request_id}: relay rejected an unsealed answer")
            continue

        if int(request.get("conduit_pushes") or 0) >= _MAX_PUSH_ATTEMPTS:
            continue
        title, body = _card_text(request)
        try:
            _push(
                plugin,
                "input.needed",
                card_id or _card_id(request_id),
                title,
                body,
                plugin["events"].clarify_decision(
                    request_id=card_id or _card_id(request_id),
                    question=title,
                    choices=list(APPROVE_CHOICES),
                ),
            )
        except Exception as exc:
            lines.append(f"{request_id}: push failed ({type(exc).__name__}: {exc})")
            with contextlib.suppress(Exception):
                _store_card(request_id, "", path=target)  # count the attempt
                continue
            break
        with contextlib.suppress(Exception):
            _store_card(request_id, card_id or _card_id(request_id), path=target)
        lines.append(f"{request_id}: card pushed to Conduit")
    return lines