"""A successor must observe resource release across a real stdio startup deadline."""
from contextlib import contextmanager
import os
import signal
import subprocess
import sys

import pytest

from tests.waiting import wait_until

pytestmark = pytest.mark.platforms("macos", "linux")

# The listener has its own lifecycle tests. Pause the owner at the stdio
# admission gap so the payload cannot complete a handshake before SIGALRM.
_OWNER = """
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import signal
import sys

from gateway import run_bootstrap as boot
from gateway.runtime_ownership import process_ownership
from mcp import StdioServerParameters
from mcp.client.stdio import stdio_client

home = Path(sys.argv[1])
guarded = hasattr(boot, '_claim_reserved_startup')
if guarded:
    from gateway import startup_guardian, startup_guardian_receipts
    from hermes_cli.process_identity import begin_gateway_startup, fence_gateway_owner_descriptors
    from hermes_startup_deadline import arm, replace
    from tools.mcp.transport import _open_owned_stdio, _explicit_stdio_client
    scope = lambda: ('fixture-boot', None)
    startup_guardian._boot_scope = startup_guardian_receipts._boot_scope = scope
    begin_gateway_startup()
    fence_gateway_owner_descriptors()
    process_ownership.reserve([home], pending_claim=True)
    assert boot._claim_reserved_startup(standalone=True)[0]
else:
    from gateway.status import write_pid_file
    process_ownership.reserve([home])
    write_pid_file()

@asynccontextmanager
async def startup_transport(params):
    if guarded:
        process = _open_owned_stdio(params, sys.stderr)
        async with _explicit_stdio_client(process, params):
            yield
    else:
        async with stdio_client(params):
            yield

async def run():
    if guarded:
        arm()
        replace(3)
    else:
        signal.setitimer(signal.ITIMER_REAL, 3)
    params = StdioServerParameters(command=sys.executable, args=['-c', sys.argv[2], str(home)])
    async with startup_transport(params):
        await asyncio.sleep(10)

asyncio.run(run())
"""

_SUCCESSOR = """
import sys
from pathlib import Path
from gateway import run_bootstrap as boot
from gateway.runtime_ownership import process_ownership

home = Path(sys.argv[1])
if hasattr(boot, '_claim_reserved_startup'):
    from gateway import startup_guardian_receipts
    startup_guardian_receipts._boot_scope = lambda: ('fixture-boot', None)
    process_ownership.reserve([home], pending_claim=True)
    assert boot._claim_reserved_startup(standalone=False)[0]
else:
    from gateway.status import get_running_pid, write_pid_file
    get_running_pid()
    process_ownership.reserve([home])
    write_pid_file()
"""

_PAYLOAD = """
import fcntl, signal, sys, time
from pathlib import Path
home = Path(sys.argv[1])
signal.signal(signal.SIGTERM, signal.SIG_IGN)
with (home / 'resource').open('w') as stream:
    fcntl.flock(stream, fcntl.LOCK_EX)
    (home / 'holding').touch()
    deadline = time.monotonic() + 15
    while not (home / 'release').exists() and time.monotonic() < deadline:
        time.sleep(0.01)
"""


@contextmanager
def _resource_owner(home, env):
    with subprocess.Popen([sys.executable, "-c", _OWNER, str(home), _PAYLOAD], env=env,
                          start_new_session=True, stderr=subprocess.PIPE) as owner:
        try:
            assert wait_until(lambda: (home / "holding").exists() or owner.poll() is not None, timeout=8)
            assert (home / "holding").exists(), owner.stderr.read() if owner.poll() is not None else ""
            yield owner
        finally:
            (home / "release").touch()
            if owner.poll() is None:
                owner.kill()


def test_deadline_in_stdio_registration_gap_releases_before_successor_claim(tmp_path):
    import fcntl

    pytest.importorskip("mcp")
    env = dict(os.environ, HOME=str(tmp_path), HERMES_HOME=str(tmp_path))
    with _resource_owner(tmp_path, env) as owner:
        assert owner.wait(timeout=8) in (-signal.SIGALRM, 75)
        successor = subprocess.run([sys.executable, "-c", _SUCCESSOR, str(tmp_path)],
                                   env=env, capture_output=True, timeout=8, check=False)
        assert successor.returncode == 0, successor.stderr.decode()
        with (tmp_path / "resource").open() as resource:
            fcntl.flock(resource, fcntl.LOCK_EX | fcntl.LOCK_NB)
