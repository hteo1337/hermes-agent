# TH1-2642 v0.23.4 port — STATUS

- Done: PR 4's six remaining backend pieces ported onto `base/v0.23.4` (`0f8a81f65f5`); this branch supersedes PR 4. Head `4c8b2d7eea9`.
- Assumption: the brief said fork `main`, but `main` (`b6322901664`) is stale; the installed v0.23.4 line is `base/v0.23.4`, so the branch is cut from and targets it.
- Review: gpt-6.2-sol adversarial review found 4 BLOCKING; all fixed; same reviewer VERDICT: APPROVE on `46c04fd9df2` and on the final test-only head `4c8b2d7eea9`.
- Verification: 82 Python files 1,250 passed / 3 failed / 39 skipped (the 3 fail identically on base); Desktop 60 passed / 1 skipped. Real boot on 10k receipts: ready 43.4 s -> 5.4 s, RSS 2.6 GB -> 221 MB.
- Next: Teo reviews, merges and installs (security lane). Not merged, not installed, no service restarted.
- Out of scope (filed): TH1-2662 Desktop restart race, TH1-2663 hung-start recovery, TH1-2664 cron retention.
- Open: `tests/gateway/test_session_client_env.py` (3 tests) fails on base and head when the test interpreter's venv `bin` precedes the client PATH; pre-existing, not touched.
