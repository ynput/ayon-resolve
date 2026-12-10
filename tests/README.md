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
  with its window, to watch or debug. A Resolve that already runs is
  used as it is, window included, and only one Resolve can run at a
  time.
- **ayon-core**: `--core`, `AYON_CORE_ROOT`, the launcher's ayon-core
  (`ayon run`), or an `ayon-core` checkout next to this repository (or
  next to a parent folder, for worktrees).
- **uv**: runs pytest in Python 3.11 (`--python`) with
  `requirements-resolve.txt`. Without uv, pytest runs in the Python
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
Tests that rename timeline items are skipped when Resolve cannot
(`TimelineItem.SetName` is in the API of Resolve 20.3).

## How it works

Resolve runs its scripts in a separate Python process, as the AYON
menu does, so pytest runs outside Resolve and connects through
`DaVinciResolveScript` (`RESOLVE_SCRIPT_API`, `RESOLVE_SCRIPT_LIB`, set
by the runner like `hooks/pre_resolve_setup.py` does). The connection is
set as `ayon_resolve.api.bmdvr`, so the addon's code talks to the same
Resolve.

The tests work in a new project, `ayon_tests_<id>`, which is deleted at
the end; the project open before is loaded back. An unsaved
"Untitled Project" is left, so save your work before running against a
Resolve you use.

The creators run with a stub create context, without a server, as in
ayon-hiero's `tests/hiero`. Tests marked `xfail(strict=True)` describe
known problems: they fail once the problem is fixed, so the mark can be
dropped.
