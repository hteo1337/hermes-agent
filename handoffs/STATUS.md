# TH1-2662 STATUS
- PR 7 blocking review fix is local on 5e01ef7ee7f. Standalone restart ignores installed service artifacts.
- s6 still refuses. systemd MainPID and the launchd job PID must match the verified owner to refuse.
- The owner tests cover installed services without ownership and exit 8 with zero stops for s6 and matching service PIDs.
- Regression against the original code: 1 passed, 3 failed. Requested three-file suite with the fix: 30 passed, 0 failed, 6 skipped on macOS.
- The sandbox required a temporary runner shim for writable scratch space, a Python outside the live Hermes home, and unavailable process enumeration.
- Real gateway actions were outside this edit-only check. Residual check-to-kill limitation is documented. The ensure follow-up race is TH1-3142.
- Next: review the local patch for PR 7. Runtime model: gpt-6.2-sol.
