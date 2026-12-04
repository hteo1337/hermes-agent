"""Trusted child entry point for the standalone gateway's private startup groups."""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import time

from gateway.startup_guardian_receipts import open_directory, open_file, open_home, publish_record

STATUS = struct.Struct("!i")
REQUEST_LIMIT = 4 * 1024 * 1024


def ready_fds(fds: list[int], timeout: float | None = None) -> set[int]:
    poller = select.poll()
    for fd in fds:
        poller.register(fd, select.POLLIN)
    milliseconds = None if timeout is None else round(timeout * 1000)
    return {fd for fd, _ in poller.poll(milliseconds)}


def _read_request(death: int, control: socket.socket) -> dict | None:
    data = bytearray()
    while len(data) < REQUEST_LIMIT:
        ready = ready_fds([death, control.fileno()])
        if death in ready:
            return None
        chunk = control.recv(65536)
        if not chunk:
            return None
        data.extend(chunk)
        if data.endswith(b"\n"):
            return json.loads(data)
    return None


def _cancelled(death: int, control: socket.socket, timeout: float) -> bool:
    return bool(ready_fds([death, control.fileno()], timeout))


def _report(control: socket.socket, status: int) -> None:
    with suppress(OSError):
        control.sendall(STATUS.pack(status))


def _clean_group(child: subprocess.Popen, control: socket.socket, directory: int,
                 status: int | None) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if status is None:
        with suppress(OSError):
            if os.getpgid(child.pid) != os.getpgrp():
                # Never attempt to retrieve a child beyond the private group.
                os.close(open_file("escape-observed", directory, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    # The guardian is a living member at both syscalls, so there is no numeric
    # group identity to reuse between its decision and the kernel's delivery.
    os.killpg(0, signal.SIGTERM)
    deadline = time.monotonic() + 1
    if status is None:
        with suppress(subprocess.TimeoutExpired):
            _report(control, child.wait(timeout=1))
    remaining = deadline - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)
    try:
        os.close(open_file("kill-intent", directory, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    finally:
        os.killpg(0, signal.SIGKILL)


def _serve(death: int, control: socket.socket, directory: int) -> int:
    pid = os.getpid()
    if pid != os.getsid(0) or pid != os.getpgrp():
        return 126
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGCHLD):
        signal.signal(signum, signal.SIG_DFL)
    request = _read_request(death, control)
    if request is None or _cancelled(death, control, 0):
        return 125
    publish_record("receipt", directory, {"phase": "may-have-executed", "pgid": pid})
    if _cancelled(death, control, 0):
        return 125
    try:
        child = subprocess.Popen(request["argv"], cwd=request["cwd"], env=request["env"],
                                 close_fds=True, restore_signals=True, umask=request["umask"])  # windows-footgun: ok — POSIX guardian
    except OSError as exc:
        print(f"startup guardian payload spawn refused (errno {exc.errno})", file=sys.stderr, flush=True)
        _report(control, 127)
        return 127
    status = None
    try:
        # Let stdio readers see EOF when the payload exits, even while the
        # guardian holds the lease and waits for residual group members.
        for fd in (0, 1, 2):
            with suppress(OSError):
                os.close(fd)
        status = child.poll()
        while status is None and not _cancelled(death, control, 0.05):
            status = child.poll()
        if status is not None:
            _report(control, status)
    finally:
        _clean_group(child, control, directory, status)
    return 125  # SIGKILL normally terminates this member along with its group.


def main() -> int:
    death, lease, endpoint = map(int, sys.argv[1:4])
    for fd in (death, lease, endpoint):
        os.set_inheritable(fd, False)
    with socket.socket(fileno=endpoint) as control:
        try:
            home = open_home(Path(sys.argv[4]))
            try:
                generation = open_directory(sys.argv[5], parent=home)
                try:
                    directory = open_directory(sys.argv[6], parent=generation)
                    try:
                        active_lease = os.stat("lease", dir_fd=directory, follow_symlinks=False)
                        inherited = os.fstat(lease)
                        if not os.path.samestat(active_lease, inherited):
                            return 126
                        return _serve(death, control, directory)
                    finally:
                        os.close(directory)
                finally:
                    os.close(generation)
            finally:
                os.close(home)
        except (OSError, ValueError, RuntimeError) as exc:
            with suppress(OSError):
                print(f"startup guardian refused ({type(exc).__name__})", file=sys.stderr, flush=True)
            return 126


if __name__ == "__main__":
    raise SystemExit(main())
