"""Child-process listing that avoids psutil's whole-table scan on macOS.

psutil's ``children()`` on macOS issues one sysctl per host process while holding the GIL, which
freezes the gateway for seconds on a busy Mac. libproc asks the kernel for one parent's children.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Optional

_LIBPROC = None


def darwin_child_pids(pid: int) -> Optional[set]:
    """Direct children from libproc ``proc_listchildpids``; None when unavailable or failing."""
    global _LIBPROC
    try:
        if _LIBPROC is None:
            lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            lib.proc_listchildpids.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
            lib.proc_listchildpids.restype = ctypes.c_int
            _LIBPROC = lib
        ctypes.set_errno(0)
        estimate = _LIBPROC.proc_listchildpids(pid, None, 0)
        if estimate < 0 or (estimate == 0 and ctypes.get_errno()):
            return None
        capacity = estimate + 64
        for _ in range(4):
            buf = (ctypes.c_int * capacity)()
            ctypes.set_errno(0)
            count = _LIBPROC.proc_listchildpids(pid, buf, ctypes.sizeof(buf))
            if count < 0 or (count == 0 and ctypes.get_errno()):  # libproc reports a failed listing as 0
                return None
            if count < capacity:  # a full buffer may have truncated the list
                return {p for p in buf[:count] if p > 0}
            capacity *= 2
    except (OSError, AttributeError, ValueError, TypeError, ctypes.ArgumentError):
        pass
    return None


def _darwin_descendants(proc, recursive: bool) -> Optional[list]:
    """Breadth-first descendants of *proc* via libproc; None when any lookup fails.

    Each process is bound to its start time when listed, so a PID reused mid-walk is dropped."""
    import psutil  # health: allow PLC0415 -- psutil is optional on Termux, where this module still loads
    found: list = []
    seen = {proc.pid}
    queue = [proc]
    while queue:
        parent = queue.pop(0)
        kids = darwin_child_pids(parent.pid)
        if kids is None:
            return None
        listed = []
        for kid in sorted(kids - seen):
            try:
                child = psutil.Process(kid)
                if child.ppid() == parent.pid and parent.create_time() <= child.create_time():
                    listed.append(child)
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
        if not parent.is_running():  # its PID may have named another process during the listing
            continue
        seen.update(child.pid for child in listed)
        found.extend(listed)
        if recursive:
            queue.extend(listed)
    return found


def children(proc, recursive: bool = False) -> list:
    """Same contract as ``psutil.Process.children``; libproc-backed on macOS, psutil elsewhere."""
    if sys.platform != "darwin":
        return proc.children(recursive=recursive)
    import psutil  # health: allow PLC0415 -- psutil is optional on Termux, where this module still loads
    real = psutil.Process
    if not (isinstance(real, type) and real.__module__.startswith("psutil") and isinstance(proc, real)):  # stand-ins keep their own children()
        return proc.children(recursive=recursive)
    if not proc.is_running():
        raise psutil.NoSuchProcess(proc.pid)
    found = _darwin_descendants(proc, recursive)
    return proc.children(recursive=recursive) if found is None else found
