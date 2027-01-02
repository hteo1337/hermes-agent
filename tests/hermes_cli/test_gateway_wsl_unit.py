from hermes_cli import gateway_wsl_unit


def test_ssh_caller_without_windows_path_accepts_the_gateways_tool_dirs(monkeypatch):
    monkeypatch.setattr(gateway_wsl_unit, "is_wsl", lambda: True)
    monkeypatch.setattr(gateway_wsl_unit.shutil, "which", lambda name: None)
    ps = "/mnt/c/WINDOWS/System32/WindowsPowerShell/v1.0"
    unit = '[Service]\nEnvironment="PATH={}"\nExecStart=x\n'
    expected = unit.format(f"/usr/bin:/mnt/c/WINDOWS/system32:{ps}/")

    installed = unit.format(f"/usr/bin:{ps}:/mnt/c/WINDOWS/system32:{ps}/")
    assert gateway_wsl_unit.drop_repeated_interop_dirs(installed, expected) == expected
    # Any other difference still counts as outdated.
    other = unit.format(f"/usr/bin:/mnt/d/Windows/System32:/mnt/c/WINDOWS/system32:{ps}/")
    assert gateway_wsl_unit.drop_repeated_interop_dirs(other, expected) == other
    # A caller that does resolve the tools compares strictly, as before.
    monkeypatch.setattr(gateway_wsl_unit.shutil, "which", lambda name: "/mnt/c/WINDOWS/system32/cmd.exe")
    assert gateway_wsl_unit.drop_repeated_interop_dirs(installed, expected) == installed
