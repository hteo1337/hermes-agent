"""Approval requests: proposal detection, atomic claim, execution, expiry."""

from __future__ import annotations

import json
import os
import stat
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

_repo = str(Path(__file__).resolve().parents[2])
if _repo not in sys.path:
    sys.path.insert(0, _repo)

from cron import approval_actions as approvals  # noqa: E402


HEALTHCHECK_OUTPUT = """Hermes: DEGRADED
- gateway not running (last exit 1)

Proposed repair:
```bash
hermes gateway restart
```
- Why: gateway is the failed component.
- Risk: low; restarts Hermes gateway only.
Approve: reply ok, fix it
Disapprove: reply do not fix
"""

JOB = {"id": "d9c35b1b443b", "name": "Hermes healthcheck"}


@pytest.fixture()
def store(tmp_path: Path) -> Path:
    return tmp_path / "cron" / "approval_actions.json"


# --------------------------------------------------------------- detection


class TestDetection:
    def test_extracts_fenced_command_and_context(self):
        proposal = approvals.detect_proposal(HEALTHCHECK_OUTPUT)
        assert proposal is not None
        assert proposal["command"] == "hermes gateway restart"
        assert proposal["why"] == "gateway is the failed component."
        assert proposal["risk"] == "low; restarts Hermes gateway only."

    def test_plain_status_output_has_no_proposal(self):
        assert approvals.detect_proposal("Hermes: OK\n- doctor passed\n") is None

    def test_markers_without_fence_are_not_runnable(self):
        assert approvals.detect_proposal("Approve: reply ok, fix it\n") is None

    def test_fence_without_markers_and_heading_is_ignored(self):
        assert approvals.detect_proposal("```bash\nls\n```\n") is None

    def test_whole_machine_destruction_is_refused(self):
        content = "Proposed repair:\n```bash\nrm -rf /\n```\nApprove: reply ok\n"
        assert approvals.detect_proposal(content) is None

    def test_overlong_command_is_refused(self):
        content = "Proposed repair:\n```bash\n" + "echo x\n" * 400 + "```\n"
        assert approvals.detect_proposal(content) is None

    def test_strip_approval_prompt_drops_typed_reply_lines(self):
        body = approvals.strip_approval_prompt(HEALTHCHECK_OUTPUT)
        assert "Approve:" not in body
        assert "Disapprove:" not in body
        assert "hermes gateway restart" in body


# ------------------------------------------------------------------- store


class TestRequestStore:
    def test_creates_pending_request_for_eligible_job(self, store: Path):
        request = approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)
        assert request is not None
        assert request["status"] == approvals.PENDING
        assert request["command"] == "hermes gateway restart"
        assert json.loads(store.read_text())["requests"][request["id"]]["job_id"] == JOB["id"]

    def test_ineligible_job_is_untouched(self, store: Path):
        request = approvals.create_request(
            {"id": "x", "name": "fleet-drift-check"}, HEALTHCHECK_OUTPUT,
            platform="telegram", chat_id="42", path=store)
        assert request is None
        assert not store.exists()

    def test_env_extension_opts_a_job_in(self, store: Path, monkeypatch):
        monkeypatch.setenv("HERMES_CRON_APPROVAL_JOBS", "custom-repair-job")
        request = approvals.create_request(
            {"id": "c1", "name": "Custom Repair Job"}, HEALTHCHECK_OUTPUT,
            platform="telegram", chat_id="42", path=store)
        assert request is not None

    def test_identical_pending_request_is_reused(self, store: Path):
        first = approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)
        second = approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)
        assert first["id"] == second["id"]
        assert len(json.loads(store.read_text())["requests"]) == 1

    def test_store_is_owner_only(self, store: Path):
        approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)
        mode = stat.S_IMODE(os.stat(store).st_mode)
        assert mode == 0o600


class TestClaim:
    def _pending(self, store: Path) -> dict:
        return approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)

    def test_approve_claims_once(self, store: Path):
        request = self._pending(store)
        claimed, reason = approvals.claim_request(
            request["id"], action="approve", user_id="7", path=store)
        assert reason == ""
        assert claimed["status"] == approvals.RUNNING
        again, reason = approvals.claim_request(
            request["id"], action="approve", user_id="7", path=store)
        assert again is None and reason == "already_resolved"

    def test_deny_records_refusal(self, store: Path):
        request = self._pending(store)
        claimed, _ = approvals.claim_request(request["id"], action="deny", user_id="7", path=store)
        assert claimed["status"] == approvals.DENIED
        ok, output = approvals.execute_request(request["id"], path=store)
        assert ok is False and "nothing executed" in output

    def test_unknown_request(self, store: Path):
        claimed, reason = approvals.claim_request("nope", action="approve", user_id="7", path=store)
        assert claimed is None and reason == "missing"

    def test_expired_request_cannot_be_approved(self, store: Path):
        request = self._pending(store)
        data = json.loads(store.read_text())
        data["requests"][request["id"]]["created_at"] = (
            datetime.now().astimezone() - timedelta(hours=approvals.MAX_PENDING_HOURS + 1)
        ).isoformat()
        store.write_text(json.dumps(data))
        claimed, reason = approvals.claim_request(
            request["id"], action="approve", user_id="7", path=store)
        assert claimed is None and reason == "expired"


class TestExecution:
    def test_approve_runs_command_and_records_output(self, store: Path):
        content = "Proposed repair:\n```bash\nprintf 'repaired\\n'\n```\nApprove: reply ok\n"
        request = approvals.create_request(
            JOB, content, platform="telegram", chat_id="42", path=store)
        approvals.claim_request(request["id"], action="approve", user_id="7", path=store)
        ok, output = approvals.execute_request(request["id"], path=store)
        assert ok is True and "repaired" in output
        stored = approvals.get_request(request["id"], path=store)
        assert stored["status"] == approvals.COMPLETED
        assert stored["exit_code"] == 0

    def test_failure_is_recorded_not_raised(self, store: Path):
        content = "Proposed repair:\n```bash\nexit 3\n```\nApprove: reply ok\n"
        request = approvals.create_request(
            JOB, content, platform="telegram", chat_id="42", path=store)
        approvals.claim_request(request["id"], action="approve", user_id="7", path=store)
        ok, _ = approvals.execute_request(request["id"], path=store)
        assert ok is False
        assert approvals.get_request(request["id"], path=store)["status"] == approvals.FAILED

    def test_buttons_carry_action_and_id(self, store: Path):
        request = approvals.create_request(
            JOB, HEALTHCHECK_OUTPUT, platform="telegram", chat_id="42", path=store)
        labels = dict(approvals.buttons(request))
        assert labels["✅ Approve"] == f"ca:a:{request['id']}"
        assert labels["❌ Deny"] == f"ca:d:{request['id']}"