# TH1-2663 STATUS
- Security lane · dispatch/TH1-2663 · base 5a21c09f8d3 · checkout HEAD 938df0363bb.
- Rev6 implementation is staged by the lead. Follow-up fixes two missing subprocess check arguments and removes a trailing blank line. The lead owns the next Git write.
- Ruff 0.17.6 passed every changed Python file and the fixture driver. Shell syntax, generated plist lint, all three live-home refusal checks, and git diff --check HEAD passed.
- Focused rerun with the wrapper tests added yielded 64 passed and 1 base-reproduced macOS killpg guard failure. Rerun excluding that case yielded 64 passed and 0 failed. Linux-marked coverage deferred to Linux.
- Run a_launchd.sh, b_standalone.sh and c_ready_survives.sh from handoffs/fixtures/ in the lead's unsandboxed macOS GUI session. They use fresh isolated homes and the checkout interpreter by default.
- In this sandbox standalone owner 14877 died with status -14 at 8.223 s. Fresh ensure spawned 17536, which hit EPERM on control bind, as did the survival fixture. The generated launchd plist was verified without loading it.
- Follow-up logs are in /private/tmp/th12663-followup.pkmzZm/worktree-scratch. Earlier evidence is in /private/tmp/hermes-TH1-2663.LdJ2nw. Temporary test-runner accommodations were reverted.
- Remaining gates are the lead's isolated macOS acceptance run, security review, and WSL systemd activation and retry at rollout. See handoffs/BLOCKED.md.
