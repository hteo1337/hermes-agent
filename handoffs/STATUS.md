# TH1-2663 STATUS
- Security lane · dispatch/TH1-2663 · PR hteo1337/hermes-agent#8 · uncommitted changes on 6fed3d0376f.
- Confirmation round 2 (01a23c9a-b821-7f52-9908-e67b7e946f0a) · timed-out launchd bootout now checks registration and attempts restoration within the caller deadline when the job is unloaded.
- Generated inline launchers mark classification for default and custom payloads. Bootstrap consumes the marker before launch preparation and still arms legacy inline CLI commands. Service verification accepts the preceding generated format.
- Both regressions failed on 6fed3d0376f and passed with the fixes. The existing legacy inline test still exits by SIGALRM. Ruff 0.15.22 passed on all changed Python files.
- The 62-file sandbox run recorded 788 passed, 19 failed, 4 errors, and 106 skipped. All nine known failures reproduced. The other ten failures and four errors match the preceding sandbox run by test ID. The native runner hit a sandbox permission error.
- Evidence lives in .th1-2663-scratch/fix4-{red,focus,suite,ruff}.log. DESIGN is 249 lines. The lead commits and re-engages the reviewer. Live service and WSL rollout checks remain.
