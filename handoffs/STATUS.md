# TH1-3459 · Hermes v0.23.6 fleet port

- Verified code head `1c919e7b557` on local `base/v0.23.6` against detached `a6d60eda2aa`. All 12 fleet commits are accounted for. The duplicate TH1-3202 behavior was already upstream.
- `scripts/run_tests.sh -j 7 --file-retries 0 --file-timeout 600 --files-from <manifest> -- -q --tb=short` ran 261 file pairs and 9 port-only files in matched Python environments.
- The initial `fe31e780b3f` comparison found 2 fail/pass mismatches. The SQLite holder-scan case failed on both trees when repeated. The interrupted-update import-order regression was fixed in `1c919e7b557` with lefthook passing. The final delta is 0.
- The interrupted-pull file reran on both trees with 37 passed, 1 pre-existing failure and 2 skipped each. The repaired case passed on both trees.
- The final comparison has 142 failures or errors reproduced on v0.23.6, including updater Git fixtures, session-client environment tests, the launchd mock and SQLite maintenance tests. Two startup guardian cases absent on v0.23.6 still hit macOS process-group permission errors.
- The empty `~/.paseo/worktrees/.th1-3459-verification/regression-delta-final.txt` records the final delta. Per-case outcomes and runner logs are under `final-pair/` in that directory. Delivery is local only.
