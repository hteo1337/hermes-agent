# TH1-2663 STATUS
- Security lane · branch `dispatch/TH1-2663` · base `5a21c09f8d3` · rev3 `a50c49a2fb3`.
- Revision 4 folds in all four rev3 blocking findings and rechecks the four PR 4 failure classes.
- The s6 CMD has no owner alarm. The launchd wrapper waits on the owner and bounds pipe draining. The effective startup ceiling applies before heavy imports. Notify completes before local READY.
- Assumption — use a stdlib-only pure-Python safe YAML reader, retain three notify attempts and 60 seconds of margin, and pin standalone m5 acceptance to Popen.
- Verified by source inspection and document checks. Rev3's disposable SIGALRM probe is retained as historical evidence. Product and supervisor tests are pending implementation.
- Next — security review of rev4, then implementation and focused and isolated supervisor acceptance.
