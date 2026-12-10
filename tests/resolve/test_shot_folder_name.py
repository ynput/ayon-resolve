"""Shot folder names of the 'Create Publishable Clip' creator (#43).

With 'Rename Shot/Clips' off, a shot is named after its timeline item.
Core's 'ExtractHierarchyToAYON' creates each folder under
'slugify_string(name)' and then looks the instances up by their
'folderPath': when the creator keeps a name the slug changes, the folder
exists under another path and the publish fails with a KeyError.

The creators run on real Resolve timelines with a stub create context,
without a server. The 'xfail(strict=True)' tests are open review points
of ynput/ayon-resolve#151: they turn into failures once fixed, so the
mark can be dropped.
"""
import importlib.util
import os

import pytest
from conftest import FIRST_FRAME, LAST_FRAME, StubCreateContext

CREATE_PLUGIN = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "client",
    "ayon_resolve",
    "plugins",
    "create",
    "create_shot_clip.py",
)

SHOT_ID = "io.ayon.creators.resolve.shot"
PLATE_ID = "io.ayon.creators.resolve.plate"
CLIP_ID = "io.ayon.creators.resolve.clip"

# Server defaults of 'CreateShotClip' ('server/settings.py')
CREATE_SHOT_CLIP_SETTINGS = {
    "use_selection": True,
    "hierarchy": "{folder}/{sequence}",
    "clipRename": True,
    "clipName": "{track}{sequence}{shot}",
    "countFrom": 10,
    "countSteps": 10,
    "folder": "shots",
    "episode": "ep01",
    "sequence": "sq01",
    "track": "{_track_}",
    "shot": "sh###",
    "vSyncOn": False,
    "workfileFrameStart": 1001,
    "handleStart": 10,
    "handleEnd": 10,
    "plate_product_types": [],
    "audio_product_types": [],
}


@pytest.fixture
def create_module():
    spec = importlib.util.spec_from_file_location(
        "_ayon_resolve_tests_create_shot_clip", CREATE_PLUGIN
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def run_create(create_module):
    """Run the clip creator on the current timeline, return the shots.

    Returns {folderPath: [timeline item names]} of the shot instances,
    so two clips landing in one folder show up as one key.
    """

    def _run(**pre_create_data):
        project_settings = {
            "resolve": {
                "create": {"CreateShotClip": dict(CREATE_SHOT_CLIP_SETTINGS)}
            }
        }
        context = StubCreateContext()
        for creator_class in (
            create_module.ResolveShotInstanceCreator,
            create_module.EditorialPlateInstanceCreator,
            create_module.EditorialAudioInstanceCreator,
            create_module.CreateShotClip,
        ):
            context.creators[creator_class.identifier] = creator_class(
                project_settings, context
            )
        creator = context.creators[CLIP_ID]

        data = {
            attr_def.key: attr_def.default
            for attr_def in creator.get_pre_create_attr_defs()
            if attr_def.is_value_def
        }
        data.update({"use_selection": False, "clipRename": False})
        data.update(pre_create_data)
        creator.create(
            "editorialMain",
            {"variant": "Main", "folderPath": "/shots", "task": None},
            data,
        )

        shots = {}
        for instance in context.instances:
            if instance.creator_identifier != SHOT_ID:
                continue
            item = instance.transient_data["track_item"]
            shots.setdefault(instance["folderPath"], []).append(
                item.GetName()
            )
        return shots

    return _run


def folder_names(folder_path):
    return [name for name in folder_path.split("/") if name]


def assert_matches_hierarchy_extractor(folder_path):
    """The path 'ExtractHierarchyToAYON' creates is the instance's path."""
    from ayon_api import slugify_string

    names = folder_names(folder_path)
    assert names, folder_path
    assert all(names), "empty folder name in {!r}".format(folder_path)
    slugged = "/" + "/".join(slugify_string(name) for name in names)
    assert slugged == folder_path


# --- Rename off: shot named after the timeline item ---


@pytest.mark.parametrize(
    "media_name, folder_name",
    [
        # Resolve names an image sequence 'plate.[1001-1012].png'
        ("plate.%04d.png", "plate"),
        ("plate_%04d.png", "plate"),
        ("my plate (v2).mov", "my_plate_v2"),
        ("A001_C002_v001.mov", "A001_C002_v001"),
        ("Žluťoučký kůň.mov", "Zlutoucky_kun"),
    ],
)
def test_rename_off_uses_clean_media_name(
    timeline, run_create, media_name, folder_name
):
    timeline.add_clips([media_name])

    shots = run_create(clipRename=False)

    assert list(shots) == ["/shots/sq01/{}".format(folder_name)]
    assert_matches_hierarchy_extractor(next(iter(shots)))


def test_rename_off_one_shot_per_clip(timeline, run_create):
    timeline.add_clips(
        ["plate.%04d.png", "my plate (v2).mov", "A001_C002_v001.mov"]
    )

    shots = run_create(clipRename=False)

    assert sorted(shots) == [
        "/shots/sq01/A001_C002_v001",
        "/shots/sq01/my_plate_v2",
        "/shots/sq01/plate",
    ]
    for folder_path in shots:
        assert_matches_hierarchy_extractor(folder_path)


def test_rename_off_selected_clips_only(timeline, run_create):
    """'use_selection' takes the Chocolate clips, as in the issue."""
    items = timeline.add_clips(["sel_a.mov", "sel_b.mov"])
    items[0].SetClipColor("Chocolate")

    shots = run_create(clipRename=False, use_selection=True)

    assert list(shots) == ["/shots/sq01/sel_a"]


def test_rename_off_renamed_timeline_item(timeline, run_create):
    """A name typed on the timeline is used, not the media name."""
    timeline.add_clips(["A001_C002_v001.mov"], rename={0: "sh010"})

    shots = run_create(clipRename=False)

    assert list(shots) == ["/shots/sq01/sh010"]


@pytest.mark.xfail(
    strict=True,
    reason="#151: os.path.splitext strips any dotted suffix, not only a"
    " media extension, so 'sh010.v1' and 'sh010.v2' share 'sh010'",
)
def test_rename_off_dotted_names_stay_apart(timeline, run_create):
    timeline.add_clips(
        ["a.mov", "b.mov"], rename={0: "sh010.v1", 1: "sh010.v2"}
    )

    shots = run_create(clipRename=False)

    assert len(shots) == 2, shots


@pytest.mark.xfail(
    strict=True,
    reason="#151: 'shot.010' loses '.010' as if it were an extension",
)
def test_rename_off_dotted_number_kept(timeline, run_create):
    timeline.add_clips(["a.mov"], rename={0: "shot.010"})

    shots = run_create(clipRename=False)

    assert list(shots) == ["/shots/sq01/shot_010"]


@pytest.mark.xfail(
    strict=True,
    reason="#151: a sequence named only by its frames, '[1001-1012].png',"
    " becomes a shot folder 'png' (the regex leaves '.png', which"
    " os.path.splitext takes for a name without extension)",
)
def test_rename_off_frames_only_sequence(timeline, run_create):
    (item,) = timeline.add_clips(["%04d.png"])
    assert item.GetName() == "[{}-{}].png".format(FIRST_FRAME, LAST_FRAME)

    shots = run_create(clipRename=False)

    (folder_path,) = shots
    assert folder_names(folder_path)[-1] != "png"


@pytest.mark.xfail(
    strict=True,
    reason="#151 'Not changed': hierarchy tokens are not slugified, a"
    " '-' in a parent folder name keeps the KeyError",
)
def test_rename_off_parent_folder_with_dash(timeline, run_create):
    timeline.add_clips(["plate_a.mov"])

    shots = run_create(
        clipRename=False,
        hierarchy="{folder}/{sequence}",
        sequence="seq-01",
    )

    (folder_path,) = shots
    assert_matches_hierarchy_extractor(folder_path)


# --- Rename on: unchanged by #151 ---


def test_rename_on_uses_clip_name_template(timeline, run_create):
    timeline.add_clips(["my plate (v2).mov", "A001_C002_v001.mov"])

    shots = run_create(clipRename=True)

    names = sorted(folder_names(path)[-1] for path in shots)
    assert len(names) == 2
    assert all("plate" not in name and "A001" not in name for name in names)
    for folder_path in shots:
        assert_matches_hierarchy_extractor(folder_path)


# --- The helper alone ---


@pytest.mark.parametrize(
    "clip_name, folder_name",
    [
        ("plate.[1001-1100].exr", "plate"),
        ("plate_[1001-1100].exr", "plate"),
        ("plate[1001-1100].exr", "plate"),
        ("my plate (v2).mov", "my_plate_v2"),
        ("A001_C002_v001.mov", "A001_C002_v001"),
        ("A001_C002_v001", "A001_C002_v001"),
        ("plate.1001.exr", "plate_1001"),
    ],
)
def test_folder_name_from_clip_name(clip_name, folder_name):
    from ayon_resolve.api import lib

    assert lib.get_folder_name_from_clip_name(clip_name) == folder_name
