# TH1-3202 status
- Branch `fix/TH1-3202-relaunch-argv-address` off `base/v0.23.4` (99f655adc72).
- `decode_relaunch_argv` (venv_sync, next to `relaunch_command`) recovers the logical argv from the relaunch `-c` source via `ast`/`literal_eval`, never exec; `_parse_dashboard_runtime` reads host/port from it. All other command lines parse as before.
- Regression `test_relaunched_backend_address_uses_logical_argv` failed on base (127.0.0.1:9119) and passes with the fix.
- Real path: `backend_address` on the m4 relaunch argv → `100.96.181.112:9119`.
- Relevant suite (unsandboxed, same files on base and fix): identical 30 pre-existing failures/errors on both, none new.
- Next: Teo's security-lane merge, then deploy to the fleet.
