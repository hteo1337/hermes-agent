"""Read and reconcile prior gateway ownership while all reservations are held."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import stat

from gateway.runtime_ownership import LOCK_RECORD_FILENAME, OwnershipConflict, canonical_home, _same_inode


def _read_record(path: Path) -> tuple[dict | None, os.stat_result | None]:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None, None
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or (path.name != 'gateway.pid' and info.st_nlink != 1) or info.st_mode & 0o022):
            raise OwnershipConflict(f'Unsafe ownership evidence: {path.name}')
        raw = stream.read(65537)
    if not raw and path.name == 'gateway.lock':
        return None, info
    try:
        record = json.loads(raw) if len(raw) <= 65536 else None
    except (ValueError, RecursionError):
        record = None
    if type(record) is int and path.name == 'gateway.pid':
        record = {'pid': record}
    if not isinstance(record, dict):
        raise OwnershipConflict(f'Invalid ownership evidence: {path.name}')
    return record, info


def _check_former_owner(record: dict, home: Path) -> None:
    from gateway.status import get_process_start_time
    from process_identity import persistent_record_pidns_checkable, pid_namespace_id

    pid = record.get('pid')
    start = record.get('start_time')
    recorded_home = record.get('hermes_home')
    if (type(pid) is not int or not 0 < pid < 2**31
            or (start is not None and (type(start) not in (int, float) or not math.isfinite(start) or start <= 0))
            or (recorded_home is not None and (not isinstance(recorded_home, str)
                or not Path(recorded_home).is_absolute() or canonical_home(Path(recorded_home)) != home))
            or record.get('pidns') not in (None, pid_namespace_id())
            or not persistent_record_pidns_checkable(record.get('pidns'))):
        raise OwnershipConflict('Invalid scope or identity in previous gateway record')
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    except OSError as exc:
        raise OwnershipConflict(f'Cannot verify previous gateway PID {pid}') from exc
    current = get_process_start_time(pid)
    if current is None or start is None or current == start:
        raise OwnershipConflict(f'Previous gateway PID {pid} may still own the profile')


def snapshot_claim(homes) -> dict[Path, os.stat_result]:
    """Capture stale PID inodes while holding the profile reservations."""
    from hermes_cli.gateway_runtime_discovery import query_identify

    stale = {}
    for home in homes:
        for name in ('gateway.lock', LOCK_RECORD_FILENAME, 'gateway.pid'):
            path = home / name
            record, info = _read_record(path)
            if record is None:
                continue
            # The acquired flock proves a purpose-marked maintenance reservation ended,
            # even if the maintenance process is still alive. Runtime evidence is separate.
            purpose = record.get('purpose')
            if name != 'gateway.pid' and isinstance(purpose, str) and purpose and 'generation' not in record:
                continue
            _check_former_owner(record, home)
            if name == 'gateway.pid':
                stale[path] = info
        try:
            query_identify(home, timeout=0.25)
        except (FileNotFoundError, ConnectionRefusedError):
            continue
        except (OSError, ValueError, TimeoutError) as exc:
            raise OwnershipConflict('Previous gateway control ownership is indeterminate') from exc
        raise OwnershipConflict('Previous gateway control listener still responds')
    return stale


def remove_stale_pids(stale: dict[Path, os.stat_result]) -> None:
    from gateway.status import _clear_running_pid_cache

    for path, info in stale.items():
        try:
            current = path.lstat()
        except FileNotFoundError:
            continue
        if not _same_inode(current, info):
            raise OwnershipConflict('Gateway PID publication changed during claim')
        path.unlink()
        _clear_running_pid_cache()
