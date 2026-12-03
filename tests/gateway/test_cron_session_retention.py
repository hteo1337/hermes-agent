"""Cron retention through the live housekeeping entry point with a real SQLite store."""

import asyncio
import hashlib
import inspect
import json
import os
import time
from datetime import datetime, timezone, UTC
from types import SimpleNamespace

import pytest

from gateway.config import GatewayConfig, Platform
from gateway.run import _housekeeping_state_db_maintenance
from gateway.session import SessionEntry, SessionSource, SessionStore
from persistence.authority.vocabulary import RETRY_HORIZON_S
from persistence.sqlite.conversation._store.retirement import RETIRED_PREFIX
from persistence.conversation.sessions import NewSession
from persistence.sqlite.conversation._store.terminal import WORKER_PREFIX
from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_holder import raw_holder
from tests.fixtures.storage_seed import seed_messages
from tools.tool_result_storage import _build_persisted_message

POLICY_PREFIX = 'gateway.local_policy.v1:'
DAY = 86400


def route(sid):
    return 'agent:main:telegram:dm:456' if sid == 'telegram-fallback' else f'agent:main:local:{sid}'


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    (tmp_path / 'config.yaml').write_text('sessions:\n  cron_retention_days: 1\n')
    sessions_dir = tmp_path / 'sessions'
    sessions_dir.mkdir(exist_ok=True)
    with open_persistence(profile_scope(), eager=True) as store:
        routes = SessionStore(sessions_dir, GatewayConfig())
        runner = SimpleNamespace(session_store=routes)
        runner.session_authority = SimpleNamespace(
            persistence=store, runner=runner, profile_id=str(tmp_path), sessions={},
            instance_id='test', epoch=1,
        )
        try:
            yield runner, store, sessions_dir
        finally:
            routes.close_all_db_handles()


def seed(store, sid, *, source='cron', ended_days=9, active_days=10,
         end_reason='finished', parent=None, pinned=False, session_key=None):
    holder = raw_holder(store)
    now = time.time()
    store.sessions.create(NewSession(sid, source))
    holder._execute_write(lambda conn: conn.execute(
        'UPDATE sessions SET started_at=?, last_activity_at=?, ended_at=?, end_reason=?, '
        'parent_session_id=?, pinned=?, session_key=? WHERE id=?',
        (now - 20 * DAY, now - active_days * DAY,
         None if ended_days is None else now - ended_days * DAY,
         None if ended_days is None else end_reason, parent, pinned, session_key, sid),
    ))
    store.state_meta.set(POLICY_PREFIX + sid, json.dumps(
        {'session_id': sid, 'entry': {'session_id': sid}, 'lineage': [sid]}))


async def tick(runner):
    kwargs = {}
    if 'runner' in inspect.signature(_housekeeping_state_db_maintenance).parameters:
        kwargs = {'runner': runner, 'loop': asyncio.get_running_loop()}
    await asyncio.to_thread(_housekeeping_state_db_maintenance, **kwargs)


def write_mirror(sessions_dir, *ids):
    path = sessions_dir / 'sessions.json'
    now = datetime.now(UTC)
    entries = {'_README': 'test mirror'}
    for sid in ids:
        origin = SessionSource(platform=Platform.TELEGRAM, chat_id='456') if sid == 'telegram-fallback' else None
        key = route(sid)
        entries[key] = SessionEntry(key, sid, now, now, origin=origin,
                                    platform=origin.platform if origin else Platform.LOCAL).to_dict()
    path.write_text(json.dumps(entries))
    return path


@pytest.mark.asyncio
async def test_live_cron_retention_and_restart(owner):
    runner, store, sessions_dir = owner
    seed(store, 'old')
    seed(store, 'recent-end', ended_days=2)
    seed(store, 'recent-activity', active_days=3)
    seed(store, 'open', ended_days=None)
    seed(store, 'other', source='telegram')
    seed(store, 'pinned', pinned=True)
    seed(store, 'busy')
    seed(store, 'guarded')
    assert store.coordination.try_acquire_turn_lease(
        session_id='guarded', holder=f'pid={os.getpid()}:turn=retention-test', ttl_seconds=300)
    store.state_meta.set('goal:busy', '{"status":"active"}')
    seed(store, 'compression-parent', end_reason='compression', pinned=True)
    seed(store, 'compression-child', parent='compression-parent')
    mirror = write_mirror(sessions_dir, 'old', 'telegram-fallback')
    spill_dir = store.scope.profile_dir / 'cache' / 'spillover'
    spill_dir.mkdir(parents=True, exist_ok=True)
    shared, exclusive = spill_dir / 'shared.txt', spill_dir / 'exclusive.txt'
    for path in (shared, exclusive):
        path.write_text('tool result')
        pointer = _build_persisted_message(preview='preview', has_more=True, original_size=150000, file_path=str(path))
        recipients = ('old', 'other') if path == shared else ('old',)
        for sid in recipients:
            seed_messages(store, sid, {'role': 'tool', 'content': pointer, 'timestamp': time.time() - 10 * DAY})
    transcript = sessions_dir / 'old.jsonl'
    transcript.write_text('{"role":"user","content":"old transcript"}\n')

    # A running gateway already has the route and can have an in-flight save of it.
    routes = runner.session_store
    old_entry = SessionEntry.from_dict(json.loads(mirror.read_text())[route('old')])
    fallback = SessionEntry.from_dict(json.loads(mirror.read_text())[route('telegram-fallback')])
    store.routing.upsert_routing_entry(route('old'), json.dumps(old_entry.to_dict()),
                                       routing_scope=routes._routing_scope())
    routes._entries = {route('old'): old_entry, route('telegram-fallback'): fallback}
    routes._loaded = True
    with routes._lock:
        delayed = routes._snapshot_routing_locked()

    await tick(runner)
    assert store.sessions.get('old') is None
    assert store.state_meta.get(POLICY_PREFIX + 'old') is None
    assert store.state_meta.get(RETIRED_PREFIX + 'old')
    assert not transcript.exists()
    assert shared.exists() and not exclusive.exists()
    assert route('old') not in store.routing.load_routing_entries(routing_scope=routes._routing_scope())
    assert route('old') not in routes._entries
    assert route('old') not in json.loads(mirror.read_text())
    for kept in ('recent-end', 'recent-activity', 'open', 'other', 'pinned', 'busy', 'guarded',
                 'compression-parent', 'compression-child'):
        assert store.sessions.get(kept) is not None, kept
        assert store.state_meta.get(POLICY_PREFIX + kept), kept

    # A stale full snapshot must not reintroduce the route even using the JSON fallback.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(routes, '_db_pinned', None)
        routes._persist_routing_data(*delayed)
    assert set(json.loads(mirror.read_text())) == {'_README', route('telegram-fallback')}

    # Age that real sweep fence out and let the next live pass reclaim it.
    store.state_meta.set(RETIRED_PREFIX + 'old', json.dumps(
        {'retired_at': time.time() - RETRY_HORIZON_S - DAY, 'expires': True, 'own': True}))
    await tick(runner)
    assert store.state_meta.get(RETIRED_PREFIX + 'old') is None
    restarted = SessionStore(sessions_dir, GatewayConfig())
    try:
        restarted._ensure_loaded()
        assert set(restarted._entries) == {route('telegram-fallback')}
        entry = restarted._entries[route('telegram-fallback')]
        assert entry.session_id == 'telegram-fallback' and entry.platform == Platform.TELEGRAM
    finally:
        restarted.close_all_db_handles()
    print('sessions: 10 -> 9; local policies: 10 -> 9; expired old fence: 1 -> 0; restart routes: telegram-fallback')


@pytest.mark.asyncio
async def test_cron_retention_bounds_prune_and_tombstones(owner, monkeypatch):
    from gateway import session_prune

    runner, store, _ = owner
    monkeypatch.setattr(session_prune, 'CRON_PRUNE_BATCH_SIZE', 2)
    for i in range(5):
        seed(store, f'cron-{i}')
        store.state_meta.set(WORKER_PREFIX + str(i), json.dumps(
            {'retired_at': time.time() - RETRY_HORIZON_S - DAY}))
    await tick(runner)
    assert sum(store.sessions.get(f'cron-{i}') is not None for i in range(5)) == 3
    assert sum(store.state_meta.get(WORKER_PREFIX + str(i)) is not None for i in range(5)) == 3


@pytest.mark.asyncio
async def test_mirror_failure_aborts_prune_and_cleanup_failure_retires_runtime(owner, monkeypatch, caplog):
    import session_retention

    runner, store, sessions_dir = owner
    seed(store, 'old')
    mirror = write_mirror(sessions_dir, 'old')
    entry = SessionEntry.from_dict(json.loads(mirror.read_text())[route('old')])
    runner.session_store._entries[route('old')] = entry
    authority = runner.session_authority
    authority.retired_routes = {'old': route('old')}
    authority.retired_local = set()
    authority._local_prefill = {'old': object()}
    mirror.write_text('invalid JSON')
    with caplog.at_level('DEBUG', logger='gateway.run'):
        await tick(runner)
    assert 'Cron session retention error' in caplog.text
    assert store.sessions.get('old') is not None
    assert store.state_meta.get(POLICY_PREFIX + 'old')
    write_mirror(sessions_dir, 'old')
    transcript = sessions_dir / 'old.jsonl'
    transcript.touch()

    def fail(*args, **kwargs):
        raise OSError('media unavailable')

    monkeypatch.setattr(session_retention, 'collect_retired_media', fail)
    with caplog.at_level('DEBUG', logger='gateway.run'):
        await tick(runner)
    assert 'media unavailable' in caplog.text
    assert store.sessions.get('old') is None
    assert route('old') not in runner.session_store._entries
    assert route('old') not in json.loads(mirror.read_text())
    assert not transcript.exists()
    assert not authority.retired_routes and not authority._local_prefill


@pytest.mark.asyncio
async def test_cron_retention_keeps_markerless_same_key_reset_lineage(owner):
    runner, store, _ = owner
    key = route('reset')
    seed(store, 'parent', end_reason='session_reset', session_key=key)
    seed(store, 'child', parent='parent', ended_days=None, session_key=key)

    await tick(runner)

    assert store.sessions.get('parent') is not None
    assert store.sessions.get('child').parent_session_id == 'parent'


@pytest.mark.asyncio
async def test_cron_retention_retires_default_alias_routes(owner):
    runner, store, sessions_dir = owner
    routes = runner.session_store
    routes.config.multiplex_profiles = True
    seed(store, 'old')
    mirror = write_mirror(sessions_dir, 'old', 'telegram-fallback')
    data = json.loads(mirror.read_text())
    alias = 'agent:default:local:old'
    cached_alias = 'agent:default:local:cached'
    secondary = 'agent:secondary:local:old'
    entry = data.pop(route('old'))
    for key in (alias, cached_alias, secondary):
        data[key] = {**entry, 'session_key': key}
    mirror.write_text(json.dumps(data))
    store.routing.upsert_routing_entry(cached_alias, json.dumps(data[cached_alias]),
                                       routing_scope=routes._routing_scope())
    routes._entries = {key: SessionEntry.from_dict(data[key]) for key in (alias, cached_alias, secondary)}

    await tick(runner)

    assert store.sessions.get('old') is None
    assert set(json.loads(mirror.read_text())) == {'_README', route('telegram-fallback'), secondary}
    assert set(routes._entries) == {secondary}
    assert cached_alias not in store.routing.load_routing_entries(routing_scope=routes._routing_scope())
    assert store.routing.route_retired(alias, json.dumps(data[alias]))
    assert not store.routing.route_retired(secondary, json.dumps(data[secondary]))


@pytest.mark.asyncio
async def test_manual_prune_keeps_transcript_on_media_failure(owner, monkeypatch):
    from gateway.session_prune import _apply
    import session_retention

    runner, store, sessions_dir = owner
    (store.scope.profile_dir / 'config.yaml').write_text('{}')
    seed(store, 'old')
    transcript = sessions_dir / 'old.jsonl'
    transcript.touch()

    def fail(*args, **kwargs):
        raise OSError('media unavailable')

    monkeypatch.setattr(session_retention, 'collect_retired_media', fail)
    with pytest.raises(OSError, match='media unavailable'):
        await _apply(runner.session_authority, {'source': 'cron', 'older_than_days': 1}, None)
    assert store.sessions.get('old') is None
    assert transcript.exists()


@pytest.mark.asyncio
async def test_cron_retention_bounds_artifact_backlog_and_prioritizes_current(owner, monkeypatch):
    import session_retention
    from persistence.sqlite.conversation._store.media import SPILLOVER_PREFIX

    runner, store, sessions_dir = owner
    monkeypatch.setattr(session_retention, 'CRON_ARTIFACT_BACKLOG_LIMIT', 2, raising=False)
    spill_dir = sessions_dir.parent / 'cache' / 'spillover'
    spill_dir.mkdir(parents=True)
    backlog = [spill_dir / f'backlog-{i}.txt' for i in range(5)]
    for path in backlog:
        path.touch()
        store.state_meta.set(SPILLOVER_PREFIX + path.name, json.dumps(path.name))

    config = sessions_dir.parent / "config.yaml"
    config.write_text("{}")
    await tick(runner)
    assert all(path.exists() for path in backlog)
    config.write_text("sessions:\n  cron_retention_days: 1\n")

    seed(store, 'old')
    current = spill_dir / 'newly-retired.txt'
    current.touch()
    pointer = _build_persisted_message(preview='preview', has_more=True, original_size=150000, file_path=str(current))
    seed_messages(store, 'old', {'role': 'tool', 'content': pointer, 'timestamp': time.time() - 10 * DAY})

    await tick(runner)

    assert store.sessions.get('old') is None
    assert not current.exists()
    assert sum(path.exists() for path in backlog) == 3


@pytest.mark.asyncio
async def test_cron_retention_retries_failed_unlink_after_final_batch(owner, monkeypatch):
    from pathlib import Path

    runner, store, sessions_dir = owner
    seed(store, 'old')
    spill_dir = sessions_dir.parent / 'cache' / 'spillover'
    spill_dir.mkdir(parents=True)
    artifact = spill_dir / 'retired.txt'
    artifact.touch()
    pointer = _build_persisted_message(preview='preview', has_more=True, original_size=150000, file_path=str(artifact))
    seed_messages(store, 'old', {'role': 'tool', 'content': pointer, 'timestamp': time.time() - 10 * DAY})
    unlink = Path.unlink

    def fail_for_artifact(path, *args, **kwargs):
        if path == artifact:
            raise OSError('spillover unavailable')
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', fail_for_artifact)
        await tick(runner)

    assert store.sessions.get('old') is None
    assert artifact.exists()
    await tick(runner)
    assert not artifact.exists()


@pytest.mark.asyncio
async def test_cron_retention_rotates_past_held_media(owner, monkeypatch):
    import session_retention
    from gateway.session_ingress_media import native_inputs_root

    runner, store, _ = owner
    monkeypatch.setattr(session_retention, 'CRON_ARTIFACT_BACKLOG_LIMIT', 2)
    root = native_inputs_root()
    references = []
    for data in (b'a', b'b', b'c'):
        digest = hashlib.sha256(data).hexdigest()
        path = root / digest / 'image.png'
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        references.append({'path': str(path), 'sha256': digest, 'size': len(data)})
    references.sort(key=lambda ref: hashlib.sha256(ref['path'].encode()).hexdigest())
    held = [root / ref['sha256'] / 'image.png' for ref in references[:2]]
    free = root / references[2]['sha256'] / 'image.png'
    store.admissions.record_retired_media(references)
    seed(store, 'owner', source='telegram')
    seed_messages(store, 'owner', {'role': 'user', 'content': ' '.join(map(str, held)), 'timestamp': time.time()})

    seed(store, 'first')
    await tick(runner)
    assert free.exists()

    seed(store, 'second')
    await tick(runner)
    assert all(path.exists() for path in held)
    assert not free.exists()
