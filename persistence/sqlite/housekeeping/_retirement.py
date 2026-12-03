"""The reclaim of aged-out deletion tombstones the prune runs inside its deleting transaction, a module function on the
open connection. The deletion fence itself is the conversation store's (``conversation._store.retirement``)."""

from __future__ import annotations

import json
import time

from ..conversation._store.retirement import RETIRED_PREFIX
from ..conversation._store.terminal import ADMISSION_PREFIX, RESULT_PREFIX, WORKER_PREFIX, identity_key
from ..gateway._routes import _EXPIRED, RETRY_HORIZON_S, ROUTE_FENCE_PREFIX

__all__ = ["prune_retired_tombstones"]


def prune_retired_tombstones(conn, older_than=RETRY_HORIZON_S, *, limit=None):
    """Reclaim deletion tombstones retired more than *older_than* seconds ago: the terminal admission
    with its identity pointer and compacted result, terminal workers and a sweep's (``expires``)
    retired-session marker or shared routing fence. A user delete's marker is the deletion fence itself and is never
    reclaimed: it holds only ``retired_at``, and without it a deleted id could be recreated,
    re-admitted or reissued as a Bot Chat generation.
    Tombstones written before ``retired_at`` existed are stamped now and age from this pass."""
    now = time.time()
    cutoff = now - older_than
    missing_stamp = "json_valid(value) AND json_extract(value, '$.retired_at') IS NULL"
    expires = _EXPIRED + " AND json_extract(value, '$.expires')"
    # Bound each independent queue so a backlog of one kind cannot starve the others.
    budget = -1 if limit is None else limit
    for prefix in (ADMISSION_PREFIX, WORKER_PREFIX):
        conn.execute(
            "UPDATE state_meta SET value=json_set(value, '$.retired_at', ?) WHERE key IN ("
            f"SELECT key FROM state_meta WHERE key GLOB ? AND {missing_stamp} ORDER BY key LIMIT ?)",
            (now, prefix + '*', budget))
    for key, raw in conn.execute(
        f"SELECT key,value FROM state_meta WHERE key GLOB ? AND {_EXPIRED} ORDER BY key LIMIT ?",
        (ADMISSION_PREFIX + '*', cutoff, budget),
    ).fetchall():
        row = json.loads(raw)
        conn.execute('DELETE FROM state_meta WHERE key IN (?,?,?)', (key, RESULT_PREFIX + row['admission_id'],
                     identity_key(row['principal_id'], row['target_session_id'], row['request_id'])))
    for prefix, predicate in ((WORKER_PREFIX, _EXPIRED), (RETIRED_PREFIX, expires), (ROUTE_FENCE_PREFIX, expires)):
        conn.execute("DELETE FROM state_meta WHERE key IN ("
                     f"SELECT key FROM state_meta WHERE key GLOB ? AND {predicate} ORDER BY key LIMIT ?)",
                     (prefix + '*', cutoff, budget))
