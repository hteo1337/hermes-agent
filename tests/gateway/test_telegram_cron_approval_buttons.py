"""Telegram rendering + tapping of cron approval buttons (``ca:``)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_repo = str(Path(__file__).resolve().parents[2])
if _repo not in sys.path:
    sys.path.insert(0, _repo)

from cron import approval_actions as approvals  # noqa: E402
from gateway.config import PlatformConfig  # noqa: E402
from plugins.platforms.telegram.adapter import TelegramAdapter  # noqa: E402


class _FakeMarkup:
    """Recording stand-in: the test env mocks the telegram SDK, so introspect our own object."""

    def __init__(self, rows):
        self.inline_keyboard = rows


class _FakeButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data


@pytest.fixture()
def fake_keyboard(monkeypatch):
    adapter_module = sys.modules[TelegramAdapter.__module__]
    monkeypatch.setattr(adapter_module, "InlineKeyboardMarkup", _FakeMarkup)
    monkeypatch.setattr(adapter_module, "InlineKeyboardButton", _FakeButton)


OUTPUT = """Hermes: DEGRADED
- gateway not running

Proposed repair:
```bash
printf 'repaired\\n'
```
- Why: gateway is the failed component.
- Risk: low.
Approve: reply ok, fix it
Disapprove: reply do not fix
"""

JOB = {"id": "d9c35b1b443b", "name": "Hermes healthcheck"}


def _make_adapter() -> TelegramAdapter:
    adapter = TelegramAdapter(PlatformConfig(enabled=True, token="test-token", extra={}))
    adapter._bot = AsyncMock()
    adapter._app = MagicMock()
    return adapter


def _keyboard_callback_data(adapter: TelegramAdapter) -> list[str]:
    kwargs = adapter._bot.send_message.await_args.kwargs
    markup = kwargs["reply_markup"]
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def _cb() -> dict:
    """The callback context ``_callback_ctx`` builds on a real tap."""
    return {"chat_id": "8743540866", "chat_type": "private", "thread_id": None,
            "user_name": "owner"}


def _query(request_id: str, action: str = "a") -> MagicMock:
    query = MagicMock()
    query.data = f"ca:{action}:{request_id}"
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.from_user = MagicMock(id=8743540866, first_name="Owner", username="owner")
    query.message = MagicMock(message_id=555, message_thread_id=None)
    query.message.chat_id = 8743540866
    query.message.chat.type = "private"
    return query


class TestSendCronApproval:
    @pytest.mark.asyncio
    async def test_eligible_job_sends_approve_and_deny_buttons(self, fake_keyboard):
        adapter = _make_adapter()
        result = await adapter.send_cron_approval("8743540866", OUTPUT, JOB)
        assert result.success is True
        data = _keyboard_callback_data(adapter)
        assert len(data) == 2 and all(d.startswith("ca:") for d in data)
        assert data[0].startswith("ca:a:") and data[1].startswith("ca:d:")
        text = adapter._bot.send_message.await_args.kwargs["text"]
        assert "hermes gateway restart" not in text  # command lives in the body only
        assert "printf 'repaired" in text
        assert "Approve: reply ok, fix it" not in text
        assert "Tap ✅ Approve" in text

    @pytest.mark.asyncio
    async def test_ineligible_job_falls_back_to_plain_send(self):
        adapter = _make_adapter()
        adapter.send = AsyncMock(return_value=MagicMock(success=True))
        await adapter.send_cron_approval("8743540866", OUTPUT, {"id": "x", "name": "fleet-drift-check"})
        adapter.send.assert_awaited_once()
        assert not adapter._bot.send_message.await_args_list

    @pytest.mark.asyncio
    async def test_output_without_proposal_falls_back(self):
        adapter = _make_adapter()
        adapter.send = AsyncMock(return_value=MagicMock(success=True))
        await adapter.send_cron_approval("8743540866", "Hermes: OK", JOB)
        adapter.send.assert_awaited_once()


class TestCallback:
    def _request(self, content: str = OUTPUT) -> dict:
        return approvals.create_request(
            JOB, content, platform="telegram", chat_id="8743540866")

    @pytest.mark.asyncio
    async def test_approve_runs_command_and_reports(self):
        adapter = _make_adapter()
        adapter._is_callback_user_authorized = lambda *a, **k: True
        request = self._request()
        query = _query(request["id"], "a")
        await adapter._handle_cron_approval_callback(query, query.data, _cb())
        query.answer.assert_awaited()
        assert "repaired" in adapter._bot.send_message.await_args.kwargs["text"]
        assert approvals.get_request(request["id"])["status"] == approvals.COMPLETED

    @pytest.mark.asyncio
    async def test_deny_runs_nothing(self):
        adapter = _make_adapter()
        adapter._is_callback_user_authorized = lambda *a, **k: True
        request = self._request()
        query = _query(request["id"], "d")
        await adapter._handle_cron_approval_callback(query, query.data, _cb())
        assert approvals.get_request(request["id"])["status"] == approvals.DENIED
        assert not adapter._bot.send_message.await_args_list

    @pytest.mark.asyncio
    async def test_second_tap_is_refused(self):
        adapter = _make_adapter()
        adapter._is_callback_user_authorized = lambda *a, **k: True
        request = self._request()
        await adapter._handle_cron_approval_callback(
            _query(request["id"], "a"), f"ca:a:{request['id']}", _cb())
        second = _query(request["id"], "a")
        await adapter._handle_cron_approval_callback(
            second, second.data, _cb())
        assert "Already resolved" in second.answer.await_args.kwargs["text"]

    @pytest.mark.asyncio
    async def test_stranger_is_refused(self):
        adapter = _make_adapter()
        adapter._is_callback_user_authorized = lambda *a, **k: False
        request = self._request()
        query = _query(request["id"], "a")
        await adapter._handle_cron_approval_callback(query, query.data, _cb())
        assert approvals.get_request(request["id"])["status"] == approvals.PENDING
        assert not adapter._bot.send_message.await_args_list