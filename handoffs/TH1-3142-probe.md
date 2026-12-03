# TH1-3142 CLI probe

Run from the checkout with the scratch environment.

```sh
.th1-3142-scratch/tvenv/bin/python -u .th1-3142-scratch/probe-socketpair.py
```

The native probe (`.th1-3142-scratch/probe.py`) used a temporary Hermes home but failed before discovery because the sandbox denied `socket.bind` with `EPERM`. The fallback runs the installed CLI and a separate protocol-0 process over an inherited Unix socket pair. The transport shim substitutes for the pathname connection only. The CLI parses the real identify response, checks the live process fingerprint and handles the stop. A temporary `launchctl` shim prevents the post-stop startup from reaching host services, so the positive control proves retirement and ends at `service_manager_unavailable`.

The negative controls assert that the original PID survives, the signal log stays empty, and no planned-stop marker is written. The positive control asserts one SIGTERM, process exit, and a planned-stop marker.

```text
HERMES_HOME=/private/tmp/th3142-jkm21_u5/hermes (launchctl isolated by PATH shim)
legacy identify: {"kind": "hermes-gateway", "hermes_home": "/private/tmp/th3142-jkm21_u5/hermes", "pid": 50984, "start_time": 179632501502, "runtime_protocol": 0}
$ /Users/hteo/Work/hermes-TH1-3142/.th1-3142-scratch/tvenv/bin/hermes gateway ensure --json --timeout 25
{"client_code_sha":"c8e9e672b09b70a105146fb9e230a5ce665cdaa8","detail":"an older Hermes gateway owns this profile; run: hermes gateway stop","endpoint":null,"older_owner":{"pid":50984,"start_time":179632501502},"reason_code":"runtime_protocol","state":"incompatible"}
unpinned: exit=3 old_owner_alive=True stops=[]
$ /Users/hteo/Work/hermes-TH1-3142/.th1-3142-scratch/tvenv/bin/hermes gateway ensure --json --timeout 25 --expected-owner 50984 179632501501
{"client_code_sha":"c8e9e672b09b70a105146fb9e230a5ce665cdaa8","detail":"an older Hermes gateway owns this profile; run: hermes gateway stop","endpoint":null,"reason_code":"owner_changed","state":"incompatible"}
stale: exit=8 old_owner_alive=True stops=[]
$ /Users/hteo/Work/hermes-TH1-3142/.th1-3142-scratch/tvenv/bin/hermes gateway ensure --json --timeout 25 --expected-owner 50984 179632501502
{"client_code_sha":"c8e9e672b09b70a105146fb9e230a5ce665cdaa8","detail":null,"endpoint":null,"reason_code":"service_manager_unavailable","state":"inaccessible"}
matching: exit=7 old_owner_alive=False stops=['SIGTERM']
```
