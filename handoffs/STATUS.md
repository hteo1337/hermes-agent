# TH1-3152 status
- Fixed both follow-up review findings on `dispatch/TH1-3152` at `6313928508e`. Changes are uncommitted for the lead. The existing `tools/env_probe.py` diff is preserved.
- Systemd discovery validates inherited `XDG_RUNTIME_DIR` before probing units and uses the current UID's runtime directory when the inherited path is unusable.
- POSIX lock metadata is staged and fsynced in the reserved profile. The atomic rename replaces the metadata directory entry itself and keeps the flock inode stable.
- Both new tests failed on `6313928508e` with only the tests added. The original focused run passed 13 assertions and the new run passed 2. Both runners exited 1 when the macOS sandbox denied the pytest teardown process census.
- Pinned Ruff 0.15.22 passed on all changed Python files. `git diff --check` passed. Commands and logs are in `.th1-3152-scratch/run-review-*.sh` and `.th1-3152-scratch/review-blockers-*.txt`.
- Lead next: commit and confirm the review. Real managed restart and macOS/Linux/WSL acceptance remain outside this run.
