"""Run the tests of 'tests/resolve' against DaVinci Resolve Studio.

Resolve runs its scripts in a separate Python process, like the AYON
menu does, so pytest runs outside Resolve and talks to it through
'DaVinciResolveScript'. The tests start Resolve when none answers,
headless ('-nogui') unless '--gui' is given, and quit it at the end.
Works on Windows, macOS and Linux.

    python tests/run_resolve_tests.py
    python tests/run_resolve_tests.py --core ../ayon-core
    python tests/run_resolve_tests.py --gui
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

def resolve_locations(system, environ):
    """Scripting API folder, scripting library and executable of Resolve.

    The default install locations, as in Blackmagic's scripting README and
    'client/ayon_resolve/hooks/pre_resolve_setup.py'. None for a platform
    Resolve does not run on.
    """
    if system == "windows":
        program_data = environ.get("PROGRAMDATA") or "C:\\ProgramData"
        program_files = environ.get("PROGRAMFILES") or "C:\\Program Files"
        install = os.path.join(
            program_files, "Blackmagic Design", "DaVinci Resolve"
        )
        return {
            "api": os.path.join(
                program_data, "Blackmagic Design", "DaVinci Resolve",
                "Support", "Developer", "Scripting",
            ),
            "lib": os.path.join(install, "fusionscript.dll"),
            "executable": os.path.join(install, "Resolve.exe"),
        }
    if system == "darwin":
        app = "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents"
        return {
            "api": (
                "/Library/Application Support/Blackmagic Design"
                "/DaVinci Resolve/Developer/Scripting"
            ),
            "lib": app + "/Libraries/Fusion/fusionscript.so",
            "executable": app + "/MacOS/Resolve",
        }
    if system == "linux":
        return {
            "api": "/opt/resolve/Developer/Scripting",
            "lib": "/opt/resolve/libs/Fusion/fusionscript.so",
            "executable": "/opt/resolve/bin/resolve",
        }
    return None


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
        "--gui",
        action="store_true",
        help="start Resolve with its window (default: '-nogui', headless)",
    )
    parser.add_argument(
        "--python",
        default="3.11",
        help="Python version for uv (default: 3.11, as the AYON launcher)",
    )
    args = parser.parse_args(argv)

    system = platform.system().lower()
    locations = resolve_locations(system, os.environ)
    if locations is None:
        print("DaVinci Resolve does not run on {}".format(platform.system()))
        return 2

    core_client = find_core_client(args.core)
    if not core_client:
        print("ayon-core not found: pass --core or set AYON_CORE_ROOT")
        return 2

    env = dict(os.environ)
    env.setdefault("RESOLVE_SCRIPT_API", locations["api"])
    env.setdefault("RESOLVE_SCRIPT_LIB", locations["lib"])
    if args.resolve:
        env["RESOLVE_EXECUTABLE"] = args.resolve
    env.setdefault("RESOLVE_EXECUTABLE", locations["executable"])
    for key in ("RESOLVE_SCRIPT_API", "RESOLVE_SCRIPT_LIB"):
        if not os.path.exists(env[key]):
            print(
                "{} not found: {}\nIs DaVinci Resolve Studio installed?"
                " Set {} for another install location.".format(
                    key, env[key], key
                )
            )
            return 2
    if args.gui:
        env["RESOLVE_TESTS_GUI"] = "1"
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
