"""Fixtures for tests that drive a running DaVinci Resolve Studio.

The tests run outside Resolve, like the AYON menu, and connect through
'DaVinciResolveScript' (Preferences > System > General > External
scripting using: Local). A Resolve that does not answer is started
headless ('-nogui': no window, the scripting API works the same) and quit
at the end; RESOLVE_TESTS_GUI=1 starts it with its window. A Resolve that
already runs is used as it is. The tests work in a throwaway project that
is deleted afterwards; the project open before is loaded back.
"""
import os
import shutil
import subprocess
import time
import types
import uuid

import pytest

CONNECT_TIMEOUT = 120

# Test media, made once ('resources/README.md'): Resolve reads ProRes and
# PNG on Windows, macOS and Linux.
RESOURCES = os.path.join(os.path.dirname(__file__), "resources")
MOVIE = os.path.join(RESOURCES, "clip.mov")
SEQUENCE_DIR = os.path.join(RESOURCES, "sequence")
FIRST_FRAME = 1001
LAST_FRAME = 1012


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


@pytest.fixture(scope="session")
def resolve_app():
    """The Resolve app object, also set as 'ayon_resolve.api.bmdvr'."""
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
        if os.environ.get("RESOLVE_TESTS_GUI") != "1":
            args.append("-nogui")
        process = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + CONNECT_TIMEOUT
        while app is None and time.time() < deadline:
            if process.poll() is not None:
                pytest.exit(
                    "Resolve ended with code {} before it answered"
                    " scripts: {}".format(process.returncode, " ".join(args)),
                    returncode=2,
                )
            time.sleep(2)
            app = _scriptapp()
        if app is None:
            process.terminate()
            pytest.exit(
                "Resolve does not answer scripts: it needs DaVinci Resolve"
                " Studio with Preferences > System > General > External"
                " scripting using: Local",
                returncode=2,
            )
        # The project manager answers before Resolve finished loading.
        time.sleep(5)

    from ayon_resolve.api import utils

    utils.set_resolve_module(app, app.Fusion())
    yield app

    if process is not None:
        app.Quit()
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="session")
def resolve_project(resolve_app):
    """A new, empty Resolve project, deleted after the session."""
    manager = resolve_app.GetProjectManager()
    previous = manager.GetCurrentProject()
    previous_name = previous.GetName() if previous else None

    name = "ayon_tests_{}".format(uuid.uuid4().hex[:8])
    project = manager.CreateProject(name)
    assert project, "Resolve could not create project {}".format(name)
    yield project

    manager.CloseProject(project)
    manager.DeleteProject(name)
    if previous_name and previous_name != "Untitled Project":
        manager.LoadProject(previous_name)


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
        path = str(folder / name)
        if "%04d" in name:
            for frame in range(FIRST_FRAME, LAST_FRAME + 1):
                source = "frame.{:04d}.png".format(frame)
                shutil.copyfile(
                    os.path.join(SEQUENCE_DIR, source), path % frame
                )
        else:
            shutil.copyfile(MOVIE, path)
        return path

    return _make


@pytest.fixture
def timeline(resolve_project, make_media):
    """A new timeline in the test project, made the current one.

    'add_clips(names)' makes one media per name, puts them on track 1
    one after the other and returns the timeline items. A name with a
    '%04d' is an image sequence; Resolve names it
    'plate.[1001-1012].png'. 'rename' maps a clip index to a new
    timeline item name, as typed in the Edit page.
    """
    media_pool = resolve_project.GetMediaPool()
    state = types.SimpleNamespace(timeline=None)

    def add_clips(names, rename=None, color=None):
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
        resolve_project.SetCurrentTimeline(state.timeline)

        items = state.timeline.GetItemListInTrack("video", 1)
        for index, new_name in (rename or {}).items():
            if not items[index].SetName(new_name):
                pytest.skip(
                    "Resolve cannot rename timeline items"
                    " (TimelineItem.SetName)"
                )
        if color:
            for item in items:
                item.SetClipColor(color)
        return items

    yield types.SimpleNamespace(add_clips=add_clips, state=state)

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
