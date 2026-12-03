# TH1-2663 STATUS
- Security lane · dispatch/TH1-2663 · PR hteo1337/hermes-agent#8 · uncommitted changes on 00f39be80da.
- Round 3 · a failed post-bootout registration query leaves time for bounded bootstrap. EIO proceeds to the supervised-PID check without another bootout.
- Bootstrap suppresses legacy arming only for a launcher marker matching its own PID. Service verification still accepts previously generated inline definitions.
- Four new cases failed on the base. All 16 focused cases passed after the fixes, including custom payload survival. Ruff 0.15.22 and git diff --check passed.
- The 62-file sandbox run with a disposable HOME recorded 798 passed, 13 failed, 4 errors, and 106 skipped. Every failure and error matched the previous sandbox run by test ID. Three of the nine known failures reproduced.
- The native runner hit EPERM. Evidence is in .th1-2663-scratch/fix5-{red,focus,ruff,suite,suite-native}.log. DESIGN is 249 lines.
- Next · the lead commits and obtains reviewer confirmation. Live service and WSL rollout checks remain.
