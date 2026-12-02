"""SQLite-maintained metadata projection for private local policy receipts."""

import json

POLICY_PREFIX = 'gateway.local_policy.v1:'
_INDEX = 'idx_state_meta_local_policy'
_POLICIES = f"key GLOB '{POLICY_PREFIX}*' AND json_valid(value)"
_LINEAGE_LENGTH = "json_array_length(value, '$.lineage')"
_TARGET = "json_extract(value, '$.entry.session_id')"
_ROUTE = "json_extract(value, '$.route')"
_SOURCE = "json_extract(value, '$.policy.source')"
_SUMMARY = f"""json_object(
    'session_id', json_extract(value, '$.session_id'),
    'lineage', json_extract(value, '$.lineage'),
    'route', {_ROUTE},
    'entry', json_object('session_id', {_TARGET}),
    'request_id', json_extract(value, '$.request_id'),
    'source', {_SOURCE})"""

# Existing stores build this index on their first writable open.
POLICY_INDEX_SQL = f"""
CREATE INDEX IF NOT EXISTS {_INDEX}
    ON state_meta (key, {_LINEAGE_LENGTH}, {_SUMMARY}, {_TARGET}, {_ROUTE}, {_SOURCE})
    WHERE {_POLICIES};
"""


def decode_policy_receipt(raw):
    receipt = json.loads(raw)
    if not isinstance(receipt, dict):
        raise ValueError('invalid receipt')
    return receipt


def _indexed_meta(conn):
    has_index = conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='index' AND name=?", (_INDEX,),
    ).fetchone()
    # Read-only callers can open a store before its first writable upgrade.
    return f'state_meta INDEXED BY {_INDEX}' if has_index else 'state_meta'


def policy_summaries(conn, *, multi_segment=False):
    """Stream metadata without reading policy bodies on an upgraded store."""
    where = f'{_POLICIES} AND {_LINEAGE_LENGTH} > 1' if multi_segment else _POLICIES
    for key, raw in conn.execute(f'SELECT key, {_SUMMARY} FROM {_indexed_meta(conn)} WHERE {where}'):
        yield key, json.loads(raw)


def policy_summary(conn, session_id):
    row = conn.execute(f'SELECT {_SUMMARY} FROM {_indexed_meta(conn)} WHERE {_POLICIES} AND key=?',
                       (POLICY_PREFIX + session_id,)).fetchone()
    return json.loads(row[0]) if row is not None else {}


def _safe_expression(table, expression):
    if table == 'state_meta':
        return f'CASE WHEN json_valid(value) THEN {expression} END'
    return expression


def policy_ids_for_source(conn, source):
    table = _indexed_meta(conn)
    source_field = _safe_expression(table, _SOURCE)
    return [key[len(POLICY_PREFIX):] for (key,) in conn.execute(
        f'SELECT key FROM {table} WHERE {_POLICIES} AND {source_field} = ?', (source,))]


def orphan_policy_targets(conn, last_active_sql):
    """Project open targets and compression parents for startup orphan handling."""
    table = _indexed_meta(conn)
    target = _safe_expression(table, _TARGET)
    source = _safe_expression(table, _SOURCE)
    return conn.execute(
        f'SELECT key, s.ended_at IS NOT NULL, '
        f'CASE WHEN s.ended_at IS NULL THEN {last_active_sql} END '
        f'FROM {table} JOIN sessions s ON s.id = {target} '
        f"WHERE {_POLICIES} AND (s.ended_at IS NULL OR s.end_reason = 'compression') AND {source} IS NOT 'acp'")


def moved_policy_targets(conn):
    """Receipt IDs and current targets whose stored routes were moved."""
    table = _indexed_meta(conn)
    target = _safe_expression(table, _TARGET)
    route = _safe_expression(table, _ROUTE)
    return {key[len(POLICY_PREFIX):]: (target, source) for key, target, source in conn.execute(
        f'SELECT key, s.id, s.source FROM {table} JOIN sessions s ON s.id = {target} '
        f'WHERE {_POLICIES} AND s.session_key IS NOT NULL AND s.session_key IS NOT {route}')}
