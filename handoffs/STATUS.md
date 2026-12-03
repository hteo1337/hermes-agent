# TH1-2663 STATUS
- Branch `dispatch/TH1-2663`, base `5a21c09f8d3`. Security lane, design revision 2 complete in `handoffs/DESIGN-TH1-2663.md`.
- Decision: POSIX kernel timer, 1,200 awake seconds by default, main-thread READY handler swap, standalone retry on fresh ensure.
- Systemd notify units will explicitly disable the manager startup timeout so the configured owner budget governs.
- Verified on m5: both pending and simulated late SIGALRM reached the handler once and the disposable children exited 0.
- Product tests and isolated launchd/standalone acceptance are pending implementation. No open design decision.
- Next: security review of readiness, expiry and admission, then implement and run isolated acceptance.
