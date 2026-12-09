# TH1-3459 · Hermes v0.23.6 fleet port

- Local branch `base/v0.23.6` carries all 12 source commits through `679fd9662a9` above upstream `a6d60eda2aa`. Each source SHA is in its cherry-pick trailer.
- TH1-3202 was already upstream. Kept upstream's batched route and transcript cleanup, finished-close sweep, off-loop native recovery reads, and Windows job-preserving relaunch. Reused the fleet's generation-aware Desktop ticket lookup to keep TH1-3152 attach working.
- Python verification uses `scripts/hermes-python -m pytest`. The current run tests code head `b135aa59f1c` in four shards covering 23,110 collected cases across changed tests, gateway, updater, persistence and session tests.
- Earlier targeted runs recorded 19 passed for startup races, cron retention and outbound dispatch, and 379 passed, 40 skipped, 1 failed in the CLI and persistence batch. The CLI failure reproduced on upstream and the housekeeping timing test also failed in a combined upstream run.
- Desktop `pnpm exec vitest run --project electron --maxWorkers 1` on the four changed gateway test files passed 46. `node --test electron/desktop-log-writer.test.mts` passed 5. Electron TypeScript check and lefthook gates passed.
- Full-suite results and failure comparison are pending. Protected-home guards stayed enabled. Test and baseline snapshots use separate local Git metadata. The branch is local-only and no Hermes services were restarted.
