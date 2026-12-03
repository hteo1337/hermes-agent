# TH1-2662 STATUS
- PR 7 round 2 (review fixes): strict PID+fingerprint marker, a single drift-tolerant fingerprint matcher using the verified live start time, marker write failure exits 1, supervised timeout exits 1 with "restart pending", and an s6/installed-service owner reporting "none" exits 8 before any stop (detached start passes --no-supervise).
- Verified on m5, unrestricted host:
  - 51 restart/runtime/marker test files via scripts/run_tests.sh: 931 passed, 23 failed, 100 skipped.
  - The 23 failures are identical on e26bb49cf25 (environment, pre-existing).
  - Desktop unchanged this round (60 passed, 1 skipped earlier).
- Real path, isolated HERMES_HOME: a wrong fingerprint gave exit 8 with zero stops; a matching one gave exit 0 and a new PID (42301 -> 47280).
- Residual: the macOS check-to-kill window is documented. The ensure follow-up race is TH1-3142.
- Next: Sol re-review, then Teo merges (security lane), then deploy to m5/m4/studio/WSL and rebuild m5 Desktop.
