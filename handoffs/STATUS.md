# TH1-3152 status
- Implemented E1–E2, S1–S4 and C1–C4 on `dispatch/TH1-3152` at `ca79b41c017`. Changes are uncommitted for the lead.
- The Mac fallback released the MCP resource before the successor PID claim. The unmodified base held it at claim and failed the new regression on the resource flock.
- Focused assertions passed for the ready owner and reused group, helper loss, delayed exit, service races, descriptor custody and the pinned MCP 2.3.0 transport.
- The related run reported 849 passed, 55 failed, 2 errors and 94 skipped. See the baseline comparison in `.th1-3152-scratch/verification.md`. The sandbox denied pytest's teardown process census on both revisions.
- Fail-closed limits include prior evidence from another boot or an incomplete reserved home set, unsupported startup installers, and legacy listener collisions. Startup reservations survive hot-unserve. Atexit leaves ownership to OS exit when listener quiescence has not been proven.
- The sandbox denied AF_UNIX and loopback bind, Darwin boot identity and the process census. Python 3.11 dependency setup also lacked the freeze file and PyPI DNS. The fallback runs used preflight Python and an offline pinned MCP overlay.
- Exact Mac rerun commands and the file list are in `.th1-3152-scratch/verification.md` and `.th1-3152-scratch/changed-files.txt`. Real listener, READY/ensure, launchd/Popen and Linux/WSL acceptance remain for the lead.
