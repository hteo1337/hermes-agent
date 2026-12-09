# TH1-3459 · Hermes v0.23.6 fleet port

- Local `base/v0.23.6` carries all 12 source commits through `679fd9662a9` above upstream `a6d60eda2aa`, with cherry-pick trailers in source order. The shared v0.23.4 refs advanced separately during the port.
- TH1-3202 was already upstream. Preserved v0.23.6's batched route and transcript cleanup, finished-close sweep, off-loop native recovery reads, and Windows job-preserving relaunch. Reused the fleet's generation-aware Desktop ticket lookup for TH1-3152.
- `scripts/hermes-python -m pytest` collected 23,110 cases across changed tests, gateway, updater, persistence and session tests. Five shards are running on `834691d6b5d`. The test-only delta at `2cec52dc8ec` passed 28 with 1 platform skip. All three live-fixture API daemon cases passed on the port and baseline.
- The CLI and persistence batch recorded 379 passed, 40 skipped, 1 failed. That CLI failure and five order-dependent relay failures reproduced on detached upstream. Earlier startup-race, retention and outbound verification passed 19.
- Desktop `pnpm exec vitest run --project electron --maxWorkers 1` passed 46. `node --test electron/desktop-log-writer.test.mts` passed 5. Electron type check and lefthook gates passed.
- Broad verification is pending. Logs are in `~/.paseo/worktrees/.th1-3459-verification/`. Test and baseline snapshots use separate local Git metadata and protected-home guards remain enabled. The delivery is local-only and no Hermes services were restarted.
