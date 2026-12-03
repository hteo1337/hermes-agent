# TH1-2663 STATUS
- Security lane · dispatch/TH1-2663 · base 5a21c09f8d3 · implementation 255d18308ed (Sol gpt-6.2-sol, threads 01a23c21/01a23c38). Teo merges.
- m5 real path, run unsandboxed by the lead with isolated homes, CEILING=8 s:
  - (c) ready pid 57945 at 5.557 s, still ready and minting tickets at 21.567 s.
  - (b) Popen owner 68035 died -14 (SIGALRM) at 8.189 s. A fresh ensure started 70856, ready at 10.400 s.
  - (a) launchd runs=2: owner 73894 stalled under the GIL, exit 142 at 13.265 s; successor 79077 ready at 15.265 s. Fixture label booted out, `launchctl list | grep -c th12663` = 0.
- Focused suite (62 files) on head, in an independent uv venv: 775 passed, 7 failed, 106 skipped. The same 7 fail on 5a21c09f8d3 (34 passed / 7 failed / 12 skipped in those 4 files), so they are pre-existing.
- The live-runtime venv cannot run the suite: tests/home_io_guard.py resolves base_prefix through the cpython-3.11 symlink while tracebacks use the unresolved path. This is pre-existing, and the independent venv avoids it.
- Fixtures: handoffs/fixtures/{a_launchd,b_standalone,c_ready_survives,run_fixture}.sh and fixture.py.
- Next: Sol PR review, then push and open a PR to base/v0.23.4 for Teo's merge. At rollout, check WSL systemd TimeoutStartUSec and activation/retry.
