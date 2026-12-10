"""Run the tests of 'tests/resolve' against DaVinci Resolve Studio.

Resolve runs its scripts in a separate Python process, like the AYON
menu does, so pytest runs outside Resolve and talks to it through
'DaVinciResolveScript'. The tests start Resolve when none answers and
quit it at the end.

    python tests/run_resolve_tests.py
    python tests/run_resolve_tests.py --core ../ayon-core
    python tests/run_resolve_tests.py -- -k rename_off

Arguments after '--' go to pytest. The exit code is pytest's.
"""
import argparse
import os
import platform
import shutil
import subprocess
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
RESOLVE_TESTS = os.path.join(TESTS_DIR, "resolve")
REQUIREMENTS = os.path.join(TESTS_DIR, "requirements-resolve.txt")
RESULTS_DIR = os.path.join(TESTS_DIR, ".results")

# Same locations as 'client/ayon_resolve/hooks/pre_resolve_setup.py'
SCRIPT_API = {
    "windows": (
        "{PROGRAMDATA}/Blackmagic Design/DaVinci Resolve/Support"
        "/Developer/Scripting"
    ),
    "darwin": (
        "/Library/Application Support/Blackmagic Design/DaVinci Resolve"
        "/Developer/Scripting"
    ),
    "linux": "/opt/resolve/Developer/Scripting",
}
SCRIPT_LIB = {
    "windows": (
        "C:/Program Files/Blackmagic Design/DaVinci Resolve/fusionscript.dll"
    ),
    "darwin": (
        "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents"
        "/Libraries/Fusion/fusionscript.so"
    ),
    "linux": "/opt/resolve/libs/Fusion/fusionscript.so",
}
EXECUTABLE = {
    "windows": (
        "C:/Program Files/Blackmagic Design/DaVinci Resolve/Resolve.exe"
    ),
    "darwin": (
        "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/MacOS"
        "/Resolve"
    ),
    "linux": "/opt/resolve/bin/resolve",
}


def _client_folder(candidates):
    for candidate in candidates:
        for client in (os.path.join(candidate, "client"), candidate):
            if os.path.isdir(os.path.join(client, "ayon_core")):
                return os.path.abspath(client)
    return None


def find_core_client(core_arg):
    """Client folder of ayon-core: argument, env, launcher or a sibling."""
    explicit = [
        path for path in (core_arg, os.environ.get("AYON_CORE_ROOT")) if path
    ]
    if explicit:
        return _client_folder(explicit)
    try:
        import ayon_core  # with `ayon run`, the launcher's ayon-core

        return os.path.dirname(os.path.dirname(ayon_core.__file__))
    except ImportError:
        pass
    # An 'ayon-core' checkout next to this repository or next to a parent
    # folder (worktrees live deeper than the main checkout).
    siblings = []
    folder = REPO_ROOT
    for _ in range(4):
        folder = os.path.dirname(folder)
        siblings.append(os.path.join(folder, "ayon-core"))
    return _client_folder(siblings)


def main():
    argv = sys.argv[1:]
    pytest_args = []
    if "--" in argv:
        index = argv.index("--")
        argv, pytest_args = argv[:index], argv[index + 1:]

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--core", help="ayon-core checkout")
    parser.add_argument(
        "--resolve", help="Resolve executable, started when none answers"
    )
    parser.add_argument(
        "--python",
        default="3.11",
        help="Python version for uv (default: 3.11, as the AYON launcher)",
    )
    args = parser.parse_args(argv)

    system = platform.system().lower()
    core_client = find_core_client(args.core)
    if not core_client:
        print("ayon-core not found: pass --core or set AYON_CORE_ROOT")
        return 2

    env = dict(os.environ)
    script_api = SCRIPT_API[system].format(
        PROGRAMDATA=env.get("PROGRAMDATA", "")
    )
    env.setdefault("RESOLVE_SCRIPT_API", script_api)
    env.setdefault("RESOLVE_SCRIPT_LIB", SCRIPT_LIB[system])
    env.setdefault(
        "RESOLVE_EXECUTABLE", args.resolve or EXECUTABLE[system]
    )
    paths = [
        os.path.join(REPO_ROOT, "client"),
        core_client,
        # vendored modules of ayon-core ('qargparse'), as AYON adds them
        os.path.join(core_client, "ayon_core", "vendor", "python"),
        os.path.join(env["RESOLVE_SCRIPT_API"], "Modules"),
    ]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["QT_API"] = "pyside6"
    env["AYON_LOG_NO_COLORS"] = "1"
    # set by the AYON launcher; 'ayon_resolve.api.menu' reads it on import
    env.setdefault("AYON_MENU_LABEL", "AYON")

    os.makedirs(RESULTS_DIR, exist_ok=True)
    pytest_cmd = [
        "-m", "pytest",
        "-c", os.path.join(RESOLVE_TESTS, "pytest.ini"),
        "--rootdir", RESOLVE_TESTS,
        "--junitxml", os.path.join(RESULTS_DIR, "junit.xml"),
        RESOLVE_TESTS,
        *pytest_args,
    ]
    uv = shutil.which("uv")
    if uv:
        cmd = [
            uv, "run", "--no-project", "--quiet",
            "--python", args.python,
            "--with-requirements", REQUIREMENTS,
            "python", *pytest_cmd,
        ]
    else:
        print("uv not found: running pytest with this Python")
        cmd = [sys.executable, *pytest_cmd]

    print("ayon-core:", core_client)
    print("Resolve:  ", env["RESOLVE_EXECUTABLE"])
    return subprocess.call(cmd, cwd=REPO_ROOT, env=env)


if __name__ == "__main__":
    sys.exit(main())
