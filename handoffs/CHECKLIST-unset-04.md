# Realpath fixes (PASEO_AGENT_ID unset)

- [x] Baseline focused tests run on unchanged source; root causes and design recorded. (3 files/35 tests; REALPATH and source inspection; PLAN/DESIGN updated)
- [x] Valid local pet is searchable/selectable and sprite survives backend polling; regression red before fix, green after (focused Vitest 38/38). Packaged visual check pending separately.
- [x] External queue resolution clears chip and rejects a second answer in regression test; red before fix, green after (focused Vitest 38/38). Packaged timing check pending separately.
- [x] Typecheck (4), touched-file ESLint (0 errors/warnings), brand audit (2,120/710), egress audit (10/5), focused isolated Vitest (5 files/38 tests) pass; code fix commits 1130bc9b44 and 2fdeac4516.
- [x] New bundled package built (dist:bundled exit 0); checks 3 and 5 PASS over DevTools with five screenshots, 3 ms chip clear, 0 duplicate answers.
- [x] REALPATH-2 and STATUS committed in 46c7926354; launched PIDs 42565/42666 stopped, ports 9225/58596/58457 had no listeners, probe scratch removed, final tree inspected.
