# TH1-3152 status
- Fixed all seven blocking review findings on `dispatch/TH1-3152` at `cf0f9408eaa`. Changes are uncommitted for the lead. The existing `tools/env_probe.py` change is preserved.
- Ensure checks service ownership before pinned retirement, including the resolved host, and detects inactive systemd runtime definitions. Service probes accept an explicit `check` value exactly once.
- POSIX reservation metadata publishes atomically beside the stable flock inode. Smaller multiplexers validate prior leases and group absence. Managed Linux/macOS owners use fresh socket locators, and reapers close and discard finished guardians. Design decisions are recorded in `DESIGN-TH1-3152.md`.
- Focused assertions passed 13/13. All nine new cases failed on unmodified `cf0f9408eaa` with the tests overlaid. Pinned MCP assertions passed 9/9. Pytest teardown still hit the sandbox-denied process census.
- Related suites via `.th1-3152-scratch/run-related.sh` reported 858 passed, 55 failed, 2 errors and 94 skipped. The prior fixed run had 849 passed with identical failure/error names and counts. The recorded upstream base had 830 passed, 56 failed, 2 errors and 94 skipped.
- Supplemental lock consumers reported 120 passed, 6 failed and 3 skipped. All six browse-schema failures reproduced on unmodified `cf0f9408eaa`.
- Pinned Ruff 0.15.22, `git diff --check` and `python3 scripts/check_detached_spawns.py` passed. Logs and the focused command are under `.th1-3152-scratch/review-*.txt` and `.th1-3152-scratch/run-review-focused.sh`.
- Lead next: commit and confirm the review. Real managed socket restart and the macOS/Linux/WSL acceptance runs remain outside this sandbox. Existing malformed legacy ownership records still fail closed.
