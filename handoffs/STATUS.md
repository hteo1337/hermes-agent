# TH1-2662 STATUS
- Done: Desktop stale-code restart passes the stale snapshot's PID + start fingerprint (`gateway restart --detach --expected-owner PID START`); CLI exits 8 `owner_changed` on mismatch with zero stops; old CLIs fail closed (skip restart, re-dial).
- Verified on m5 (exact head): Python 12 gateway files via scripts/run_tests.sh 341 passed, 0 failed, 20 skipped (Linux-only); Desktop vitest electron/local-gateway 60 passed, 1 skipped.
- Real path (isolated HERMES_HOME .th1-2662-scratch, live gateway untouched): wrong fingerprint exit 8, same PID, no marker; matching fingerprint exit 0, PID 19808 -> 24601.
- Decision: macOS has no pidfd; a residual same-PID reuse window remains between the final fingerprint check and SIGUSR1 (microseconds, needs exit + PID wrap). Documented in the PR, not closed.
- Decision: the user-driven "Restart Hermes" button keeps the unguarded restart (explicit user action, out of scope).
- Next: Sol review + adversarial + security-auditor, then Teo merges (security lane), then deploy to m5/m4/studio/WSL and rebuild m5 Desktop.
