# TH1-2642 v0.23.4 port — VERIFICATION

Base `0f8a81f65f5` (`origin/base/v0.23.4`); head `4c8b2d7eea9`. Source: PR 4 (https://github.com/hteo1337/hermes-agent/pull/4) net product diff `57499e996fb..de1eaed04f2`. Implementation by a direct Codex job on gpt-6.2-sol; the dispatcher is frozen.

## Port

| Piece | Result |
| --- | --- |
| 1. Lazy local receipt restore | **Ported.** `gateway/session_local_startup.py` prepares only pending local input and interrupted durable closes. `gateway/session_local_adoption.py` and `gateway/session_local_recovery.py` drop the full boot scan and synchronous recovery. `gateway/session_viewer_close.py` preserves v0.23.4's startup orphan grace with compact activity reads and a mount only when the timer fires. `gateway/session_lifecycle.py` reads only route/target for the stale-route guard. `gateway/session_acp_lifecycle.py` and `gateway/run_runtime.py` filter ACP IDs and run shutdown stamps off-loop. |
| 2. SQLite policy metadata index | **Ported.** `persistence/sqlite/_policy_index.py` and `persistence/sqlite/_schema_ddl.py` build and query the partial expression index with guarded pre-index read support. Consumers are `persistence/sqlite/{authority/_local,authority/bindings,authority/_runtime_ends,conversation/_store/local,conversation/_store/retirement,gateway/_local_lineage}.py`, with contracts in `persistence/authority/bindings.py` and the matching reference fixture. |
| 3. Early control listener and off-loop stores | **Ported.** `gateway/run_bootstrap.py` and `gateway/control_socket.py` bind control before constructing the runner or opening launch persistence. Runtime handlers and ticket state publish after authority initialization. **v0.23.4 equivalent** for secondary open at `gateway/run_runtime.py:48` and `:86`. `hermes_cli/gateway_runtime.py` and `gateway_runtime_replace.py` protect a verified starting owner from the incompatible-owner replacement path. |
| 4. Durable viewer-close recheck | **Ported.** `gateway/session_local_startup.py:132` rereads durable records after preparation. `gateway/session_viewer_close.py` also verifies the recovered record before resolving unknown input. The existing viewer revision and pending-operation identity checks remain in the publication path. |
| 5. Desktop ticket retry and redial | **Ported.** `apps/desktop/electron/{local-gateway.ts,local-gateway-python.ts,local-gateway.test.ts}` and `hermes_cli/{gateway_client.py,gateway_runtime_discovery.py}` distinguish a complete pre-mint stale refusal from a lost reply. The fixtures cover one submission and zero endpoint forgets on a lost reply, and `old, old, new` after rebinding. |
| 6. Explicit prune committed IDs | **Ported.** `persistence/sqlite/housekeeping/maintenance.py` derives IDs from the committed transaction result. `gateway/session_prune.py` retains those IDs across post-commit cleanup failure, retires their live state and propagates the cleanup exception. `persistence/core/artifacts.py` and `session_retention.py` apply the transcript basename guard. |

## Existing overlaps and intentional omissions

- `agent/deadline.py:245` and `:287` already implement loop-first blocked-loop dumps and capture the loop thread. All PR 4 deadline hunks are covered there.
- `gateway/control_socket.py:240` and `gateway/control_dispatch.py:11` already own the startup/request executors. The handler-publication hunk is ported. The old bootstrap's second handler wrapper is superseded by publishing the runtime handler map after authority initialization. The old synchronous launch-store pin becomes unnecessary because runner construction itself runs in a worker. Secondary opening uses the v0.23.4 scoped persistence path.
- `hermes_cli/mem_trim.py:167` already guards non-glibc. `tests/hermes_cli/test_mem_trim.py:41` covers the unsupported allocator. The PR 4 doc and young-generation-only glibc collection hunks and their test expectations are omitted because v0.23.4 distinguishes explicit full pressure collection, hot-path `collect=False`, and the separately gated idle collection.
- `gateway/session_authority.py:1559` keeps v0.23.4's private, off-loop recovery before registration. Its reworked callee is compact. PR 4's old initializer removals, synchronous helper split and direct raw SQL API are superseded by the existing prepare/publish coordinator and persistence interface. The adoption worker hunk is already present at `gateway/session_local_adoption.py:56`. The two async recovery mock hunks are already represented at `tests/gateway/test_run_runtime_hot_serve_cleanup.py:86` and `:218`, and `tests/gateway/test_startup_recovery_parks_profile.py:138`.
- `gateway/run_runtime.py:687` retains v0.23.4's off-loop native binding preparation and receiving-bot reconstruction in place of PR 4's raw SQLite query and simpler adapter lookup. The empty-pending shortcut and LOCAL exclusion are ported.
- `gateway/session_mutations.py:451` and `gateway/session_local.py:144` already release a live local route's adapter policy/source. `gateway/session_retirement.py:144` does the same for retired routes. PR 4's blanket map removals would bypass v0.23.4's source identity and detached-route rules.
- The old `hermes_state_*.py` schema, lineage and retirement hunks were translated to the SQLite backend. The old `deleted_ids` out-argument and inline file/media hooks are superseded by the committed `PruneResult` and v0.23.4's separate cleanup call.
- Desktop linked-profile test hunks in `local-gateway-ticket-identity.test.ts` are formatting only. The existing fixture already expects a single mint. The bootstrap test's historical clock monkeypatch is omitted because starting-owner expiry is absent.
- The PR 4 `starting_payload` helper is inlined in the v0.23.4 discovery and replacement paths. A verified owner reporting `starting` is protected even with a legacy runtime stamp. Ensure preserves `starting/deadline`. Starting-owner expiry, claims, stop/replacement and scheduled cron retention are absent from this port.

## PR 4 Python test locations

These 25 paths retain their names in v0.23.4.

Absent by design: starting-owner replacement, expiry or claim, and scheduled cron retention.

## Review (security lane, gpt-6.2-sol, separate worktree)

| Round | Head | Result |
| --- | --- | --- |
| Adversarial review | `c17c1d5b104` | REQUEST_CHANGES. Four BLOCKING: (1) an orphan timer handle pinned a closed session; (2) an idle receipt to a compression-ended transcript got no startup orphan timer; (3) SQLite and the JSON reader disagreed on duplicate `entry.session_id`; (4) contract tests called the removed `boot_session_ids`. One NON-BLOCKING, pre-existing: dump glob prefix ownership. Port-map check: pieces 3–6 correct, 1–2 incorrect. |
| Confirm 1 | `d1f8050a3be` | 1, 2 and 4 RESOLVED; 3 NOT RESOLVED (receipt skipped when the last duplicate's target is deleted). REQUEST_CHANGES. |
| Confirm 2 | `46c04fd9df2` | All four RESOLVED, no new BLOCKING. **VERDICT: APPROVE**. |
| Confirm 3 | `4c8b2d7eea9` | Test-only lazy-contract adaptations keep the v0.23.4 checks; no BLOCKING. **VERDICT: APPROVE**. |

Fix mapping: (1) `gateway/session_viewer_close.py:257`; (2) `persistence/sqlite/_policy_index.py:69`, `persistence/sqlite/authority/_local.py:192`, `gateway/session_viewer_close.py:245`; (3) `persistence/sqlite/conversation/_store/local.py:29` restores v0.23.4's prefix scan using the shared `decode_policy_receipt`; (4) `tests/contracts/authority/test_caller_gap_authority_contract.py:262`. The single new test function is `tests/persistence_sqlite/authority/test_terminal_retirement.py:225` (both duplicate directions, indexed and pre-index).

## Tests (isolated `HOME`/`HERMES_HOME`/`HERMES_RUNTIME_DIR`, `scripts/run_tests.sh -j 1`)

| Run | Scope | Result |
| --- | --- | --- |
| Base `0f8a81f65f5` | 46 files | 598 passed, 17 skipped, 0 failed |
| Base | 17 extra files | 257 passed, 16 skipped |
| Base | 3 receipt-schema/env files | 19 passed, 3 failed (`test_session_client_env.py`, environment PATH) |
| Base | `test_branch_secondary_profile_origin.py` | 1 passed |
| Base | Desktop `electron/local-gateway` | 58 passed, 1 skipped |
| Head `46c04fd9df2` | 81 files | 1,247 passed, 5 failed, 39 skipped (465.0 s). 3 are the base failures; 2 were stale eager-mount assertions |
| Head `4c8b2d7eea9` | 4 re-run files after adapting those assertions | 20 passed, 3 failed (the same base failures) |
| Head | Desktop `electron/local-gateway` | 60 passed, 1 skipped |

Net head: 82 files, 1,250 passed, 3 failed (pre-existing on base), 39 skipped. Ruff and `git diff --check` clean.

## Real path (isolated HERMES_HOME, real `gateway.run.main()`, 10,000 local receipts, about 1.1 GB fixture, fresh pre-index fixture per side)

| Side | first identify | ready | RSS at ready | mounted local sessions |
| --- | --- | --- | --- | --- |
| Base `0f8a81f65f5` | 23,868 ms | 43,381 ms | 2,679,168 KiB | 10,000 |
| Port `46c04fd9df2` (product-final) | 1,526 ms | 5,362 ms | 225,872 KiB | 0 |

The probe (`seed.py`, `boot.py`) is kept out of the tree. It signals only its own child and never touches `~/.hermes`.
