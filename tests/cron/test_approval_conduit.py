"""Conduit approval cards: push once, poll, apply through the button code path."""
from __future__ import annotations

import json
import sys

import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))

from cron import approval_actions as approvals
from cron import approval_conduit


class FakeClient:
    def __init__(self, answer=None):
        self.answer = answer
        self.sent: list[dict] = []
        self.polls: list[str] = []

    def send_now(self, event):
        self.sent.append(event)
        return {"ok": True}

    def load_state(self):
        return {"relay_url": "http://relay", "credential": "x"}

    def poll_decision(self, request_id):
        self.polls.append(request_id)
        if self.answer is None:
            return {"status": "pending"}
        return {"status": "answered", "answer": self.answer}


class FakeEvents:
    @staticmethod
    def push_event(kind, *, identifier, session_id="", profile="default", title="", body="", decision=None, call=None):
        return {"type": kind, "event_id": identifier, "title": title, "body": body, "decision": decision}

    @staticmethod
    def clarify_decision(*, request_id, question, choices=None, questions=None):
        return {"kind": "clarify", "request_id": request_id, "question": question,
                "choices": list(choices or [])}


@pytest.fixture()
def store(tmp_path):
    path = tmp_path / "approvals.json"
    path.write_text(json.dumps({"requests": {}}))
    return path


def _make(store, monkeypatch, command="echo conduit-ok"):
    job = {"id": "job-1", "name": "disk-cleanup"}
    monkeypatch.setattr(approvals, "approval_jobs", lambda: {"disk cleanup"})
    content = (
        "Proposed repair:\n\n"
        f"```bash\n{command}\n```\n\n"
        "- Why: logs ballooned past the cap\n- Risk: low\n"
    )
    request = approvals.create_request(job, content, platform="telegram", chat_id="c1", path=store)
    assert request, "proposal should be detected"
    return request


def test_push_once_then_poll(store, monkeypatch):
    client = FakeClient(answer=None)
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: {"client": client, "events": FakeEvents, "state": {}})
    request = _make(store, monkeypatch)

    lines = approval_conduit.sync(path=store)
    assert any("card pushed" in line for line in lines)
    assert len(client.sent) == 1
    assert client.sent[0]["type"] == "input.needed"
    assert client.sent[0]["decision"]["choices"] == ["Approve", "Deny"]

    # second tick: no second card, one poll
    lines = approval_conduit.sync(path=store)
    assert len(client.sent) == 1
    assert client.polls == [client.sent[0]["event_id"]]
    assert approvals.get_request(request["id"], path=store)["status"] == approvals.PENDING


def test_approve_executes(store, monkeypatch):
    client = FakeClient(answer="Approve")
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: {"client": client, "events": FakeEvents, "state": {}})
    request = _make(store, monkeypatch)
    approval_conduit.sync(path=store)          # push
    lines = approval_conduit.sync(path=store)  # poll -> answered
    assert any("approve" in line for line in lines)
    stored = approvals.get_request(request["id"], path=store)
    assert stored["status"] == approvals.COMPLETED
    assert "conduit-ok" in (stored.get("output") or "")
    # confirmation push
    assert any(event["type"] == "response.ready" for event in client.sent)


def test_deny_does_not_execute(store, monkeypatch):
    client = FakeClient(answer="Deny")
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: {"client": client, "events": FakeEvents, "state": {}})
    request = _make(store, monkeypatch, command="echo should-not-run")
    approval_conduit.sync(path=store)
    approval_conduit.sync(path=store)
    stored = approvals.get_request(request["id"], path=store)
    assert stored["status"] == approvals.DENIED
    assert "should-not-run" not in (stored.get("output") or "")


def test_unpaired_is_a_noop(store, monkeypatch):
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: None)
    request = _make(store, monkeypatch)
    assert approval_conduit.sync(path=store) == []
    assert approvals.get_request(request["id"], path=store)["status"] == approvals.PENDING


def test_unrecognised_answer_leaves_it_open(store, monkeypatch):
    client = FakeClient(answer="maybe later")
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: {"client": client, "events": FakeEvents, "state": {}})
    request = _make(store, monkeypatch)
    approval_conduit.sync(path=store)
    approval_conduit.sync(path=store)
    assert approvals.get_request(request["id"], path=store)["status"] == approvals.PENDING


def test_no_pending_means_no_relay_traffic(store, monkeypatch):
    client = FakeClient(answer="Approve")
    monkeypatch.setattr(approval_conduit, "_plugin", lambda: {"client": client, "events": FakeEvents, "state": {}})
    assert approval_conduit.sync(path=store) == []
    assert client.sent == [] and client.polls == []

def test_card_id_is_relay_safe():
    """The relay rejects dots in a sealed decision's bound request id (invalid_e2e)."""
    import re

    for raw in ("hhKtmQLJaf0", "a.b/c d:e", "x" * 200):
        card = approval_conduit._card_id(raw)
        assert re.fullmatch(r"[A-Za-z0-9_-]{4,128}", card), card
