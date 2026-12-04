# TH1-3152 status
- Design only on `dispatch/TH1-3152` at `289bff3125a`. The lead owns the commit.
- `DESIGN-TH1-3152.md` proposes private child-group guardians and a reservation-held successor PID claim.
- macOS SIGALRM probes reproduced an unregistered SDK child retaining its flock through successor claim. The registered control released its flock.
- Evidence and the runnable probe are in `.th1-3152-scratch/`. Socket binds and full process census were sandbox-denied.
- Linux/WSL and real socket/ensure verification remain pending. No product code or product test suite ran.
- Read-only design preflight informed the draft. Security-lane review and isolated acceptance remain required before implementation signoff.
