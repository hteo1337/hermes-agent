# TH1-2663 STATUS
- Security lane · branch `dispatch/TH1-2663` · base `5a21c09f8d3` · rev2 `5650dcb8566`.
- Revision 3 in `handoffs/DESIGN-TH1-2663.md` addresses all four rev2 review findings and inventories startup entry points.
- Decisions include expiry-aware READY handoff, SIG_IGN for the terminal s6 heartbeat, required systemd notification and continued legacy entry support.
- Assumption: systemd gets 60 seconds of margin and three immediate nonblocking READY send attempts.
- m5 disposable probe on Python 3.11.15 returned 75 for pending and pre-READY SIGALRM, and 0 after READY.
- Next: security review of rev3, then implementation, focused tests and isolated s6/systemd and m5 acceptance. No open design decision.
