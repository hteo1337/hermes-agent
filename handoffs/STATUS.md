# TH1-2662 STATUS
- PR 7 blocking ownership-probe fix is local on bc4973d520b.
- Guarded restart exits 8 (owner_changed) before writing a stop marker when launchctl or systemctl ownership is unresolved.
- An unloaded launchd job and a systemctl diagnostic confirming no systemd manager allow standalone restart. Existing probe callers retain their default behavior.
- Requested 7-file run on macOS: 84 passed, 6 skipped, 0 failed, 1 setup error (sandbox denied loopback bind). The three restart/lifecycle files had 36 passed and 6 skipped.
- Expanded 13-file run: 218 passed, 22 skipped, 10 failed, 2 errors. Failures hit process inspection and real-Hermes-home guards; the Windows migration fixture also hit the loopback restriction.
- Tests used the existing isolated Python runner shim and mocked ownership commands. No live gateway verification ran.
- Next: include the local patch in PR 7 after review. Runtime model: gpt-6.2-sol.
