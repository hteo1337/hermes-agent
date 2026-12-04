"""Private evidence for standalone gateway startup groups.

Only an acquired lease and a group-absence observation grant a new claim. No
record grants authority to signal a numeric PID or process group.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import errno
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import uuid

REFERENCE = "gateway-startup.json"
GENERATION_PREFIX = "gateway-startup-"
ID_PATTERN = re.compile(r"[0-9a-f]{32}")
RECORD_LIMIT = 1024 * 1024


class StartupCleanupPending(RuntimeError):
    """Previous startup ownership or child exit is indeterminate."""


def _boot_scope() -> tuple[str, str | None]:
    from process_identity import pid_namespace_id

    namespace = pid_namespace_id()
    if sys.platform == "linux" and namespace is not None:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    elif sys.platform == "darwin":
        from hermes_platform.host.facts import _sysctl_str

        boot = _sysctl_str(b"kern.bootsessionuuid")
    else:
        raise StartupCleanupPending("startup process namespace unavailable")
    try:
        return uuid.UUID(boot).hex, namespace
    except ValueError:
        raise StartupCleanupPending("startup boot identity unavailable") from None


def canonical_homes(homes) -> tuple[Path, ...]:
    return tuple(sorted({Path(home).resolve() for home in homes}))


def open_directory(name, *, parent: int | None = None, private: bool = True) -> int:
    # O_DIRECTORY | O_NOFOLLOW reject symlinks even when we open an existing entry.
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    info = os.fstat(fd)
    mode = stat.S_IMODE(info.st_mode)
    if info.st_uid != os.getuid() or (mode != 0o700 if private else mode & 0o022):
        os.close(fd)
        raise StartupCleanupPending("unsafe startup evidence directory")
    return fd


def open_home(home: Path) -> int:
    """Walk a canonical home from the trusted filesystem root without symlinks."""
    if not home.is_absolute() or ".." in home.parts or home == Path(home.anchor):
        raise StartupCleanupPending("unsafe startup evidence home")
    fd = os.open(home.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in home.parts[1:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid not in (0, os.getuid()) or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
                raise StartupCleanupPending("unsafe startup evidence home ancestor")
        return open_directory(home.name, parent=fd, private=False)
    finally:
        os.close(fd)


def open_file(name: str, parent: int, flags: int = os.O_RDONLY) -> int:
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        os.close(fd)
        raise StartupCleanupPending("unsafe startup evidence file")
    return fd


def read_record(name: str, parent: int) -> dict:
    fd = open_file(name, parent)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(RECORD_LIMIT + 1)
    if len(data) > RECORD_LIMIT:
        raise StartupCleanupPending("oversized startup evidence record")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise StartupCleanupPending("invalid startup evidence record")
    return result


def publish_record(name: str, parent: int, record: dict) -> None:
    temporary = f".pending-{uuid.uuid4().hex}"
    fd = open_file(temporary, parent, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
    finally:
        try:
            os.unlink(temporary, dir_fd=parent)
        except FileNotFoundError:
            pass


def _positive_int(value) -> bool:
    return type(value) is int and 0 < value <= 2**31 - 1


def _validate_reference(record: dict, home: Path, scope) -> None:
    homes = record.get("homes")
    if (record.keys() != {"version", "uid", "boot", "pidns", "pid", "start_time", "generation", "homes"}
            or type(record["version"]) is not int or record["version"] != 1
            or type(record["uid"]) is not int or record["uid"] != os.getuid()
            or (record["boot"], record["pidns"]) != scope
            or not isinstance(record["generation"], str) or not ID_PATTERN.fullmatch(record["generation"])
            or not _positive_int(record["pid"]) or type(record["start_time"]) is not int
            or record["start_time"] <= 0 or not isinstance(homes, list)
            or any(not isinstance(member, str) for member in homes)
            or homes != [str(path) for path in sorted({Path(member) for member in homes})]
            or str(home) not in homes
            or any(not Path(member).is_absolute() or ".." in Path(member).parts for member in homes)):
        raise StartupCleanupPending("startup evidence scope is indeterminate")


def _former_owner_gone(record: dict) -> None:
    from gateway.status import get_process_start_time, pinned_start_time_matches

    try:
        os.kill(record["pid"], 0)
    except ProcessLookupError:
        return
    current = get_process_start_time(record["pid"])
    if current is None or pinned_start_time_matches(record["start_time"], current):
        raise StartupCleanupPending("startup evidence owner is live or indeterminate")


def _read_generations(homes: tuple[Path, ...], stack: ExitStack) -> list[int]:
    directories = {}
    for home in homes:
        fd = open_home(home)
        directories[str(home)] = fd
        stack.callback(os.close, fd)
    references = {}
    scope = None
    for home in homes:
        fd = directories[str(home)]
        try:
            record = read_record(REFERENCE, fd)
        except FileNotFoundError:
            continue
        if scope is None:
            scope = _boot_scope()
        _validate_reference(record, home, scope)
        previous = references.setdefault(record["generation"], record)
        if previous != record:
            raise StartupCleanupPending("conflicting startup generation references")
    generations = []
    for generation, record in references.items():
        _former_owner_gone(record)
        anchor = record["homes"][0]
        if anchor not in directories:
            # Old generation directories are never replaced. A smaller successor can
            # validate this immutable anchor and lock its old leases without serving it.
            directories[anchor] = open_home(Path(anchor))
            stack.callback(os.close, directories[anchor])
        fd = open_directory(GENERATION_PREFIX + generation, parent=directories[anchor])
        stack.callback(os.close, fd)
        generations.append(fd)
    return generations


def _old_leases(generations: list[int], stack: ExitStack) -> list[tuple[int, int]]:
    leases = []
    for generation in generations:
        names = os.listdir(generation)
        for name in sorted(names):
            # A staging directory is never used by a helper before publication.
            if name.startswith(".pending-") and ID_PATTERN.fullmatch(name.removeprefix(".pending-")):
                continue
            if not ID_PATTERN.fullmatch(name):
                raise StartupCleanupPending("unexpected startup lease entry")
            directory = open_directory(name, parent=generation)
            stack.callback(os.close, directory)
            fd = open_file("lease", directory, os.O_RDWR)
            stack.callback(os.close, fd)
            leases.append((directory, fd))
    return leases


def _acquire_lease(fd: int, deadline: float) -> None:
    import fcntl

    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StartupCleanupPending("startup cleanup pending: guardian lease still held") from None
            time.sleep(min(remaining, 0.05))


def _await_group_absence(directory: int, deadline: float) -> None:
    receipt = read_record("receipt", directory)
    if receipt == {"phase": "never-authorized"}:
        return
    pgid = receipt.get("pgid")
    if receipt.keys() != {"phase", "pgid"} or receipt["phase"] != "may-have-executed" or not _positive_int(pgid):
        raise StartupCleanupPending("startup cleanup pending: invalid phase receipt")
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except OSError as exc:
            raise StartupCleanupPending(f"startup cleanup pending: group observation errno {exc.errno}") from None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StartupCleanupPending("startup cleanup pending: recorded group still present")
        time.sleep(min(remaining, 0.05))


@contextmanager
def cleared_startup_leases(homes, *, deadline: float):
    """Hold all validated, inactive old leases through the caller's claim decision."""
    with ExitStack() as stack:
        try:
            generations = _read_generations(canonical_homes(homes), stack)
            for directory, fd in _old_leases(generations, stack):
                _acquire_lease(fd, deadline)
                _await_group_absence(directory, deadline)
        except (OSError, ValueError, RecursionError) as exc:
            issue = errno.errorcode.get(exc.errno, "OS_ERROR") if isinstance(exc, OSError) else "invalid record"
            raise StartupCleanupPending(f"startup cleanup pending: {issue}") from None
        yield
