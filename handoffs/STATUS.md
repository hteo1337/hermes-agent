# TH1-2662 STATUS
- Done: guarded `gateway restart --detach --expected-owner PID START_TIME`; Desktop passes the stale snapshot identity and fails closed on old CLIs. PR 7 against base/v0.23.4.
- Head before this note: b2c3ec8d173 (round 4: launchctl/systemctl probe failure exits 8 before any marker).
- Review: Sol gpt-6.2-sol APPROVE on b2c3ec8d173; security-auditor PASS. Sol finding 1 (Desktop follow-up `ensure`) split to TH1-3142.
- Verification: run_tests.sh 12 files 212 passed / 9 failed / 14 skipped, the 9 identical on bc4973d520b (home-I/O guard); vitest electron 60 passed / 1 skipped; isolated real path wrong fingerprint exit 8 zero stops, match exit 0 PID 76159 -> 81689. Live gateway untouched.
- Next: Teo merges (security lane). Then deploy to m5, m4, studio, WSL, rebuild m5 Desktop, remove worktree and branch.
- Open: macOS check-to-kill PID-reuse window stays documented, not closed.
