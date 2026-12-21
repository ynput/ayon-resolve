"""Fixtures for tests that drive a running DaVinci Resolve Studio.

The tests run outside Resolve, like the AYON menu, and connect through
'DaVinciResolveScript' (Preferences > System > General > External
scripting using: Local). A Resolve that does not answer is started
headless ('-nogui': no window, the scripting API works the same) and quit
at the end; setting RESOLVE_TESTS_GUI (to anything but 0, false, no or
off) starts it with its window. A Resolve that already runs is used as it
is. The tests work in a throwaway project that
is deleted afterwards; the project open before is loaded back.
"""
import os
import shutil
import subprocess
import time
import types
import uuid
import warnings

import pytest

CONNECT_TIMEOUT = 120
LOAD_TIMEOUT = 60
# Resolve names a project that was never saved 'Untitled Project' or
# 'Untitled Project <timestamp>'. SaveProject on it opens a dialog that
# blocks the scripting call, so it is never saved or loaded by name.
UNTITLED = "Untitled Project"
PROJECT_PREFIX = "ayon_tests_"

# Test media, made once ('resources/README.md'): Resolve reads ProRes and
# PNG on Windows, macOS and Linux.
RESOURCES = os.path.join(os.path.dirname(__file__), "resources")
MOVIE = os.path.join(RESOURCES, "clip.mov")
SEQUENCE_DIR = os.path.join(RESOURCES, "sequence")
FIRST_FRAME = 1001
LAST_FRAME = 1012


def _gui_requested():
    """RESOLVE_TESTS_GUI set to a value that is not an 'off' one."""
    value = os.environ.get("RESOLVE_TESTS_GUI", "").strip().lower()
    return value not in ("", "0", "false", "no", "off")


def _scriptapp():
    try:
        import DaVinciResolveScript
    except ImportError:
        pytest.exit(
            "DaVinciResolveScript not importable: run the tests with"
            " `python tests/run_resolve_tests.py`",
            returncode=2,
        )
    return DaVinciResolveScript.scriptapp("Resolve")


def _quit(app, process):
    """End the Resolve the tests started, even when it does not answer."""
    try:
        app.Quit()
    except Exception:  # Resolve is gone or hangs: kill it below
        pass
    try:
        process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        process.kill()


def _wait_until_loaded(app):
    """Wait for the project manager: it answers before Resolve is ready."""
    deadline = time.time() + LOAD_TIMEOUT
    while time.time() < deadline:
        manager = app.GetProjectManager()
        if manager and manager.GetCurrentProject():
            return
        time.sleep(1)
    pytest.exit("Resolve did not finish loading", returncode=2)


@pytest.fixture(scope="session")
def resolve_session():
    """The Resolve app, set as 'ayon_resolve.api.bmdvr'.

    Namespace of 'app' and 'started': whether the tests started this
    Resolve and so quit it at the end.
    """
    app = _scriptapp()
    process = None
    if app is None:
        executable = os.environ.get("RESOLVE_EXECUTABLE")
        if not executable or not os.path.exists(executable):
            pytest.exit(
                "No Resolve answers and its executable is not found:"
                " {!r}; pass --resolve or set RESOLVE_EXECUTABLE".format(
                    executable
                ),
                returncode=2,
            )
        args = [executable]
        if not _gui_requested():
            args.append("-nogui")
        process = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    try:
        if process is not None:
            deadline = time.time() + CONNECT_TIMEOUT
            while app is None and time.time() < deadline:
                if process.poll() is not None:
                    pytest.exit(
                        "Resolve ended with code {} before it answered"
                        " scripts: {}. Is Resolve already open with"
                        " External scripting off?".format(
                            process.returncode, " ".join(args)
                        ),
                        returncode=2,
                    )
                time.sleep(2)
                app = _scriptapp()
            if app is None:
                pytest.exit(
                    "Resolve does not answer scripts: it needs DaVinci"
                    " Resolve Studio with Preferences > System > General >"
                    " External scripting using: Local",
                    returncode=2,
                )
            _wait_until_loaded(app)

        try:
            from ayon_resolve.api import utils

            utils.set_resolve_module(app, app.Fusion())
        except Exception as exc:
            pytest.exit(
                "ayon_resolve does not import, is a dependency missing"
                " (tests/requirements-resolve.txt) or ayon-core too old?"
                " {}: {}".format(type(exc).__name__, exc),
                returncode=2,
            )
        yield types.SimpleNamespace(app=app, started=process is not None)
    finally:
        if process is not None:
            _quit(app, process)


@pytest.fixture(scope="session")
def resolve_project(resolve_session):
    """A new, empty Resolve project, deleted after the session.

    On a Resolve the tests did not start, the project open before is
    saved first and loaded back at the end: the tests create their
    project in the same database and Resolve closes the open one.

    A test that opens another project saves this one first and loads it
    back. Resolve then gives it a new handle: use the current project,
    not this one.
    """
    manager = resolve_session.app.GetProjectManager()

    database = manager.GetCurrentDatabase() or {}
    if database.get("DbType") not in (None, "Disk"):
        pytest.exit(
            "The current Resolve database is {!r}: the tests create"
            " projects and must not run on a shared database. Switch to"
            " a Disk database.".format(database.get("DbType")),
            returncode=2,
        )

    previous = manager.GetCurrentProject()
    previous_name = previous.GetName() if previous else None
    unsaved = bool(previous_name) and previous_name.startswith(UNTITLED)
    if not resolve_session.started and previous:
        if unsaved:
            if previous.GetTimelineCount() > 0:
                pytest.exit(
                    "The open {!r} has timelines and would be replaced:"
                    " save it under a name or close Resolve before the"
                    " run".format(previous_name),
                    returncode=2,
                )
        elif not manager.SaveProject():
            pytest.exit(
                "Could not save the open project {!r} before the tests"
                .format(previous_name),
                returncode=2,
            )

    # Left by a run that was killed before it could delete its project
    for leftover in manager.GetProjectListInCurrentFolder() or []:
        if leftover.startswith(PROJECT_PREFIX) and leftover != previous_name:
            manager.DeleteProject(leftover)

    name = "{}{}".format(PROJECT_PREFIX, uuid.uuid4().hex[:8])
    project = manager.CreateProject(name)
    assert project, "Resolve could not create project {}".format(name)
    yield project

    manager.CloseProject(manager.GetCurrentProject())
    if not manager.DeleteProject(name):
        warnings.warn("Resolve did not delete the test project " + name)
    if previous_name and not unsaved:
        if not manager.LoadProject(previous_name):
            warnings.warn(
                "Resolve did not load the project {!r} back, it may be in"
                " another project folder".format(previous_name)
            )


@pytest.fixture(scope="session")
def make_media(tmp_path_factory):
    """Copy a test media from 'resources' under a name, return its path.

    'name' is the file name. A '%04d' in it makes an image sequence of
    frames FIRST_FRAME to LAST_FRAME and the path to import keeps the
    '%04d'; any other name is a ProRes movie. Each call copies into a
    folder of its own, so names may repeat.
    """
    root = tmp_path_factory.mktemp("media")

    def _make(name):
        folder = root / uuid.uuid4().hex[:6]
        folder.mkdir()
        path = os.path.join(str(folder), name)
        if "%04d" in name:
            for frame in range(FIRST_FRAME, LAST_FRAME + 1):
                source = "frame.{:04d}.png".format(frame)
                shutil.copyfile(
                    os.path.join(SEQUENCE_DIR, source),
                    os.path.join(str(folder), name % frame),
                )
        else:
            shutil.copyfile(MOVIE, path)
        return path

    return _make


@pytest.fixture
def timeline(resolve_session, resolve_project, make_media):
    """A new timeline in the test project, made the current one.

    'add_clips(names)' makes one media per name, puts them on track 1
    one after the other and returns the timeline items. A name with a
    '%04d' is an image sequence; Resolve names it
    'plate.[1001-1012].png'. 'rename' maps a clip index to a new
    timeline item name, as typed in the Edit page.
    """
    project = resolve_session.app.GetProjectManager().GetCurrentProject()
    media_pool = project.GetMediaPool()
    state = types.SimpleNamespace(timeline=None)

    def add_clips(names, rename=None):
        clips = []
        for name in names:
            path = make_media(name)
            if "%04d" in name:
                imported = media_pool.ImportMedia([{
                    "FilePath": path,
                    "StartIndex": FIRST_FRAME,
                    "EndIndex": LAST_FRAME,
                }])
            else:
                imported = media_pool.ImportMedia([path])
            assert imported, "Resolve did not import {}".format(path)
            clips.extend(imported)

        timeline_name = "tl_{}".format(uuid.uuid4().hex[:8])
        state.timeline = media_pool.CreateTimelineFromClips(
            timeline_name, clips
        )
        assert state.timeline, "Resolve did not create the timeline"
        project.SetCurrentTimeline(state.timeline)

        items = state.timeline.GetItemListInTrack("video", 1)
        for index, new_name in (rename or {}).items():
            assert items[index].SetName(new_name), (
                "Resolve did not rename timeline item {} to {!r}".format(
                    index, new_name
                )
            )
        return items

    def add_clip_on_track(name, track_index):
        """Put a media on another video track, as long as the first clip.

        For vertical sync: the clip starts where the first clip of the
        timeline does. Adds the track when there is none yet.
        """
        current = state.timeline
        if current.GetTrackCount("video") < track_index:
            assert current.AddTrack("video")
        (imported,) = media_pool.ImportMedia([make_media(name)])
        first = current.GetItemListInTrack("video", 1)[0]
        appended = media_pool.AppendToTimeline([{
            "mediaPoolItem": imported,
            "trackIndex": track_index,
            "startFrame": 0,
            "endFrame": first.GetDuration() - 1,
            "recordFrame": first.GetStart(),
        }])
        assert appended, "Resolve did not append {} on track {}".format(
            name, track_index
        )
        return appended[0]

    yield types.SimpleNamespace(
        add_clips=add_clips,
        add_clip_on_track=add_clip_on_track,
        state=state,
    )

    if state.timeline is not None:
        media_pool.DeleteTimelines([state.timeline])


class StubCreateContext:
    """What the Resolve creators use of 'CreateContext', without a server."""

    project_name = "ayon_tests"

    def __init__(self):
        self.creators = {}
        self.instances_by_id = {}

    @property
    def instances(self):
        return list(self.instances_by_id.values())

    def get_instance_by_id(self, instance_id):
        return self.instances_by_id.get(instance_id)

    def creator_adds_instance(self, instance):
        self.instances_by_id[instance.id] = instance

    def creator_removed_instance(self, instance):
        self.instances_by_id.pop(instance.id, None)

    def get_current_project_name(self):
        return self.project_name

    def add_value_changed_callback(self, callback):
        pass

    def __getattr__(self, name):
        # 'instance_values_changed', 'instance_parent_changed', ...
        if name.startswith("instance_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)
