import subprocess
import sys

import psutil
import pytest

from tools import process_tree


@pytest.mark.skipif(sys.platform != "darwin", reason="libproc path is macOS-only")
def test_darwin_recursive_children_skip_the_process_table_scan(monkeypatch):
    def scan(*_a, **_k):
        raise AssertionError("psutil children() scans every host process")

    proc = subprocess.Popen(["/bin/sh", "-c", "sleep 30 & wait"])
    try:
        parent = psutil.Process(proc.pid)
        for _ in range(100):  # wait for the shell to fork its sleep
            if process_tree.darwin_child_pids(proc.pid):
                break
            psutil.wait_procs([], timeout=0.02)
        monkeypatch.setattr(psutil.Process, "children", scan)
        found = process_tree.children(psutil.Process(), recursive=True)
        pids = {p.pid for p in found}
        assert proc.pid in pids
        assert process_tree.darwin_child_pids(proc.pid) <= pids
        assert [p.pid for p in process_tree.children(parent)] == sorted(process_tree.darwin_child_pids(proc.pid))
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.skipif(sys.platform != "darwin", reason="libproc path is macOS-only")
def test_darwin_children_drop_a_pid_that_is_not_a_child(monkeypatch):
    stranger = subprocess.Popen(["/bin/sleep", "30"])
    parent = subprocess.Popen(["/bin/sleep", "30"])
    try:
        monkeypatch.setattr(process_tree, "darwin_child_pids", lambda pid: {stranger.pid} if pid == parent.pid else set())
        assert process_tree.children(psutil.Process(parent.pid), recursive=True) == []
    finally:
        for proc in (stranger, parent):
            proc.kill()
            proc.wait()


def test_a_failed_listing_is_not_an_empty_one(monkeypatch):
    import ctypes
    from types import SimpleNamespace

    def listing(error):
        def call(*_a):
            ctypes.set_errno(error)
            return 0
        return SimpleNamespace(proc_listchildpids=call)

    monkeypatch.setattr(process_tree, "_LIBPROC", listing(1))
    assert process_tree.darwin_child_pids(1) is None
    monkeypatch.setattr(process_tree, "_LIBPROC", listing(0))
    assert process_tree.darwin_child_pids(1) == set()
