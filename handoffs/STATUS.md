# TH1-2664 status
- Branch `dispatch/TH1-2664` is based on `c8e9e672b09`. The implementation and tests are in the worktree for the lead's commit.
- Opt in with `sessions.cron_retention_days: 7`. The hourly pass has a seven-day minimum and deletes up to 128 complete eligible cron session rows.
- The worker commits session and policy retirement after removing targeted mirror routes. The owner retires live state before artifact cleanup.
- Temporary-home housekeeping reduced sessions and local policies from 10 to 9 each. After expiry, the modified and base importers kept the Telegram fallback route and did not revive the deleted route.
- Verification gave 769 passes, one skip, and five sandbox blocks reproduced on base across 66 files. Another 21 prune and CLI checks passed. The new regression fails on base as expected.
- See `DESIGN-TH1-2664.md` for the supported profiles, previous-release source comparison, and filesystem crash limits.
- Lead handoff covers the commit, review, and rollout.
