"""``session.prune``: the owner runs `hermes sessions prune` for its own store.

The CLI computes the filters and shows the preview from a read-only view; the delete itself is
this owner's write, through the same ``prune_sessions`` / ``retire_prunable`` path housekeeping
uses (busy sessions and the logical owner of a retained reset child are skipped). A CLI writing
the store under a live gateway would be a second writer, so it never does.
"""
import asyncio
import logging
from pathlib import Path

from persistence.core.errors import AuthorityRefusal

_SCALARS = (type(None), bool, int, float, str)


def _filters(raw):
    from persistence.housekeeping.maintenance import PRUNE_FILTER_NAMES
    if (not isinstance(raw, dict) or set(raw) - (PRUNE_FILTER_NAMES | {'older_than_days'})
            or not all(isinstance(value, _SCALARS) for value in raw.values())):
        raise AuthorityRefusal('invalid_params')
    return dict(raw)


async def prune(connection, ref, params):
    authority, actor = connection.authority, connection.actor
    # Store-wide deletion across every principal's rows: the local operator only (a ticket from
    # this host's private control socket), never a remote or browser grant.
    if not connection.native_owner or 'session:operator' not in actor.capabilities:
        raise AuthorityRefusal('permission_denied')
    if actor.profile_id != authority.profile_id:
        raise AuthorityRefusal('profile_mismatch')
    never_active = params.get('never_active_days')
    if ('filters' in params) == (never_active is not None) or (
            never_active is not None and (isinstance(never_active, bool) or not isinstance(never_active, (int, float))
                                          or never_active < 0)):
        raise AuthorityRefusal('invalid_params')
    filters = _filters(params['filters']) if 'filters' in params else None
    authority._require_admission_open()
    from gateway.session_runtime_workers import track_mutation
    task = track_mutation(authority, _apply(authority, filters, never_active))
    return await asyncio.shield(task)


async def _apply(authority, filters, never_active):
    from hermes_constants import get_hermes_home
    from gateway.session_ingress_media import native_inputs_root
    from gateway.session_mutations import retire_live_sessions
    from gateway.session_persistence import authority_persistence
    from persistence.housekeeping.maintenance import PruneCriteria
    from session_retention import after_sessions_removed
    store = authority_persistence(authority)
    # Same transcript dir the CLI's local prune unlinks under (dispatch runs in the owner's scope).
    sessions_dir = Path(get_hermes_home()) / 'sessions'
    media_root = str(native_inputs_root())

    def prune_never_active():
        outcome = store.routing.prune_never_active(older_than_days=float(never_active), media_root=media_root)
        if outcome.deleted_ids or outcome.sessions_skipped:  # the delete ran: its post-commit work follows
            single = len(outcome.deleted_ids) == 1 and not outcome.sessions_skipped
            after_sessions_removed(store, store.scope.profile_dir, outcome.removed_ids, reason='delete',
                                   primary=outcome.deleted_ids[0] if single else None, sessions_dir=sessions_dir)
            store.routing.sweep_routing_entries_for_sessions(outcome.deleted_ids)
        return outcome

    def prune_sessions():
        bounds = {key: filters[key] for key in ('older_than_days', 'source') if key in filters}
        criteria = PruneCriteria(**{key: value for key, value in filters.items() if key not in bounds})
        outcome = store.maintenance.prune_sessions(
            **bounds, criteria=criteria, exclude_active_write_guards=True, media_root=media_root)
        return outcome

    if filters is None:
        outcome = await asyncio.to_thread(prune_never_active)
        retire_live_sessions(authority, list(outcome.deleted_ids))
        return {'deleted': outcome.sessions_deleted, 'routing_deleted': outcome.routing_entries_deleted,
                'skipped': outcome.sessions_skipped}

    outcome = await asyncio.to_thread(prune_sessions)
    try:
        await asyncio.to_thread(after_sessions_removed, store, store.scope.profile_dir, outcome.deleted_ids,
                                reason='prune', sessions_dir=sessions_dir)
    except BaseException:
        try:
            retire_live_sessions(authority, list(outcome.deleted_ids))
        except Exception:
            logging.getLogger(__name__).exception('Failed to retire committed prune sessions')
        raise
    retire_live_sessions(authority, list(outcome.deleted_ids))
    return {'deleted': outcome.count}


CRON_PRUNE_BATCH_SIZE = 128


async def run_scheduled_cron_prune(runner, days):
    """Run on the owner loop; the bounded database write and artifact cleanup run off-loop."""
    import time
    from hermes_constants import get_hermes_home, profile_name_for_home
    from gateway.session_authorities import authority_for_home
    from gateway.session_ingress_media import native_inputs_root
    from gateway.session_mutations import retire_live_sessions
    from gateway.session_persistence import authority_persistence
    from gateway.session_runtime_workers import track_mutation
    from persistence.authority.vocabulary import RETRY_HORIZON_S
    from persistence.housekeeping.maintenance import PruneCriteria
    from persistence.gateway.routing import DEFAULT_ROUTE_NAMESPACES
    from session_retention import after_cron_prune

    authority = authority_for_home(runner, get_hermes_home())
    if authority is None or getattr(authority, 'retiring', False) or getattr(runner, '_draining', False):
        return
    store = authority_persistence(authority)
    routes = runner.session_store
    routing_store = routes._routing_persistence
    # The route and session retirement must share one SQLite commit. A multiplexed
    # secondary has a separate owner DB and cannot participate in this transaction.
    if routing_store is None or routing_store.scope != store.scope:
        return

    shared_index = getattr(routes.config, 'multiplex_profiles', False)
    if shared_index and profile_name_for_home(store.scope.profile_dir) not in (None, 'default'):
        return  # A named launch can also use its named namespace in legacy routes.

    cutoff = time.time() - max(days * 86400, RETRY_HORIZON_S)
    media_root = str(native_inputs_root())

    def prune(strip_mirror):
        return store.maintenance.prune_sessions(
            older_than_days=None, source='cron',
            criteria=PruneCriteria(last_active_before=cutoff, ended_before=cutoff),
            exclude_active_write_guards=True, media_root=media_root,
            batch_size=CRON_PRUNE_BATCH_SIZE, routing_namespaces=DEFAULT_ROUTE_NAMESPACES if shared_index else None,
            before_commit=strip_mirror)

    async def apply():
        outcome = await asyncio.to_thread(routes.commit_cron_prune, prune)
        if outcome.deleted_ids:
            routes.retire_runtime_sessions(outcome.deleted_ids, launch_routes_only=shared_index)
            retire_live_sessions(authority, outcome.deleted_ids, routes_already_retired=True)
            logging.getLogger(__name__).info("Cron retention pruned %d ended sessions", outcome.count)
            await asyncio.to_thread(
                after_cron_prune, store, store.scope.profile_dir, outcome, sessions_dir=routes.sessions_dir)

    await asyncio.shield(track_mutation(authority, apply()))
