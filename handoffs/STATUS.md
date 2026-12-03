# TH1-3142 STATUS
- Implemented on `dispatch/TH1-3142` at base `c8e9e672b09`. The lead owns the commit and review.
- Plain ensure returns the stop remedy for an older runtime. Pinned ensure checks the published PID and start time again before stopping. Desktop pins only its initial older-runtime retry and polls unpinned after a guarded restart.
- Caller audit found no other production invoker of the ensure subcommand that needed automatic replacement. Explicit CLI `gateway attach --recover` retains replacement by passing its discovery pin. Internal chat, TUI, service setup and web callers remain unpinned.
- Python related suites had 190 pass, 5 fail, 43 skip. The same 5 fail on base. The new unpinned regression fails on base because it attempts a stop. Focused Python had 18 pass, 4 skip. A parallel cold-start timeout passed on the isolated rerun and the final two-worker suite.
- Desktop related suites had 48 pass, 14 fail, 1 skip. The same 14 fail on base with socket listen denied. Both new regressions and Electron type checking passed.
- The real CLI socket-pair probe recorded zero stops for unpinned and stale-pin calls and one SIGTERM for the matching pin. Native socket bind was denied. Commands and output are in [TH1-3142-probe.md](TH1-3142-probe.md).
- Logs and launch commands are in `.th1-3142-scratch`. Network-denied dependency installation used a copy of the supplied frozen environment and an offline editable install. The Python runner wrapper relocates scratch space and tolerates denied process enumeration.
- Next for the lead is a native-socket run on a host that allows binds, followed by review and commit.
