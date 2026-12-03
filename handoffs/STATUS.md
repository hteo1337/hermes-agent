# TH1-2664 status
- Round 1 fixes are in the `dispatch/TH1-2664` worktree on `68031271adf` for PR #9. The lead owns the commit and review follow-up.
- Legacy same-key resets stay whole. Multiplex retirement strips both default aliases from runtime, SQLite, and the mirror, and the current importer fences both.
- Round 2 retries bounded artifact cleanup on empty cron ticks and persists a cursor per queue so held media cannot starve the backlog. Both regressions reproduced on `dc48cc4abc3`. Manual prune still preserves transcripts on media failure.
- All four regressions fail on the original HEAD and pass in the fixed related run. The manual failure regression also passes on the pre-feature base.
- The multiplex probe retired the legacy alias and reclaimed its fence. Both fixed and base cold starts loaded only the Telegram fallback route.
- Related runs reported 799 and 28 passes, one skip, and five known sandbox failures (four loopback binds and one guarded child kill). All 12 cron and idle-task checks passed in a serial rerun with retries disabled.
- Verification commands and output are under `.th1-2664-scratch/round1-*`. The design and operating limits are in `DESIGN-TH1-2664.md`.
