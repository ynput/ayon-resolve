# Tests against DaVinci Resolve

The tests in `tests/resolve` drive a real DaVinci Resolve: they import
media, build timelines and run the creators on them. They are not part
of CI: they need a Resolve Studio licence and a display.

## Run

```shell
python tests/run_resolve_tests.py
python tests/run_resolve_tests.py --core ../ayon-core
python tests/run_resolve_tests.py -- -k rename_off
```

Arguments after `--` go to pytest. The exit code is pytest's; a JUnit
report goes to `tests/.results/`.

What the runner needs:

- **DaVinci Resolve Studio** with Preferences > System > General >
  External scripting using: **Local**. The free Resolve does not answer
  scripts from outside. A Resolve that does not answer is started
  (`--resolve`, `RESOLVE_EXECUTABLE`, or the usual install path) and
  quit at the end. Tested with Resolve Studio 21.2 on macOS.
- **ayon-core**: `--core`, `AYON_CORE_ROOT`, the launcher's ayon-core
  (`ayon run`), or an `ayon-core` checkout next to this repository (or
  next to a parent folder, for worktrees).
- **uv**: runs pytest in Python 3.11 (`--python`) with
  `requirements-resolve.txt`. Without uv, pytest runs in the Python
  that runs the runner, which must have those packages.
- **ffmpeg** (`FFMPEG` or `PATH`): makes the test movies and image
  sequences; tests that need media are skipped without it.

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
