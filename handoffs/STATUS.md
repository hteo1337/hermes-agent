# TH1-3142 STATUS
- Round 1 implemented on `dispatch/TH1-3142` at `4dfb38fec89`. The lead owns the commit and review.
- Pinned ensure and explicit attach recovery share the stop helper. Linux verifies after opening a pidfd and uses it for both signals. Numeric-PID stops recheck before each signal, including Windows' fallback after a missing taskkill. The residual race is documented in gateway internals.
- The unpinned older-runtime verdict names `hermes gateway attach --recover` and leaves the owner running. Desktop checks for stale code after either ensure path, pins the guarded restart, and polls with plain ensure.
- Focused Python passed 11 tests (4 Linux skips). Focused Desktop passed 3 tests. The new Python and Desktop regressions failed on the starting revision. Electron type checking and `git diff --check` passed.
- The related Python run passed 278 tests, failed 6 and skipped 53 with the existing scratch runner. The same six failures reproduced at `4dfb38fec89`. The unmodified runner could not launch tests because process enumeration was denied.
- The related Desktop run passed 49 tests, failed 14 and skipped 1 with the same config loader and timeout as the prior sandbox run. The same 14 socket-listen failures reproduced at `4dfb38fec89`. The default config loader was blocked writing to the shared dependency directory.
- The isolated CLI probes saw zero stops for unpinned and mismatched-pin requests, and one SIGTERM each for matching-pin ensure and `attach --recover`. Both replacement probes stopped at the shimmed service manager without starting a gateway.
- Logs are under `.th1-3142-scratch/fix1-*.log`. The lead can run native socket and Windows/Linux kernel checks on unrestricted hosts before review and commit.
