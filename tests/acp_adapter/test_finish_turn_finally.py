"""Mid-tail failure in _finish_turn must not wedge the session running (#115588).

An exception in the _finish_turn tail (persist/provenance/final-text sends)
used to skip the bare is_running=False release, leaving the session wedged
running and queued prompts stranded. The tail must release is_running /
current_prompt_text in a finally and still drain the queue.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from acp_adapter.server import HermesACPAgent
from acp_adapter.session import SessionState


class _BoomConn:
    """Fails the final-text session_update once (transient mid-tail failure)."""

    def __init__(self) -> None:
        self.calls = 0

    async def session_update(self, session_id, update):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("mid-tail boom")


async def _noop_coro(*args, **kwargs):
    return None


def _make_server():
    server = HermesACPAgent.__new__(HermesACPAgent)
    server.session_manager = SimpleNamespace(save_session=lambda sid: None)
    server._conn = None
    drained = []

    async def fake_prompt(*, prompt, session_id, **kwargs):
        from acp.schema import PromptResponse

        drained.append(([getattr(b, "text", None) for b in prompt], session_id))
        return PromptResponse(stop_reason="end_turn")

    server.prompt = fake_prompt  # type: ignore[method-assign]
    server._send_usage_update = _noop_coro  # type: ignore[method-assign]
    return server, drained


def _running_state() -> SessionState:
    return SessionState(
        session_id="s1",
        agent=SimpleNamespace(session_id="h1"),
        history=[],
        cancel_event=None,
        is_running=True,
        queued_prompts=["queued-one"],
        runtime_lock=threading.Lock(),
        current_prompt_text="hello",
    )


def test_finish_turn_mid_tail_failure_releases_and_drains():
    server, drained = _make_server()
    state = _running_state()
    conn = _BoomConn()
    result = {"final_response": "done", "messages": []}

    with pytest.raises(RuntimeError, match="mid-tail boom"):
        asyncio.run(server._finish_turn(state, "s1", conn, result, "h1", False))

    assert state.is_running is False
    assert state.current_prompt_text == ""
    assert state.queued_prompts == []
    assert drained == [(["queued-one"], "s1")]


def test_transformed_stream_replay_obeys_append_semantics_and_retains_content():
    """Replay the recorded proof shape; ACP chunks are never whole-message upserts."""
    import acp
    from acp_adapter.events import AssistantMessageIdAllocator

    original = "PASEO_LOCAL_PROOF_OK"
    receipt = "\n\nswitchyard: effort medium (kept: consequential) · Jev 302 ms"
    for transformed, observed, append in [
        (original + receipt, original, True),
        (original, original, True),
        ("Meaningful plugin rewrite", original, False),
        (original + receipt, "different observed content", False),
    ]:
        server, drained = _make_server()
        state = _running_state()
        state.queued_prompts = []
        state.message_ids = AssistantMessageIdAllocator()
        old_id = state.message_ids.current()
        state.message_ids.close()
        updates = []

        class Conn:
            async def session_update(self, session_id, update):
                updates.append(update)

        conn = Conn()
        first = acp.update_agent_message_text(original)
        first.message_id = old_id
        updates.append(first)
        result = {
            "final_response": transformed, "pre_transform_response": original,
            "response_transformed": True, "messages": [],
        }
        asyncio.run(server._finish_turn(state, "s1", conn, result, "h1", True, observed))
        messages = {}
        for update in updates:
            messages[update.message_id] = messages.get(update.message_id, "") + update.content.text
        if append:
            assert messages == {old_id: transformed}
            assert len(updates) == (1 if transformed == original else 2)
        else:
            assert messages[old_id] == original
            assert updates[-1].message_id != old_id
            assert messages[updates[-1].message_id] == transformed
            assert updates[-1].field_meta["hermes"]["outputTransform"]["previousMessageId"] == old_id
        assert not state.is_running
        assert drained == []

    async def replay_callbacks():
        server, _ = _make_server()
        state = _running_state()
        state.queued_prompts = []
        updates = []

        class Conn:
            request_permission = _noop_coro

            async def session_update(self, session_id, update):
                updates.append(update)

        conn = Conn()
        cbs = server._wire_turn_callbacks(state, "s1", conn, asyncio.get_running_loop())
        def stream():
            for delta in ("Earlier message", None, "PASEO_", "LOCAL_PROOF_OK", None):
                cbs.stream_delta_cb(delta)

        await asyncio.to_thread(stream)
        observed = cbs.current_streamed_text or cbs.last_streamed_text
        assert observed == original
        final_id = state.message_ids.last()
        await server._finish_turn(state, "s1", conn, {
            "final_response": original + receipt, "pre_transform_response": original,
            "response_transformed": True, "messages": [],
        }, "h1", cbs.streamed, observed)
        final_chunks = [u.content.text for u in updates if u.message_id == final_id]
        assert "".join(final_chunks) == original + receipt

    asyncio.run(replay_callbacks())
