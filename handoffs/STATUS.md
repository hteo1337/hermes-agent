# TH1-2663 STATUS
- Security lane · dispatch/TH1-2663 · PR hteo1337/hermes-agent#8 · working changes on c9756a6fecf · base 5a21c09f8d3.
- Both remaining blockers from Sol confirmation thread 01a23c5b-808a-7163-a8df-821865c3145f addressed. Legacy inline launchers arm before launch preparation and adopt a live exported timer without extending it.
- Ensure bounds launchd and systemd refresh waits. Less than two seconds left returns deadline before a refresh. Launchd reserves a second for bootstrap and reports failed restoration after bootout. Ensure defers refresh while it sees a live gateway PID to avoid terminating its own launchd coalition.
- Both requested regressions failed on c9756a6fecf with the new tests overlaid and passed with the fixes. Ruff 0.15.22 passed on changed Python files and the 62-file list. The focused service refresh/bootstrap suite passed all 12 tests.
- Final 62-file run recorded 786 passed, 19 failed, 4 errors, 106 skipped. Failures match the seven base, two worktree git-dir guards, and ten additional sandbox baseline cases. The four teardown errors also match the sandbox baseline.
- Logs under .th1-2663-scratch include fix3-red.log, fix3-suite-final.log, and fix3-ruff.log. Temporary runner changes for scratch placement and sandbox-denied process census were restored.
- Changes are uncommitted as requested. The lead commits and re-engages the reviewer. Live service verification and WSL activation/retry remain rollout checks.
