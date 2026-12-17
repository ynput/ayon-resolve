"""Python install folder of `RESOLVE_PYTHON3_HOME` (#147).

Resolve 21+ silently falls back to its bundled Python, which cannot load
AYON, when `PYTHON3HOME` is not a Python install folder. The pre-launch
hook checks the folder, tries its parent (a `bin` or `Scripts` folder is
the usual mistake) and stops the launch otherwise.

The hook checks run on fake install folders for both layouts, so they do
not need Resolve. The last test starts Resolve with the environment the
hook makes and asks Resolve's own Python for its `sys.prefix`.
"""
import importlib
import logging
import os
import platform
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
from conftest import CONNECT_TIMEOUT, _quit, _scriptapp

HOST_PLATFORM = platform.system().lower()


@pytest.fixture(scope="module")
def hook_module():
    """The hook's module; `ayon_applications` is stubbed when missing."""
    with pytest.MonkeyPatch.context() as patch:
        try:
            import ayon_applications  # noqa: F401
        except ImportError:
            stub = types.ModuleType("ayon_applications")
            stub.PreLaunchHook = object
            stub.LaunchTypes = types.SimpleNamespace(local="local")
            stub.ApplicationLaunchFailed = type(
                "ApplicationLaunchFailed", (Exception,), {}
            )
            patch.setitem(sys.modules, "ayon_applications", stub)
        yield importlib.import_module(
            "ayon_resolve.hooks.pre_resolve_setup"
        )


def make_hook(module, value, executable="/resolve/bin/resolve"):
    hook = module.PreLaunchResolveSetup.__new__(
        module.PreLaunchResolveSetup
    )
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": ""}
    if value is not None:
        env["RESOLVE_PYTHON3_HOME"] = value
    hook.launch_context = types.SimpleNamespace(
        env=env, executable=executable
    )
    hook.log = logging.getLogger("test_python3_home")
    return hook


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def make_install(root, layout):
    """Fake Python install folder; returns it."""
    if layout == "windows":
        touch(root / "python.exe")
        touch(root / "Lib" / "os.py")
        (root / "Scripts").mkdir()
    elif layout == "windows embeddable":
        touch(root / "python.exe")
        touch(root / "python311.zip")
    else:
        touch(root / "bin" / "python3")
        if layout == "posix":
            touch(root / "lib" / "python3.11" / "os.py")
        elif layout == "posix lib64":
            touch(root / "lib64" / "python3.11" / "os.py")
        elif layout == "posix zipped":
            touch(root / "lib" / "python311.zip")
        elif layout == "shared prefix":  # /opt/homebrew: no stdlib in lib
            touch(root / "lib" / "node_modules" / "npm" / "index.js")
        elif layout == "venv":
            touch(root / "pyvenv.cfg")
            (root / "lib" / "python3.11" / "site-packages").mkdir(
                parents=True
            )
    return root


def platform_of(layout):
    return "windows" if layout.startswith("windows") else "linux"


@pytest.mark.parametrize(
    "layout",
    [
        "posix",
        "posix lib64",
        "posix zipped",
        "windows",
        "windows embeddable",
    ],
)
def test_install_folder_is_used(hook_module, tmp_path, layout):
    install = make_install(tmp_path / "python", layout)
    hook = make_hook(hook_module, str(install))

    assert hook._get_python3_home(platform_of(layout)) == install


@pytest.mark.parametrize(
    "layout, inner, suffix",
    [
        ("posix", "bin", ""),
        ("posix", "bin", "/"),
        ("posix", "lib", ""),
        ("windows", "Scripts", ""),
    ],
)
def test_folder_inside_install_steps_up(
    hook_module, tmp_path, caplog, layout, inner, suffix
):
    install = make_install(tmp_path / "python", layout)
    hook = make_hook(hook_module, str(install / inner) + suffix)

    with caplog.at_level(logging.WARNING, logger="test_python3_home"):
        assert hook._get_python3_home(platform_of(layout)) == install

    assert "is not a Python install folder" in caplog.text
    assert str(install) in caplog.text


@pytest.mark.parametrize(
    "layout, inner, launch_platform",
    [
        ("shared prefix", "", "linux"),
        ("shared prefix", "bin", "linux"),
        ("venv", "", "linux"),
        ("venv", "bin", "linux"),
        ("empty", "", "linux"),
        ("empty", "", "windows"),
        # A layout of the other platform is not what Resolve runs here
        ("windows", "", "linux"),
        ("posix", "", "windows"),
    ],
)
def test_no_install_stops_launch(
    hook_module, tmp_path, layout, inner, launch_platform
):
    install = tmp_path / "python"
    install.mkdir()
    if layout != "empty":
        make_install(install, layout)
    hook = make_hook(hook_module, str(install / inner))

    with pytest.raises(
        hook_module.ApplicationLaunchFailed, match="No Python 3 install"
    ):
        hook._get_python3_home(launch_platform)


@pytest.mark.parametrize(
    "value, message",
    [
        (None, "is not set"),
        ("", "is not set"),
        ("   ", "is not set"),
        ("{tmp}/missing", "does not exist"),
    ],
)
def test_unset_or_missing_stops_launch(hook_module, tmp_path, value, message):
    if value:
        value = value.format(tmp=tmp_path)
    hook = make_hook(hook_module, value)

    with pytest.raises(hook_module.ApplicationLaunchFailed, match=message):
        hook._get_python3_home("linux")


def test_home_and_spaces_in_value(hook_module, tmp_path, monkeypatch):
    install = make_install(tmp_path / "python", "posix")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    for value in ("~/python", f"  {install}  "):
        hook = make_hook(hook_module, value)
        assert hook._get_python3_home("linux") == install, value


def test_python_homes_set_for_resolve(hook_module, tmp_path, monkeypatch):
    layout = "windows" if HOST_PLATFORM == "windows" else "posix"
    install = make_install(tmp_path / "python", layout)
    monkeypatch.setattr(hook_module, "setup", lambda env: None)
    hook = make_hook(hook_module, str(install))
    monkeypatch.setattr(hook, "_resolve_python_has_pyside6", lambda _: False)

    hook.execute()

    env = hook.launch_context.env
    assert env["PYTHONHOME"] == install.as_posix()
    assert env["PYTHON3HOME"] == install.as_posix()


def _resolve_python_prefix(app, out_file):
    """`sys.prefix` of the Python that runs scripts inside Resolve."""
    code = f"import sys; open({str(out_file)!r}, 'w').write(sys.prefix)"
    app.Fusion().Execute(f"!Py3: {code}")
    deadline = time.time() + 30
    while not out_file.exists() and time.time() < deadline:
        time.sleep(1)
    if not out_file.exists():
        pytest.fail("Resolve's Python did not run the script")
    return out_file.read_text()


def test_resolve_runs_python_from_hook(hook_module, tmp_path, monkeypatch):
    """Resolve uses the install folder the hook found from its `bin`."""
    executable = os.environ.get("RESOLVE_EXECUTABLE", "")
    if not os.path.exists(executable):
        pytest.skip("RESOLVE_EXECUTABLE not found")
    if _scriptapp() is not None:
        pytest.skip("Resolve already runs: this test starts its own")
    python3_home = Path(
        os.environ.get("RESOLVE_TESTS_PYTHON3_HOME") or sys.base_prefix
    )
    if not hook_module.PreLaunchResolveSetup._is_python3_install(
        python3_home, HOST_PLATFORM
    ):
        pytest.skip(
            f"No Python install at {python3_home}:"
            " set RESOLVE_TESTS_PYTHON3_HOME"
        )
    inner = "Lib" if HOST_PLATFORM == "windows" else "bin"

    # Do not copy the AYON utility scripts into Resolve
    monkeypatch.setattr(hook_module, "setup", lambda env: None)
    hook = make_hook(hook_module, str(python3_home / inner), executable)
    hook.launch_context.env = dict(
        os.environ, RESOLVE_PYTHON3_HOME=str(python3_home / inner)
    )
    hook.execute()

    process = subprocess.Popen(
        [executable, "-nogui"],
        env=hook.launch_context.env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    app = None
    try:
        deadline = time.time() + CONNECT_TIMEOUT
        while app is None and time.time() < deadline:
            if process.poll() is not None:
                pytest.fail(f"Resolve ended with code {process.returncode}")
            time.sleep(2)
            app = _scriptapp()
        if app is None:
            pytest.fail("Resolve does not answer scripts")
        prefix = _resolve_python_prefix(app, tmp_path / "prefix.txt")
    finally:
        _quit(app, process)

    assert Path(prefix).resolve() == python3_home.resolve()
