"""A slow YAML refresh must not stop the gateway from serving Desktop."""
import asyncio
from contextlib import contextmanager
import threading
from types import SimpleNamespace

from gateway import run, session_hosted_service, session_hosted_transport
from gateway.bridged_env import YAML_ENV_LOCK


def test_hosted_owner_scope_keeps_loop_responsive_during_yaml_refresh(tmp_path, monkeypatch):
    from agent import secret_scope
    from gateway import hosted_rooms_gateway_import
    import persistence_assembly

    entered = threading.Event()
    held = threading.Event()
    release = threading.Event()
    refresh_finished = threading.Event()
    preparations = []
    installs = []
    owner = SimpleNamespace(config=SimpleNamespace(multiplex_profiles=True))
    authority = SimpleNamespace(profile_id=str(tmp_path), runner=owner, epoch=None)
    running = SimpleNamespace(session_control_server=None)
    room = SimpleNamespace(attest=lambda: None)
    replacement_room = SimpleNamespace(attest=lambda: None)
    (tmp_path / "replacement").mkdir()
    replacement = SimpleNamespace(profile_id=str(tmp_path / 'replacement'), runner=owner, epoch=None)

    @contextmanager
    def profile_scope(home, prepared_secret_scope=None, **kwargs):
        if prepared_secret_scope is None:
            preparations.append(str(home))
            entered.set()
            # This is the actual bridge lock that follow_bridged_env takes.
            with YAML_ENV_LOCK:
                pass
        yield

    monkeypatch.setattr(run, '_profile_runtime_scope', profile_scope)
    monkeypatch.setattr(secret_scope, 'current_secret_scope', dict)
    monkeypatch.setattr(session_hosted_service, 'authority_persistence', lambda _: SimpleNamespace(scope=None))
    monkeypatch.setattr(persistence_assembly, 'store_location', lambda _: None)
    monkeypatch.setattr(hosted_rooms_gateway_import, 'import_standalone_rooms', lambda *a, **k: None)
    monkeypatch.setattr(
        session_hosted_service, 'CanonicalHostedRoomService',
        lambda selected, loop: room if selected is authority else replacement_room,
    )
    monkeypatch.setattr(
        session_hosted_transport, 'install_hosted_transport',
        lambda server, selected, loop, attest: installs.append((selected, attest)),
    )

    def hold_refresh():
        with YAML_ENV_LOCK:
            held.set()
            release.wait(2.0)  # fail the old implementation, but never hang the suite
            refresh_finished.set()

    async def check():
        worker = asyncio.create_task(session_hosted_service._ensure_hosted_service(running, authority))
        async with asyncio.timeout(5):
            while not entered.is_set():
                await asyncio.sleep(0.001)
        # An unrelated gateway callback must run before the YAML writer releases.
        assert not refresh_finished.is_set()
        assert not worker.done()
        release.set()
        await worker
        assert authority.hosted_room_service is room
        await session_hosted_service._ensure_hosted_service(running, authority)
        assert preparations == [authority.profile_id]
        assert installs == [(authority, room.attest)]
        # A replacement authority has no prepared transport. The old authority
        # being initialized must not short-circuit setup for the new one.
        await session_hosted_service._ensure_hosted_service(running, replacement)
        assert replacement.hosted_room_service is replacement_room
        assert preparations == [authority.profile_id, replacement.profile_id]
        assert installs == [(authority, room.attest), (replacement, replacement_room.attest)]

    refresh = threading.Thread(target=hold_refresh)
    refresh.start()
    try:
        assert held.wait(2)
        asyncio.run(check())
    finally:
        release.set()
        refresh.join(2)
