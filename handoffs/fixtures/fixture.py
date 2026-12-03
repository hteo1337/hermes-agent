"""Private macOS acceptance fixtures. Run via one of the three named scripts."""

import os
import plistlib
import pwd
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
SCRATCH = REPO / ".th1-2663-scratch"
CEILING = 8
LABEL = re.compile(r"ai\.hermes\.th12663\.fixture\.[0-9a-f-]{36}")
DIRECTORY_KEYS = (
    "HOME", "HERMES_HOME", "HERMES_RUNTIME_DIR", "TMPDIR", "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "HERMES_MANAGED_DIR",
)
INLINE_ENTRY = "runpy.run_module('hermes_cli.main'"
OWNER_HOOK = """
import ctypes, ipaddress, os, socket, subprocess, sys, time
from pathlib import Path
from hermes_cli import env_loader, managed_scope

def local_only(event, args):
    if event == 'socket.getaddrinfo':
        host = args[0]
    elif event in {{'socket.connect', 'socket.sendto', 'socket.bind'}}:
        if args[0].family not in (socket.AF_INET, socket.AF_INET6):
            return
        host = args[1][0]
    else:
        return
    try:
        if host in (None, 'localhost') or ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError('TH1-2663 fixture requires loopback networking')

# Ignore checkout and machine dotenv layers, even if they are added between runs.
real_assignments = env_loader._dotenv_assignments
def fixture_assignments(path):
    if Path(path).resolve().is_relative_to(Path(os.environ['HOME'])):
        return real_assignments(path)
    return []
env_loader._dotenv_assignments = fixture_assignments
managed_scope.get_managed_dir = lambda: None
sys.addaudithook(local_only)
home = Path(os.environ['HERMES_HOME'])
mode = {mode!r}
if mode != 'survives' and not (home / 'first-boot').exists():
    from hermes_cli.gateway_startup_deadline import configure
    configure()
    (home / 'first-boot').touch(exist_ok=False)
    print(f'fixture first boot: pid={{os.getpid()}} monotonic={{time.monotonic():.6f}}', flush=True)
    if mode == 'launchd':
        writer = subprocess.Popen(['/bin/sleep', '18'], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL)
        print(f'fixture stderr writer: pid={{writer.pid}}', flush=True)
    ctypes.PyDLL(None).sleep(60)
elif mode == 'survives':
    from hermes_cli.gateway_startup_deadline import configure
    configure()
    time.sleep(0.25)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def clean_env(scratch, mode, label):
    env = {
        "HOME": str(scratch / "u"),
        "HERMES_HOME": str(scratch / "h"),
        "HERMES_RUNTIME_DIR": str(scratch / "r"),
        "TMPDIR": str(scratch / "t"),
        "XDG_CACHE_HOME": str(scratch / "cache"),
        "XDG_CONFIG_HOME": str(scratch / "config"),
        "XDG_DATA_HOME": str(scratch / "data"),
        "XDG_RUNTIME_DIR": str(scratch / "run"),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HERMES_MANAGED_DIR": str(scratch / "managed"),
        "HERMES_STARTUP_WATCHDOG": "0",
        "HERMES_GATEWAY_NO_SUPERVISE": "1",
    }
    if mode == "launchd":
        env["HERMES_SUPERVISED_CHILD"] = "1"
        env["HERMES_LAUNCHD_LABEL"] = label
    return env


def owner_command(args, mode):
    from hermes_cli._launchers import runtime_command

    command = runtime_command(REPO, args, python=sys.executable)
    source = command[3]
    # The generated early arm and bootstrap still run before the injected test latch.
    require(INLINE_ENTRY in source, "generated launcher entry changed")
    hook = f"exec({OWNER_HOOK.format(mode=mode)!r}); "
    command[3] = source.replace(INLINE_ENTRY, hook + INLINE_ENTRY, 1)
    return command


def make_plist(scratch, env, label):
    from hermes_cli import gateway, gateway_launchd

    logs = scratch / "h" / "logs"
    plist = scratch / "job.plist"
    with (
        patch.object(gateway, "get_launchd_label", return_value=label),
        patch.object(gateway, "get_launchd_plist_path", return_value=plist),
        patch.object(gateway, "_stable_service_working_dir", return_value=str(REPO)),
        patch.object(gateway, "get_python_path", return_value=sys.executable),
        patch.object(gateway, "_profile_arg", return_value=""),
    ):
        definition = plistlib.loads(gateway_launchd.generate_launchd_plist().encode())

    from hermes_cli._launchers import runtime_command

    error_log = logs / "gateway.error.log"
    inner = owner_command(["gateway", "run", "--external-supervisor"], "launchd")
    wrapper = runtime_command(
        REPO, ["--error-log", str(error_log), "--", *inner],
        module="hermes_cli.stderr_timestamp", python=sys.executable,
    )
    command = ["/usr/bin/env", "-i", *(f"{key}={value}" for key, value in env.items()), *wrapper]
    definition["ProgramArguments"] = gateway_launchd.launchd_program_arguments(
        command, logs / "gateway.log", error_log,
    )
    definition["EnvironmentVariables"] = env
    definition["ThrottleInterval"] = 10
    definition["ExitTimeOut"] = 10
    plist.write_bytes(plistlib.dumps(definition))


def prepare(mode, label):
    require(not SCRATCH.is_symlink(), "scratch must be a real worktree directory")
    SCRATCH.mkdir(mode=0o700, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="f-", dir=SCRATCH)).resolve()
    env = clean_env(scratch, mode, label)
    for key in DIRECTORY_KEYS:
        Path(env[key]).mkdir()
    home = Path(env["HERMES_HOME"])
    (home / "config.yaml").write_text(
        f"gateway:\n  startup_hard_timeout_seconds: {CEILING}\n"
        "platforms: {}\nplugins:\n  enabled: []\n",
        encoding="utf-8",
    )
    (home / ".env").touch()
    if mode == "launchd":
        os.environ.clear()
        os.environ.update(env)
        sys.path.insert(0, str(REPO))
        make_plist(scratch, env, label)
    print(scratch)


def ready(home):
    from gateway.control_socket import identify_gateway
    from hermes_cli.gateway_runtime import attachable, discover_gateway_endpoint

    payload = identify_gateway(home, timeout=0.5)
    if not payload:
        return None
    discovery = discover_gateway_endpoint(home, timeout=0.5)
    if not attachable(discovery):
        return None
    endpoint = discovery.endpoint
    require(payload["pid"] == endpoint.pid, "owner changed between identify calls")
    return payload, endpoint


def wait_for(check, seconds, description):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.15)
    raise RuntimeError(f"timed out waiting for {description}")


def report_ready(result, home, start):
    from hermes_cli.gateway_client import _session_ticket

    payload, endpoint = result
    require(_session_ticket(home, endpoint), "ready owner refused session admission")
    print(f"ready pid={payload['pid']} start_time={payload['start_time']} "
          f"elapsed={time.monotonic() - start:.3f}s; session ticket minted", flush=True)
    return payload["pid"], payload["start_time"]


def launchd(home, label, start):
    target = f"gui/{os.getuid()}/{label}"
    observed = set()

    def exit_and_retry():
        result = subprocess.run(
            ["/bin/launchctl", "print", target],
            capture_output=True, text=True, timeout=5, check=False,
        )
        result.check_returncode()
        fields = [line.strip() for line in result.stdout.splitlines()
                  if re.match(r"\s*(pid|runs|last exit (code|status)|last terminating signal)\s*=", line)]
        state = tuple(fields)
        if state not in observed:
            observed.add(state)
            print(f"launchd elapsed={time.monotonic() - start:.3f}s {fields}", flush=True)
        return bool(re.search(r"last exit (code|status)\s*=\s*142\b|"
                              r"last terminating signal\s*=\s*(?:14\b|.*\b(?:ALRM|Alarm))",
                              result.stdout, re.IGNORECASE))

    wait_for(exit_and_retry, 40, "launchd exit 142 or SIGALRM")
    pid, _ = report_ready(wait_for(lambda: ready(home), 45, "launchd successor"), home, start)
    first = (home / "logs" / "gateway.log").read_text()
    match = re.search(r"fixture first boot: pid=(\d+)", first)
    require(match and pid != int(match[1]), "launchd successor did not replace the first owner")


def stop_child(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=12)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def standalone(home, start):
    from hermes_cli import gateway_runtime_service, gateway_runtime_start
    from hermes_cli.gateway_runtime import attachable, ensure_gateway_runtime

    children = []

    def fixture_popen(command, **kwargs):
        require(command[1:3] == ["-m", "hermes_cli.main"], "unexpected Popen command")
        child = subprocess.Popen(owner_command(command[3:], "standalone"), **kwargs)
        children.append(child)
        print(f"Popen pid={child.pid} elapsed={time.monotonic() - start:.3f}s", flush=True)
        return child

    try:
        # Keep the actual ensure and detached Popen path. Disable host job discovery and the
        # macOS one-off launchd backend, and inject the early CLI latch into the child command.
        with (
            patch.object(gateway_runtime_service, "discover_existing_gateway_service", return_value=None),
            patch.object(gateway_runtime_start, "start_gateway_job", return_value=None),
            patch.object(gateway_runtime_start, "subprocess",
                         SimpleNamespace(Popen=fixture_popen, DEVNULL=subprocess.DEVNULL)),
        ):
            first = ensure_gateway_runtime(home, timeout=25)
            require(len(children) == 1, f"first ensure did not use Popen: {first}")
            status = children[0].poll()
            print(f"first ensure={first.reason_code} pid={children[0].pid} status={status} "
                  f"elapsed={time.monotonic() - start:.3f}s", flush=True)
            require(first.reason_code == "runtime_exited" and status == -signal.SIGALRM,
                    "first ensure did not observe SIGALRM death")
            require(not (home / ".gateway-planned-stop.json").exists(), "unexpected planned-stop marker")
            second = ensure_gateway_runtime(home, timeout=25)
            require(attachable(second) and len(children) == 2, f"second ensure did not recover: {second}")
            pid, _ = report_ready(wait_for(lambda: ready(home), 5, "Popen successor"), home, start)
            require(pid == children[1].pid and pid != children[0].pid, "unexpected successor identity")
    finally:
        for child in children:
            stop_child(child)


def survives(home, start):
    logfile = home / "logs" / "gateway.log"
    logfile.parent.mkdir(exist_ok=True)
    with logfile.open("wb") as stream:
        child = subprocess.Popen(
            owner_command(["gateway", "run", "--no-supervise"], "survives"),
            stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )
    try:
        def owner_ready():
            require(child.poll() is None, f"owner pid={child.pid} exited {child.returncode} before READY")
            return ready(home)

        identity = report_ready(wait_for(owner_ready, CEILING + 4, "initial readiness"), home, start)
        match = re.search(rf"Gateway startup deadline ready: pid={child.pid} seconds=([\d.]+)",
                          logfile.read_text())
        require(identity[0] == child.pid and match and float(match[1]) < CEILING,
                "owner did not become ready before the short ceiling")
        time.sleep(2 * CEILING)
        observed = report_ready(wait_for(lambda: ready(home), 5, "post-ceiling readiness"), home, start)
        require(child.poll() is None and observed == identity, "owner changed after readiness")
        print(f"owner pid={child.pid} still alive at least {2 * CEILING}s after READY", flush=True)
    finally:
        stop_child(child)


def main():
    action, mode, label, *paths = sys.argv[1:]
    require(mode in {"launchd", "standalone", "survives"}, "unknown fixture")
    require(bool(LABEL.fullmatch(label)) if mode == "launchd" else not label, "unsafe fixture label")
    native_home = Path.home() / ".hermes"
    account_home = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".hermes"
    inherited = os.environ.get("HERMES_HOME")
    forbidden = {native_home.resolve(), account_home.resolve()}
    if inherited:
        require(Path(inherited).expanduser().resolve() not in forbidden, "HERMES_HOME resolves to the live home")
    require(not any((REPO / name).exists() for name in (".env", ".op.env")),
            "fixture requires a checkout without project dotenv files")
    if action == "prepare":
        prepare(mode, label)
        return
    require(action == "run" and len(paths) == 1, "invalid fixture action")
    scratch = Path(paths[0]).resolve()
    require(scratch.parent == SCRATCH and scratch.name.startswith("f-"), "unsafe scratch path")
    env = clean_env(scratch, mode, label)
    home = Path(env["HERMES_HOME"])
    for key in DIRECTORY_KEYS:
        path = Path(env[key])
        require(not path.is_symlink() and path.resolve().parent == scratch and path.resolve() not in forbidden,
                f"unsafe fixture directory: {key}")
    os.environ.clear()
    os.environ.update(env)
    sys.path.insert(0, str(REPO))
    start = time.monotonic()
    try:
        if mode == "launchd":
            launchd(home, label, start)
        elif mode == "standalone":
            standalone(home, start)
        else:
            survives(home, start)
    finally:
        for path in sorted((home / "logs").glob("*.log")):
            print(f"--- {path} (last 35 lines) ---", flush=True)
            print("\n".join(path.read_text(errors="replace").splitlines()[-35:]), flush=True)


if __name__ == "__main__":
    main()
