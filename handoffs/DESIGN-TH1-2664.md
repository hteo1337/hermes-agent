# TH1-2664 · Ended cron session retention

## Mechanism

Set `sessions.cron_retention_days: 7` to enable it. The default is `null`.
Only positive whole numbers enable the pass. It runs on the existing hourly
gateway state maintenance tick, independently of `sessions.auto_prune`.
At 128 session rows per hour, a quiet gateway can remove up to 3,072 per day.

The gateway schedules a tracked mutation with its live authority. The prune
runs in a worker thread and reuses the manual prune transaction, retirement
receipts, and post-commit artifact cleanup. The scheduler skips draining
owners and profiles whose route and session stores cannot safely participate
in the same SQLite transaction. Supported homes are a standalone profile and
the default launch profile of a multiplexed gateway.

## Safety and regressions

1. **Retry floor.** The same cutoff, now minus the greater of the configured
   duration and `RETRY_HORIZON_S`, gates both `ended_at` and last activity.
   Activity uses the existing newest-message-aware SQL. The integration
   fixture has separate cases for a recently ended session and a recently
   active one, with retention set to one day.
2. **Artifact ownership.** The delete transaction records spill and media
   candidates before dropping transcript pointers. The manual prune
   collector checks surviving references before unlinking. The integration
   fixture deletes an exclusive spill and preserves a shared one. The
   transaction returns the artifact candidate keys for the deleted sessions.
   A nonempty pass collects those candidates plus up to 128 older entries
   per media and spillover queue. Empty passes skip artifact collection.
3. **Live state.** The committed IDs go back to the owner loop before the
   cleanup hook or collector can raise. The owner retires the routing cache,
   policies, and runtime state. Transcript removal runs in a `finally`
   block so a media collection exception cannot skip it. The failure test
   verifies committed deletion, retirement of route and cached runtime
   state, and transcript removal after an injected media error. Manual prune
   still leaves transcripts when media collection raises.
4. **Route revival.** After the deletion SQL succeeds, but before commit,
   the worker atomically strips just the selected IDs' routes from the
   existing mirror. It holds the routing save lock through commit. The
   attempt rolls back if the lock is busy or if reading or writing the
   mirror fails. Save generations filter pre-retirement snapshots through
   the SQLite and JSON fallback paths, even when the expiring fence is gone.
   The integration test delays a snapshot, exercises the JSON fallback,
   ages out and reclaims the fence, then opens a fresh SessionStore.
5. **Fallback preservation.** The scrub edits the existing mirror directly.
   It preserves metadata and all other IDs, including a Telegram route that
   has no session row. With a shared index, runtime, SQLite, and mirror
   retirement cover both default namespaces, `main` and `default`. The current
   importer honors own-session fences for both. The base importer relies on
   removal of both aliases from the mirror and SQLite.
6. **Bounded writes.** A pass deletes at most 128 session rows, with
   independent 128-entry budgets for each legacy tombstone stamp queue,
   admission and worker expiry queue, and session and route fence expiry
   queue. Admission expiry also removes its result and identity keys.
   The regression sets the cap to two and verifies that three of five
   eligible rows and three of five expired worker tombstones remain.

Eligibility and guard checks run inside the write transaction. Live or
unknown work, active automation, turn leases, compression locks, open and
pinned rows all block selection. Reset edges, including legacy markerless
same-key resets, compression edges, and policy receipt membership are
combined before budgeting, so an ineligible or oversized
lineage remains whole. Archived status does not affect eligibility. Local
policy receipts leave with the rows. Compact terminal retry evidence follows
the existing separate expiry rules.

## Rollback

Base `c8e9e672b09` imports a mirror entry when its route key is missing
from SQLite and its retirement fence is absent. It accepts a missing session
row, which is necessary for real JSON fallback. Therefore an importer-only
fix would revive the route on downgrade. This implementation changes the
data the base reads and uses the existing schema and retirement marker format.
A downgrade keeps the remaining data, cannot restore the pruned transcripts,
and stops applying the new retention key.

The prior v0.23.3 canary `b9b36c93375` and RC `caafe5389ae` have
byte-identical `SessionStore`, mirror importer, route retirement SQL, and
store-open code. The base DDL adds a policy expression index, with no table
layout change in that diff. The actual base importer opened the swept store
after expiry. A second probe used the RC DDL and the byte-identical route
reader and also imported only Telegram fallback. A missing promisor object
and blocked DNS prevented a full RC startup.

## Limits

The caps bound selected sessions, older artifact candidates, and tombstone
entries. Eligibility, receipt and route scans, reference checks, transcript
size, and the mirror rewrite still depend on store size. This feature frees SQLite pages for reuse and does
not run VACUUM or close stale open sessions.

SQLite and the mirror cannot share a filesystem transaction. A process
failure between mirror replacement and SQLite commit can leave an ended
cron route missing from the mirror even though its session and receipt
survive in SQLite. An interruption after commit can leave per-session
transcript files, as with manual prune. Spill and media candidates survive
the commit. The mirror uses the repository's file fsync and best-effort
directory fsync. Concurrent writers outside the gateway's routing ownership
and restores of an older backup fall outside this guarantee.

## Verification

The standalone scenario used a temporary HOME, HERMES_HOME, and runtime.
It called `gateway.run._housekeeping_state_db_maintenance` on a worker
thread against a live owner loop and real SessionStore and SQLite handles,
then started fresh importers. The fixture did not start a system service.

- Sessions and local policy receipts each went from 10 to 9.
- The old transcript, its exclusive spill, and its SQLite and mirror routes
  were removed. The shared spill and nine protected or out-of-scope
  sessions remained.
- The retired ID's fence went from 1 to 0 on the next pass with an aged
  timestamp. Current and base restarts both loaded only the rowless Telegram
  fallback route. The base saw zero SQLite routes to the deleted ID. A
  positive control restored the stale mirror entry in a copy of that home
  and the base imported it, confirming the test can detect revival.
- The integration regression fails on base at the assertion that the old
  session was removed.

The real-path commands used the regression's seed and sweep scenario and
separate processes for the two cold starts. From the working directory:

```sh
probe=$(cat .th1-2664-scratch/probe-root)
py=$PWD/.th1-2664-scratch/tvenv/bin/python
export HOME="$probe/acct" HERMES_HOME="$probe/telegram-home" HERMES_RUNTIME_DIR="$probe/runtime-telegram"
(cd "$probe/final" && PYTHONPATH=$PWD "$py" "$probe/seed-and-sweep.py")
(cd "$probe/final" && PYTHONPATH=$PWD "$py" "$probe/restart.py")
(cd "$probe/base" && PYTHONPATH=$PWD "$py" "$probe/restart.py")
```

The runner wrapper redirected per-file scratch from `/var/tmp` to
`/private/tmp` and allowed the pytest teardown reaper to return if the
sandbox rejected process enumeration. Test process groups and the
live-system guard stayed enabled. Logs and cold-start probe scripts are
under `.th1-2664-scratch` and the directory in its `probe-root` file.

The 66-file selection plus serial reruns of coordination and secondary routing yielded 769 passes and one skip. Five sandbox-blocked cases reproduced on unmodified base (four
loopback binds and one guarded child kill). The additional SQLite prune and
owner CLI checks added 21 passes. The three cron regressions passed again
with the final Telegram fallback fixture.

Round 1 repeated the real-path probe with multiplex routing and an
`agent:default:local:old` route. After expiry, both the fixed and base cold
importers saw nine sessions, nine local policies, zero old SQLite routes,
and only the Telegram fallback route. The seed script and log are
`.th1-2664-scratch/round1-sweep.py` and `.th1-2664-scratch/round1-probe.log`.
All four round 1 regressions failed on `68031271adf` and passed with the fixes.
Verification commands and sandbox exceptions are recorded in `STATUS.md`.
