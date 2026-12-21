"""New workfile of the Workfiles tool ('ResolveHost.create_new_workfile').

Resolve keeps its projects in a database and a workfile is a project
exported to a '.drp' file. A new workfile is a new, empty project that is
not exported: there is no current workfile until it is saved with the
Workfiles tool. Core passes the context; here it is made of plain entities
and settings, without a server.
"""
import copy

import pytest
from ayon_core.host.interfaces.workfiles import NewWorkfileContext

from ayon_resolve.api import ResolveHost
from ayon_resolve.api.workio import current_file

# Server defaults ('server/settings.py') of what the new workfile reads
SETTINGS = {
    "resolve": {
        "report_fps_resolution": False,
        "project_db": {"enabled": False},
    }
}


@pytest.fixture
def new_workfile(resolve_session, resolve_project, monkeypatch, tmp_path):
    """Start a new workfile in 'sh010 > comp', return its project.

    The test project is loaded back afterwards and the new projects are
    deleted.
    """
    monkeypatch.setenv("AYON_WORKDIR", str(tmp_path))
    manager = resolve_session.app.GetProjectManager()
    # Resolve drops a project that was never saved when another one opens
    assert manager.SaveProject(), "Resolve did not save the test project"
    test_project_name = manager.GetCurrentProject().GetName()
    created = []

    def _create(task_attrib=None, report_fps_resolution=False):
        settings = copy.deepcopy(SETTINGS)
        settings["resolve"]["report_fps_resolution"] = report_fps_resolution
        context = NewWorkfileContext(
            data_version=1,
            project_name="ayon_tests",
            project_entity={"name": "ayon_tests"},
            folder_entity={"name": "sh010"},
            task_entity={"name": "comp", "attrib": task_attrib or {}},
            anatomy=None,
            project_settings=settings,
            workdir=str(tmp_path),
        )
        ResolveHost().create_new_workfile(context)
        project = manager.GetCurrentProject()
        created.append(project.GetName())
        return project

    yield _create

    assert manager.LoadProject(test_project_name)
    for name in created:
        manager.DeleteProject(name)


def test_new_workfile_is_new_unsaved_project(new_workfile):
    project = new_workfile()

    assert project.GetName().startswith("sh010_comp_")
    assert project.GetTimelineCount() == 0
    assert current_file() is None


def test_new_workfile_twice_in_task(new_workfile):
    """Resolve refuses a project name it knows, even of a closed project."""
    first_name = new_workfile().GetName()

    assert new_workfile().GetName() != first_name


def test_new_workfile_sets_task_fps_and_resolution(new_workfile):
    project = new_workfile(
        {
            "fps": 25.0,
            "resolutionWidth": 2048,
            "resolutionHeight": 858,
            "pixelAspect": 1.0,
        },
        report_fps_resolution=True,
    )

    assert float(project.GetSetting("timelineFrameRate")) == 25.0
    assert project.GetSetting("timelineResolutionWidth") == "2048"
    assert project.GetSetting("timelineResolutionHeight") == "858"
