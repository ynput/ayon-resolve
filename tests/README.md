# Tests against DaVinci Resolve

The tests in `tests/resolve` drive a real DaVinci Resolve: they import
media, build timelines and run the creators on them. Resolve runs
headless, without a window, so it does not take the mouse or keyboard
while the tests run. They are not part of CI: they need a Resolve Studio
licence.

## Run

```shell
python tests/run_resolve_tests.py
python tests/run_resolve_tests.py --core ../ayon-core
python tests/run_resolve_tests.py --gui
python tests/run_resolve_tests.py -- -k rename_off
```

On Windows run it with `py tests\run_resolve_tests.py` or `python`, the
same arguments.

Arguments after `--` go to pytest. The exit code is pytest's; a JUnit
report goes to `tests/.results/`.

What the runner needs:

- **DaVinci Resolve Studio** with Preferences > System > General >
  External scripting using: **Local**. The free Resolve does not answer
  scripts from outside. Close Resolve before the run: the tests then
  start it headless (`-nogui`) and quit it at the end. `--gui` starts it
  with its window, to watch or debug; so does setting `RESOLVE_TESTS_GUI`
  to anything but `0`, `false`, `no` or `off`. A Resolve that already runs is
  used as it is, window included, and only one Resolve can run at a
  time. See "Safety" below before running against a Resolve you work in.
- **ayon-core**: `--core`, `AYON_CORE_ROOT`, the launcher's ayon-core
  (`ayon run`), or an `ayon-core` checkout next to this repository (or
  next to a parent folder, for worktrees).
- **uv**: runs pytest in Python 3.11 (`--python`) with
  `requirements-resolve.txt`; the first run downloads them, PySide6
  included, which takes a while. Without uv, pytest runs in the Python
  that runs the runner, which must have those packages.

The test media is committed in `tests/resolve/resources` (a ProRes movie
and a PNG sequence, which Resolve reads on every platform) and copied
under the names the tests need, so no tool makes media during the run.

## Platforms

The runner finds Resolve at its default install location, as in
Blackmagic's scripting README (in `Developer/Scripting`):

| | Scripting API (`RESOLVE_SCRIPT_API`) | Library (`RESOLVE_SCRIPT_LIB`) | Executable (`RESOLVE_EXECUTABLE`) |
|---|---|---|---|
| Windows | `%PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting` | `%ProgramFiles%\Blackmagic Design\DaVinci Resolve\fusionscript.dll` | `%ProgramFiles%\Blackmagic Design\DaVinci Resolve\Resolve.exe` |
| macOS | `/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting` | `/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so` | `/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/MacOS/Resolve` |
| Linux | `/opt/resolve/Developer/Scripting` | `/opt/resolve/libs/Fusion/fusionscript.so` | `/opt/resolve/bin/resolve` |

Set those variables (or `--resolve`) for another install location; the
runner stops with the missing path when the scripting files are not
found.

Tested with Resolve Studio 21.2 on macOS, headless and with its window.
Windows and Linux use the same code with their own paths, not run yet.

## Safety

The tests create a project, `ayon_tests_<id>`, in the current Resolve
database and delete it at the end; leftovers of a run that was killed
are deleted at the next start. They refuse to run on a database that is
not a Disk database, so test projects do not reach a shared one.

When the tests start Resolve themselves, nothing of yours is open and
there is nothing to lose. On a Resolve that already runs, creating the
test project closes the open project: the tests save a named project
first and load it back at the end (it must be in the current project
folder). An unsaved "Untitled Project" cannot be saved by script (Resolve
asks for a name and blocks), so the tests stop without touching anything
when it has timelines, and replace it when it is empty.

## How it works

Resolve runs its scripts in a separate Python process, as the AYON
menu does, so pytest runs outside Resolve and connects through
`DaVinciResolveScript`. The runner sets `RESOLVE_SCRIPT_API` and
`RESOLVE_SCRIPT_LIB` like `hooks/pre_resolve_setup.py` does, and
`RESOLVE_TESTS_GUI=1` for `--gui`. The connection is set as
`ayon_resolve.api.bmdvr`, so the addon's code talks to the same Resolve.

The creators run with a stub create context, without a server, as in
ayon-hiero's `tests/hiero`. The hierarchy check mirrors what core's
`ExtractHierarchyToAYON` does (it slugifies every folder name); it does
not run that plugin.

`test_python3_home.py` checks the `RESOLVE_PYTHON3_HOME` folder check of
`hooks/pre_resolve_setup.py` on fake install folders of both layouts,
without Resolve. Its last test gives the hook the `bin` (Windows: `Lib`)
folder of a real Python install, starts its own Resolve headless with the
environment the hook makes and asks Resolve's own Python for its
`sys.prefix`, which must be that install, not Resolve's bundled Python.
The install is the Python that runs pytest, or `RESOLVE_TESTS_PYTHON3_HOME`;
the test is skipped when a Resolve already runs.

Tests marked `xfail(strict=True, raises=...)` describe known problems:
they fail once the problem is fixed, so the mark can be dropped. `raises`
keeps a broken setup from counting as the expected failure.
