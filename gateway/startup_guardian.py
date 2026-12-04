"""Launch private process groups on behalf of a reserved standalone gateway."""

from __future__ import annotations

from contextlib import ExitStack, suppress
import errno
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import uuid

from gateway.startup_guardian_receipts import (
    GENERATION_PREFIX,
    ID_PATTERN,
    REFERENCE,
    StartupCleanupPending,
    _boot_scope,
    canonical_homes,
    cleared_startup_leases,
    open_directory,
    open_file,
    open_home,
    publish_record,
)
from gateway.startup_guardian_worker import REQUEST_LIMIT, STATUS, ready_fds

__all__ = ["GuardedProcess", "StartupCleanupPending", "StartupGuardian", "cleared_startup_leases"]

logger = logging.getLogger(__name__)

# Isolated startup prevents the payload environment from loading code in the
# guardian before the worker validates its own group and its locked lease.
_WORKER_ENTRY = (
    "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
    "runpy.run_module('gateway.startup_guardian_worker',run_name='__main__')"
)


class GuardedProcess:
    """The payload's stdio and exit status, with control-channel cancellation."""

    def __init__(self, process: subprocess.Popen, control: socket.socket, args):
        self._process = process
        self._control = control
        self._status = bytearray()
        self._status_lock = threading.Lock()
        self.args = args
        self.pid = process.pid
        self.stdin = process.stdin
        self.stdout = process.stdout
        self.stderr = process.stderr
        self.returncode = None

    def _reap(self) -> None:
        self._process.wait()
        self._read_status(None)
        self._control.close()

    def cancel(self) -> None:
        with suppress(OSError):
            self._control.shutdown(socket.SHUT_WR)

    terminate = cancel
    kill = cancel

    def _read_status(self, timeout: float | None) -> int | None:
        deadline = None if timeout is None else time.monotonic() + timeout
        if timeout is None:
            self._status_lock.acquire()
        elif not self._status_lock.acquire(timeout=max(0, timeout)):
            return self.returncode
        try:
            while self.returncode is None:
                remaining = None if deadline is None else max(0, deadline - time.monotonic())
                if not ready_fds([self._control.fileno()], remaining):
                    return None
                chunk = self._control.recv(STATUS.size - len(self._status))
                if not chunk:
                    rc = self._process.poll()
                    self.returncode = rc if rc is not None else 125
                else:
                    self._status.extend(chunk)
                    if len(self._status) == STATUS.size:
                        self.returncode = STATUS.unpack(self._status)[0]
            return self.returncode
        finally:
            self._status_lock.release()

    def poll(self) -> int | None:
        return self._read_status(0)

    def wait(self, timeout: float | None = None) -> int:
        status = self._read_status(timeout)
        if status is None:
            raise subprocess.TimeoutExpired("guarded startup payload", timeout)
        return status

    def communicate(self, input=None, timeout: float | None = None):
        data = self._process.communicate(input, timeout)
        self.wait(timeout=0)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cancel()
        for stream in (self.stdin, self.stdout, self.stderr):
            if stream is not None:
                stream.close()


class StartupGuardian:
    """Process-wide death pipe and per-spawn lease publication under reservations."""

    def __init__(self, homes, *, generation: str):
        from gateway.runtime_ownership import held_by_this_process
        from gateway.status import get_process_start_time

        self._homes = canonical_homes(homes)
        if not self._homes or not ID_PATTERN.fullmatch(generation):
            raise StartupCleanupPending("invalid startup guardian generation")
        if not all(held_by_this_process(home) for home in self._homes):
            raise StartupCleanupPending("startup guardian requires all profile reservations")
        self._generation_dir = GENERATION_PREFIX + generation
        pid = os.getpid()
        start_time = get_process_start_time(pid)
        if start_time is None or start_time <= 0:
            raise StartupCleanupPending("startup guardian owner fingerprint unavailable")
        boot, namespace = _boot_scope()
        record = {
            "version": 1, "uid": os.getuid(), "boot": boot, "pidns": namespace, "pid": pid,
            "start_time": start_time, "generation": generation, "homes": [str(home) for home in self._homes],
        }
        with ExitStack() as stack:
            anchor = open_home(self._homes[0])
            stack.callback(os.close, anchor)
            os.mkdir(self._generation_dir, mode=0o700, dir_fd=anchor)
            for home in self._homes:
                fd = open_home(home)
                try:
                    publish_record(REFERENCE, fd, record)
                finally:
                    os.close(fd)
        self._death_reader, self._death_writer = os.pipe()
        self._processes: set[GuardedProcess] = set()
        self._gate = threading.Lock()
        self._cancelled = False

    @property
    def custody_fds(self) -> tuple[int, int]:
        return self._death_reader, self._death_writer

    def _check_standard_descriptors(self, options: dict) -> None:
        restricted = [os.fstat(fd) for fd in self.custody_fds]
        restricted.extend(os.stat(home / "gateway.lock", follow_symlinks=False)
                          for home in self._homes)
        for number, name in enumerate(("stdin", "stdout", "stderr")):
            stream = options.get(name)
            if stream is None:
                fd = number
            else:
                fd = stream if isinstance(stream, int) else stream.fileno()
            if fd < 0:  # subprocess.PIPE, STDOUT or DEVNULL.
                continue
            try:
                info = os.fstat(fd)
            except OSError as exc:
                if stream is None and exc.errno == errno.EBADF:
                    continue
                raise
            if any(os.path.samestat(info, private) for private in restricted):
                raise StartupCleanupPending("guarded stdio cannot inherit owner custody descriptors")

    def _spawn_helper(self, request: bytes, process_options: dict, args) -> GuardedProcess:
        import fcntl

        with ExitStack() as stack:
            anchor = open_home(self._homes[0])
            stack.callback(os.close, anchor)
            generation = open_directory(self._generation_dir, parent=anchor)
            stack.callback(os.close, generation)
            token = uuid.uuid4().hex
            pending = f".pending-{token}"
            os.mkdir(pending, mode=0o700, dir_fd=generation)
            directory = open_directory(pending, parent=generation)
            stack.callback(os.close, directory)
            lease = open_file("lease", directory, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            # Close without unlocking: the inherited open description remains
            # locked until the last helper descriptor closes.
            stack.callback(os.close, lease)
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            publish_record("receipt", directory, {"phase": "never-authorized"})
            os.rename(pending, token, src_dir_fd=generation, dst_dir_fd=generation)
            controller, endpoint = socket.socketpair()
            with endpoint:
                try:
                    process = subprocess.Popen(  # windows-footgun: ok — POSIX guardian
                        [sys.executable, "-I", "-S", "-c", _WORKER_ENTRY,
                         str(Path(__file__).resolve().parent.parent), str(self._death_reader),
                         str(lease), str(endpoint.fileno()), str(self._homes[0]), self._generation_dir, token],
                        **process_options, env={}, close_fds=True,
                        start_new_session=True,  # detached-spawn: ok — the helper must own the group it reaps
                        pass_fds=(self._death_reader, lease, endpoint.fileno()),
                    )
                except BaseException:
                    controller.close()
                    raise
        guarded = GuardedProcess(process, controller, args)
        self._processes.add(guarded)
        try:
            threading.Thread(target=self._reap, args=(guarded,), name="startup-guardian-reap", daemon=True).start()
            controller.sendall(request)
        except BaseException:
            guarded.cancel()
            raise
        return guarded

    def _reap(self, process: GuardedProcess) -> None:
        try:
            process._reap()
        finally:
            with self._gate:
                self._processes.discard(process)

    def spawn(self, argv, **options) -> GuardedProcess:
        from gateway.status import get_process_start_time

        env = options.pop("env", None)
        cwd = options.pop("cwd", None)
        umask = options.pop("umask", -1)
        options.pop("start_new_session", None)  # Every protected spawn gets a private group.
        if (not options.pop("close_fds", True) or options.pop("pass_fds", ())
                or options.pop("creationflags", 0) != 0
                or set(options) - {"stdin", "stdout", "stderr", "bufsize", "text", "encoding", "errors", "universal_newlines"}):
            raise StartupCleanupPending("unsupported guarded startup spawn options")
        if isinstance(argv, (str, bytes, os.PathLike)):
            argv = [argv]
        request = json.dumps({
            "argv": [os.fsdecode(arg) for arg in argv],
            "cwd": os.fsdecode(cwd) if cwd is not None else None, "umask": umask,
            "env": {os.fsdecode(name): os.fsdecode(value) for name, value in (os.environ if env is None else env).items()},
        }).encode("ascii") + b"\n"
        if len(request) >= REQUEST_LIMIT:
            raise StartupCleanupPending("oversized guarded startup spawn request")
        with self._gate:
            if self._cancelled:
                raise StartupCleanupPending("guarded startup is shutting down")
            self._check_standard_descriptors(options)
            process = self._spawn_helper(request, options, argv)
        logger.debug("startup guardian launched pid=%s start=%s sid=%s", process.pid,
                     get_process_start_time(process.pid), process.pid)
        return process

    def cancel_all(self) -> None:
        """Revoke spawn admission and cancel groups without closing the death writer."""
        with self._gate:
            self._cancelled = True
            for process in self._processes:
                process.cancel()
