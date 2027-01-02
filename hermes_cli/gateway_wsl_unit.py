"""Compare a WSL gateway's systemd unit when the caller lacks the Windows PATH."""

from __future__ import annotations

import os
import re
import shutil

from hermes_constants import is_wsl

_WSL_INTEROP_TOOLS = ("powershell.exe", "cmd.exe", "explorer.exe", "wsl.exe")
_UNIT_PATH_LINE = re.compile(r'^Environment="PATH=(.*)"$', re.MULTILINE)


def drop_repeated_interop_dirs(installed: str, expected: str) -> str:
    """The gateway resolves powershell.exe to ``.../v1.0`` and the fixed list holds ``.../v1.0/``; a caller
    without the Windows PATH (ssh) doesn't, so drop installed Windows-drive entries that repeat an expected one."""
    if not is_wsl() or any(shutil.which(tool) for tool in _WSL_INTEROP_TOOLS):
        return installed
    have, want = _UNIT_PATH_LINE.search(installed), _UNIT_PATH_LINE.search(expected)
    if not have or not want:
        return installed
    wanted = want.group(1).split(os.pathsep)
    exact, stripped = set(wanted), {entry.rstrip("/") for entry in wanted}
    repeat = lambda e: e not in exact and e.rstrip("/") in stripped and re.match(r"/mnt/[a-zA-Z]/", e)
    kept = [e for e in have.group(1).split(os.pathsep) if not repeat(e)]
    return installed[: have.start(1)] + os.pathsep.join(kept) + installed[have.end(1) :]
