"""Real MCP handshake through the standalone gateway's admitted stdio process."""

import asyncio
import os
import sys

import pytest

from gateway import startup_guardian
from gateway.runtime_ownership import ProfileOwnership
from hermes_cli import process_identity
from tools.mcp import client as mcp_tool
from tools.mcp import lifecycle as mcp_tool_lifecycle


_SERVER = """
import fcntl, json, os, sys
with open(sys.argv[1], 'w') as lease:
    fcntl.flock(lease, fcntl.LOCK_EX)
    for line in sys.stdin:
        request = json.loads(line)
        if request['method'] == 'initialize':
            result = {'protocolVersion': request['params']['protocolVersion'],
                      'capabilities': {'tools': {}},
                      'serverInfo': {'name': 'lease-β', 'version': '1'}}
        elif request['method'] == 'tools/list':
            result = {'tools': [{'name': 'check', 'inputSchema': {'type': 'object'}}]}
        else:
            continue
        print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result},
                         ensure_ascii=False), flush=True)
"""


@pytest.mark.platforms("posix")
def test_guarded_stdio_uses_a_process_handle_without_pid_discovery(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    import fcntl
    import uuid

    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(process_identity, "_gateway_phase", "legacy")
    monkeypatch.setattr(process_identity, "_gateway_guarded_factory", None)
    monkeypatch.setattr(startup_guardian, "_boot_scope", lambda: ("fixture-boot", None))
    process_identity.begin_gateway_startup()
    process_identity.fence_gateway_owner_descriptors()
    ownership = ProfileOwnership()
    ownership.reserve([home], pending_claim=True)
    guardian = startup_guardian.StartupGuardian([home], generation=uuid.uuid4().hex)
    process_identity.classify_gateway_startup(guardian.spawn)

    def forbidden(*args, **kwargs):
        pytest.fail("guarded stdio tried to scan or register numeric child identities")

    monkeypatch.setattr(mcp_tool_lifecycle, "_snapshot_child_pids", forbidden)
    monkeypatch.setattr(mcp_tool_lifecycle, "_kill_orphaned_mcp_children", forbidden)
    lease_path = tmp_path / "resource"
    task = mcp_tool.MCPServerTask("guarded")

    async def serve(session, timeout, *, mark_lifecycle):
        async with asyncio.timeout(timeout):
            initialized = await session.initialize()
            assert initialized.model_dump(by_alias=True)["serverInfo"]["name"] == "lease-β"
            assert [tool.name for tool in (await session.list_tools()).tools] == ["check"]
            with lease_path.open() as lease:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # READY cannot move this connection back onto SDK numeric cleanup.
            process_identity.finish_gateway_startup()
        return "ok"

    task._serve_session = serve
    try:
        assert asyncio.run(task._run_stdio({
            "command": sys.executable, "args": ["-c", _SERVER, os.fspath(lease_path)],
            "connect_timeout": 5,
        })) == "ok"
        with lease_path.open() as lease:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        guardian.cancel_all()
        ownership.close()
