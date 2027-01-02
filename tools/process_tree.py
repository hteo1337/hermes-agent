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
        estimate = _LIBPROC.proc_listchildpids(pid, None, 0)
        if estimate < 0:
            return None
        capacity = estimate + 64
        for _ in range(4):
            buf = (ctypes.c_int * capacity)()
            count = _LIBPROC.proc_listchildpids(pid, buf, ctypes.sizeof(buf))
            if count < 0:
                return None
            if count < capacity:  # a full buffer may have truncated the list
                return {p for p in buf[:count] if p > 0}
            capacity *= 2
    except (OSError, AttributeError, ValueError, TypeError, ctypes.ArgumentError):
        pass
    return None


def _darwin_descendant_pids(pid: int, recursive: bool) -> Optional[list]:
    """Breadth-first descendant PIDs of *pid* via libproc; None when any lookup fails."""
    found: list = []
    seen = {pid}
    queue = [pid]
    while queue:
        kids = darwin_child_pids(queue.pop(0))
        if kids is None:
            return None
        for kid in sorted(kids - seen):
            seen.add(kid)
            found.append(kid)
            if recursive:
                queue.append(kid)
    return found


def children(proc, recursive: bool = False) -> list:
    """Same contract as ``psutil.Process.children``; libproc-backed on macOS, psutil elsewhere."""
    if sys.platform != "darwin":
        return proc.children(recursive=recursive)
    import psutil
    real = psutil.Process
    if not (isinstance(real, type) and real.__module__.startswith("psutil") and isinstance(proc, real)):  # stand-ins keep their own children()
        return proc.children(recursive=recursive)
    pids = _darwin_descendant_pids(proc.pid, recursive)
    if pids is None:
        return proc.children(recursive=recursive)
    parent_started = proc.create_time()
    found = []
    for pid in pids:
        try:
            child = psutil.Process(pid)
            if parent_started <= child.create_time():  # an older "child" is a reused PID
                found.append(child)
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
    return found
