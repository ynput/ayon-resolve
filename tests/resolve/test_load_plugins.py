"""Load plugins of the load API against a running Resolve.

The plugins run through 'LoadContext' as the loader tool and the scene
inventory do: a batch per plugin, containers rebuilt from the host listing
for update and remove. Entities are made up and point to copies of
the test media; settings, latest versions and anatomy are stubbed, so no
server is needed.
"""
import copy
import os
import shutil
import uuid

import pytest
from conftest import FIRST_FRAME, LAST_FRAME, MOVIE, SEQUENCE_DIR

PROJECT_NAME = "ayon_tests"
SETTINGS = {"resolve": {"imageio": {}, "load": {}}}


class StubAnatomy:
    """What the load plugins use of 'Anatomy': one 'work' root."""

    def __init__(self, root):
        self.project_name = PROJECT_NAME
        self.roots = {"work": root}

    def fill_root(self, path):
        return path.format(root=self.roots)


@pytest.fixture
def media_root(tmp_path):
    return str(tmp_path)


@pytest.fixture
def entities(media_root):
    """Make representation contexts of copies of the test media.

    'latest' collects ids of versions the stubbed server reports as the
    latest of their product.
    """
    from ayon_core.pipeline.load import RepresentationContext

    latest = set()
    folders = {}
    products = {}

    def make(
        folder="sh010",
        product="plateMain",
        version=1,
        kind="mov",
        clip_in=0,
        is_latest=True,
        product_type="plate",
    ):
        folder_entity = folders.setdefault(folder, {
            "id": uuid.uuid4().hex,
            "name": folder,
            "path": f"/shots/{folder}",
            "attrib": {"clipIn": clip_in},
        })
        product_entity = products.setdefault((folder, product), {
            "id": uuid.uuid4().hex,
            "name": product,
            "folderId": folder_entity["id"],
            "productType": product_type,
            "productBaseType": product_type,
        })
        relative = f"{folder}/{product}/v{version:03d}"
        directory = os.path.join(media_root, relative)
        os.makedirs(directory, exist_ok=True)
        base = f"{folder}_{product}_v{version:03d}"
        if kind == "mov":
            shutil.copyfile(MOVIE, os.path.join(directory, base + ".mov"))
            files = [f"{{root[work]}}/{relative}/{base}.mov"]
            template = f"{{root[work]}}/{relative}/{base}.mov"
            repre_context = {"ext": "mov"}
            frame_start, frame_end = 1001, 1024
        else:
            files = []
            for frame in range(FIRST_FRAME, LAST_FRAME + 1):
                name = f"{base}.{frame:04d}.png"
                shutil.copyfile(
                    os.path.join(SEQUENCE_DIR, f"frame.{frame:04d}.png"),
                    os.path.join(directory, name),
                )
                files.append(f"{{root[work]}}/{relative}/{name}")
            template = f"{{root[work]}}/{relative}/{base}.{{frame:0>4}}.png"
            repre_context = {"ext": "png", "frame": str(FIRST_FRAME)}
            frame_start, frame_end = FIRST_FRAME, LAST_FRAME

        version_entity = {
            "id": uuid.uuid4().hex,
            "version": version,
            "name": f"v{version:03d}",
            "productId": product_entity["id"],
            "attrib": {
                "frameStart": frame_start,
                "frameEnd": frame_end,
                "handleStart": 0,
                "handleEnd": 0,
                "families": [product_type],
            },
            "data": {"author": "tester"},
        }
        if is_latest:
            latest.add(version_entity["id"])
        return RepresentationContext(
            project_entity={"name": PROJECT_NAME},
            folder_entity=folder_entity,
            product_entity=product_entity,
            version_entity=version_entity,
            representation_entity={
                "id": uuid.uuid4().hex,
                "name": kind,
                "versionId": version_entity["id"],
                "attrib": {"template": template},
                "context": repre_context,
                "files": [{"path": path} for path in files],
                "data": {},
            },
        )

    make.latest = latest
    return make


@pytest.fixture
def host(resolve_project, media_root, entities, monkeypatch):
    """Resolve host with the load plugins and stubbed server calls.

    Timelines and media made by the test are deleted afterwards; a new
    empty timeline is the current one.
    """
    from ayon_core.pipeline import (
        deregister_host,
        deregister_inventory_action_path,
        register_host,
        register_inventory_action_path,
    )
    from ayon_core.pipeline.load import (
        LoadContext,
        deregister_load_plugin_path,
        register_load_plugin_path,
    )
    from ayon_resolve.api import ResolveHost
    from ayon_resolve.api.pipeline import INVENTORY_PATH, LOAD_PATH
    from ayon_resolve.api.plugin import ResolveLoadPlugin

    monkeypatch.setattr(
        LoadContext, "get_project_settings",
        lambda self: copy.deepcopy(SETTINGS),
    )
    monkeypatch.setattr(
        LoadContext, "get_project_name", lambda self: PROJECT_NAME
    )
    monkeypatch.setattr(
        ResolveLoadPlugin, "get_anatomy",
        lambda self, project_name: StubAnatomy(media_root),
    )
    monkeypatch.setattr(
        ResolveLoadPlugin, "get_latest_version_ids",
        lambda self, contexts: set(entities.latest),
    )

    media_pool = resolve_project.GetMediaPool()
    root = media_pool.GetRootFolder()
    folders_before = {folder.GetUniqueId() for folder in
                      root.GetSubFolderList()}
    timelines_before = {
        resolve_project.GetTimelineByIndex(index).GetUniqueId()
        for index in range(1, resolve_project.GetTimelineCount() + 1)
    }
    timeline = media_pool.CreateEmptyTimeline(
        "tl_load_{}".format(uuid.uuid4().hex[:8])
    )
    assert resolve_project.SetCurrentTimeline(timeline)

    resolve_host = ResolveHost()
    register_host(resolve_host)
    register_load_plugin_path(LOAD_PATH)
    register_inventory_action_path(INVENTORY_PATH)
    try:
        yield resolve_host
    finally:
        deregister_inventory_action_path(INVENTORY_PATH)
        deregister_load_plugin_path(LOAD_PATH)
        deregister_host()
        timelines = [
            resolve_project.GetTimelineByIndex(index)
            for index in range(1, resolve_project.GetTimelineCount() + 1)
        ]
        media_pool.DeleteTimelines([
            item for item in timelines
            if item.GetUniqueId() not in timelines_before
        ])
        media_pool.DeleteClips(root.GetClipList())
        media_pool.DeleteFolders([
            folder for folder in root.GetSubFolderList()
            if folder.GetUniqueId() not in folders_before
        ])


@pytest.fixture
def load_context(host):
    from ayon_core.pipeline.load import LoadContext

    return LoadContext(host)


def inventory_containers(host, loader=None):
    """Containers as the scene inventory lists them, in a new LoadContext."""
    from ayon_core.pipeline.load import LoadContext

    load_context = LoadContext(host)
    containers = [
        container
        for container in load_context.get_containers().values()
        if loader is None or container.load_plugin_identifier == loader
    ]
    return load_context, containers


def assert_success(result):
    assert result.success, "\n".join(
        f"{item.error}\n{item.traceback or ''}" for item in result.errors
    )


def timeline_items(timeline):
    return [
        item
        for index in range(1, timeline.GetTrackCount("video") + 1)
        for item in timeline.GetItemListInTrack("video", index) or []
    ]


def test_import_media_matches_items_to_inputs(resolve_project, entities,
                                               media_root):
    """Each input gets its imported item, None when it was not imported."""
    from ayon_resolve.api import lib

    anatomy = StubAnatomy(media_root)
    paths = [
        anatomy.fill_root(
            entities(folder=f"sh{index:03d}", kind="mov")
            .representation_entity["files"][0]["path"]
        )
        for index in range(3)
    ]
    entities(folder="sh100", kind="png")
    sequence_path = os.path.join(
        media_root, "sh100", "plateMain", "v001",
        "sh100_plateMain_v001.%04d.png"
    )
    file_infos = [
        {"FilePath": paths[0]},
        {"FilePath": paths[1]},
        {
            "FilePath": sequence_path,
            "StartIndex": FIRST_FRAME,
            "EndIndex": LAST_FRAME,
        },
        {"FilePath": paths[2]},
        {"FilePath": paths[0]},
        {"FilePath": os.path.join(media_root, "missing.mov")},
    ]

    media_pool = resolve_project.GetMediaPool()
    media_pool.SetCurrentFolder(media_pool.GetRootFolder())
    try:
        items = lib.import_media(media_pool, file_infos)
        assert items[-1] is None
        names = [item.GetName() for item in items[:-1]]
        assert names == [
            os.path.basename(paths[0]),
            os.path.basename(paths[1]),
            "sh100_plateMain_v001.[{}-{}].png".format(FIRST_FRAME, LAST_FRAME),
            os.path.basename(paths[2]),
            os.path.basename(paths[0]),
        ]
        # Resolve does not import a file twice into one bin
        assert items[0].GetUniqueId() == items[4].GetUniqueId()
    finally:
        media_pool.DeleteClips(media_pool.GetRootFolder().GetClipList())


def test_load_media_batch(host, load_context, entities, resolve_project):
    from ayon_core.pipeline.load import LoadItem

    contexts = [
        entities(folder="sh010", kind="mov"),
        entities(folder="sh020", kind="png", is_latest=False),
    ]
    result = load_context.load_representations(
        "LoadMedia", [LoadItem(context) for context in contexts]
    )
    assert_success(result)
    containers = result.containers
    assert [c.representation_id for c in containers] == [
        context.representation_id for context in contexts
    ]

    # Scene identifier is the unique id of the media pool item, in a bin
    #   of the folder
    media_pool = resolve_project.GetMediaPool()
    loader_bin = next(
        folder for folder in media_pool.GetRootFolder().GetSubFolderList()
        if folder.GetName() == "Loader"
    )
    shots_bin = loader_bin.GetSubFolderList()[0]
    assert shots_bin.GetName() == "shots"
    for container, folder_name in zip(containers, ["sh010", "sh020"]):
        folder = next(
            folder for folder in shots_bin.GetSubFolderList()
            if folder.GetName() == folder_name
        )
        (item,) = folder.GetClipList()
        assert item.GetUniqueId() == container.scene_identifier
    colors = [
        container.transient_data["item"].GetClipColor()
        for container in containers
    ]
    assert colors == ["Olive", "Orange"]

    # Both are appended to the current timeline
    timeline = resolve_project.GetCurrentTimeline()
    used = [
        item.GetMediaPoolItem().GetUniqueId()
        for item in timeline_items(timeline)
    ]
    assert used == [c.scene_identifier for c in containers]

    # Identifiers stay the same between listings, the 'ls' record is kept
    #   for inventory actions, the inventory shows the media name
    _, listed = inventory_containers(host)
    _, listed_again = inventory_containers(host)
    assert [c.id for c in listed] == [c.id for c in listed_again]
    media_names = [
        "sh010_plateMain_v001.mov",
        "sh020_plateMain_v001.[{}-{}].png".format(FIRST_FRAME, LAST_FRAME),
    ]
    assert sorted(
        c.transient_data["host_record"]["objectName"] for c in listed
    ) == media_names
    assert sorted(c.label for c in listed) == media_names
    load_context.reset_containers()
    assert set(load_context.get_containers()) == {
        c.scene_identifier for c in containers
    }


def test_load_media_load_once(host, load_context, entities, resolve_project):
    from ayon_core.pipeline.load import LoadItem

    context = entities(kind="mov")
    options = {"load_to_timeline": False}
    result = load_context.load_representations(
        "LoadMedia",
        [LoadItem(context, dict(options)), LoadItem(context, dict(options))],
    )
    assert_success(result)
    again = load_context.load_representations(
        "LoadMedia", [LoadItem(context, dict(options))]
    )
    assert_success(again)
    identifiers = {
        container.scene_identifier
        for container in result.containers + again.containers
    }
    assert len(identifiers) == 1
    assert len(list(host.get_containers())) == 1


def test_load_media_update_remove(host, load_context, entities,
                                  resolve_project, media_root):
    from ayon_core.pipeline.load import LoadItem

    v1 = entities(kind="mov", is_latest=False)
    v2 = entities(kind="mov", version=2)
    sequence = entities(kind="png", version=2)
    assert_success(load_context.load_representations(
        "LoadMedia", [LoadItem(v1)]
    ))

    inventory, (container,) = inventory_containers(host)
    assert_success(inventory.change_representations([(container, v2)]))
    (record,) = host.get_containers()
    assert record["representation"] == v2.representation_id
    assert record["_item"].GetUniqueId() == container.scene_identifier
    item = container.transient_data["item"]
    assert item.GetClipProperty("File Path").endswith("sh010_plateMain_v002.mov")
    assert item.GetClipColor() == "Olive"

    inventory, (container,) = inventory_containers(host)
    assert_success(inventory.change_representations([(container, sequence)]))
    (record,) = host.get_containers()
    assert record["representation"] == sequence.representation_id

    timeline = resolve_project.GetCurrentTimeline()
    assert len(timeline_items(timeline)) == 1
    inventory, containers = inventory_containers(host)
    assert_success(inventory.remove_containers(containers))
    assert list(host.get_containers()) == []
    # The timeline usage is removed with the media
    assert timeline_items(timeline) == []


@pytest.mark.parametrize("kind", [
    "mov",
    pytest.param("png", marks=pytest.mark.xfail(
        strict=True,
        raises=AssertionError,
        reason=(
            "'lib.swap_clips' gives 'AddTake' the left offset, an image"
            " sequence needs source frames: the take is not added and the"
            " clip keeps its media"
        ),
    )),
])
def test_load_clip_update_remove(kind, host, load_context, entities,
                                 resolve_project):
    from ayon_core.pipeline.load import LoadItem

    contexts = [
        entities(folder="sh010", kind=kind, clip_in=0, is_latest=False),
        entities(folder="sh020", kind=kind, clip_in=48, is_latest=False),
    ]
    result = load_context.load_representations(
        "LoadClip", [LoadItem(context) for context in contexts]
    )
    assert_success(result)
    timeline = resolve_project.GetCurrentTimeline()
    start = timeline.GetStartFrame()
    by_id = {item.GetUniqueId(): item for item in timeline_items(timeline)}
    containers = result.containers
    assert [c.scene_identifier for c in containers] == list(by_id)
    placed = [
        (by_id[c.scene_identifier].GetStart(),
         by_id[c.scene_identifier].GetClipColor())
        for c in containers
    ]
    assert placed == [(start, "Orange"), (start + 48, "Orange")]

    # Update both in one batch, the previous media is unused and removed
    previous_media = [
        by_id[c.scene_identifier].GetMediaPoolItem().GetUniqueId()
        for c in containers
    ]
    updates = [
        entities(folder="sh010", kind=kind, version=2),
        entities(folder="sh020", kind=kind, version=2),
    ]
    inventory, containers = inventory_containers(host)
    by_repre = {c.representation_id: c for c in containers}
    assert_success(inventory.change_representations([
        (by_repre[old.representation_id], new)
        for old, new in zip(contexts, updates)
    ]))
    records = {
        r["_timeline_item"].GetUniqueId(): r for r in host.get_containers()
    }
    assert set(records) == set(by_id)
    assert sorted(r["representation"] for r in records.values()) == sorted(
        context.representation_id for context in updates
    )
    from ayon_resolve.api import lib
    assert not {
        item.GetUniqueId() for item in lib.iter_all_media_pool_clips()
    } & set(previous_media)
    for item in timeline_items(timeline):
        assert item.GetClipColor() == "Olive"
        assert "_v002" in item.GetMediaPoolItem().GetClipProperty("File Name")

    inventory, containers = inventory_containers(host)
    assert_success(inventory.remove_containers(containers))
    assert timeline_items(timeline) == []
    assert list(host.get_containers()) == []


def test_load_clip_new_timeline(host, load_context, entities,
                                resolve_project):
    from ayon_core.pipeline.load import LoadItem

    current = resolve_project.GetCurrentTimeline()
    count = resolve_project.GetTimelineCount()
    options = {"load_to": "New timeline", "load_how": "Sequentially in order"}
    result = load_context.load_representations(
        "LoadClip",
        [
            LoadItem(entities(folder="sh010", kind="mov"), dict(options)),
            LoadItem(entities(folder="sh020", kind="mov"), dict(options)),
        ],
    )
    assert_success(result)
    assert resolve_project.GetTimelineCount() == count + 1
    new_timeline = resolve_project.GetCurrentTimeline()
    assert new_timeline.GetUniqueId() != current.GetUniqueId()
    items = timeline_items(new_timeline)
    assert [item.GetUniqueId() for item in items] == [
        container.scene_identifier for container in result.containers
    ]
    assert items[1].GetStart() == items[0].GetEnd()


def test_load_clip_update_to_other_product(host, load_context, entities,
                                          resolve_project):
    from ayon_core.pipeline.load import LoadItem

    assert_success(load_context.load_representations(
        "LoadClip",
        [
            LoadItem(entities(folder="sh010", kind="mov")),
            LoadItem(entities(folder="sh020", kind="mov", clip_in=48)),
        ],
    ))
    targets = [
        entities(folder="sh010", product="plateRef", kind="mov"),
        entities(folder="sh020", product="plateRef", kind="mov"),
    ]
    inventory, containers = inventory_containers(host, "LoadClip")
    assert_success(inventory.change_representations(
        list(zip(containers, targets))
    ))
    records = sorted(
        host.get_containers(), key=lambda r: r["_timeline_item"].GetStart()
    )
    assert [r["representation"] for r in records] == [
        context.representation_id for context in targets
    ]
    assert [r["_timeline_item"].GetUniqueId() for r in records] == [
        container.scene_identifier for container in sorted(
            containers,
            key=lambda c: c.transient_data["item"].GetStart(),
        )
    ]
    assert [
        r["_timeline_item"].GetMediaPoolItem().GetClipProperty("File Name")
        for r in records
    ] == ["sh010_plateRef_v001.mov", "sh020_plateRef_v001.mov"]
    # The inventory shows the clip names of the new media
    _, listed = inventory_containers(host)
    assert sorted(c.label for c in listed) == sorted(
        r["_timeline_item"].GetName() for r in records
    )


def test_remove_unused_media_action(host, load_context, entities):
    from ayon_core.pipeline import discover_inventory_actions
    from ayon_core.pipeline.load import LoadItem

    used = entities(folder="sh010", kind="mov")
    unused = entities(folder="sh020", kind="mov")
    assert_success(load_context.load_representations(
        "LoadMedia",
        [
            LoadItem(used),
            LoadItem(unused, {"load_to_timeline": False}),
        ],
    ))
    action_cls = next(
        action for action in discover_inventory_actions()
        if action.__name__ == "RemoveUnusedMedia"
    )
    records = list(host.get_containers())
    assert action_cls().process(records)
    (record,) = host.get_containers()
    assert record["representation"] == used.representation_id


def test_editorial_package_update(host, load_context, entities,
                                  resolve_session, resolve_project,
                                  media_root, make_media):
    """Updating loads the new version as another timeline."""
    from ayon_core.pipeline.load import LoadItem

    media_pool = resolve_project.GetMediaPool()
    media_pool.SetCurrentFolder(media_pool.GetRootFolder())
    (clip,) = media_pool.ImportMedia([make_media("edit.mov")])
    source = media_pool.CreateTimelineFromClips(
        "tl_edit_{}".format(uuid.uuid4().hex[:8]), [clip]
    )
    contexts = []
    for version in (1, 2):
        context = entities(
            folder="edit", product="editorial_pkgMain", version=version,
            kind="mov", product_type="editorial_pkg",
        )
        repre = context.representation_entity
        relative = f"edit/editorial_pkgMain/v{version:03d}"
        otio_name = f"edit_v{version:03d}.otio"
        otio_path = os.path.join(media_root, relative, otio_name)
        assert source.Export(
            otio_path, resolve_session.app.EXPORT_OTIO
        ), otio_path
        repre["name"] = "editorial_pkg"
        repre["attrib"]["template"] = f"{{root[work]}}/{relative}/{otio_name}"
        repre["context"] = {"ext": "otio", "task": {"name": "edit"}}
        repre["files"] = [{"path": repre["attrib"]["template"]}]
        contexts.append(context)

    result = load_context.load_representations(
        "LoadEditorialPackage", [LoadItem(contexts[0])]
    )
    assert_success(result)
    (first,) = result.containers

    inventory, containers = inventory_containers(
        host, "LoadEditorialPackage"
    )
    result = inventory.change_representations([(containers[0], contexts[1])])
    assert_success(result)
    (second,) = result.items[0].containers
    assert second.scene_identifier != first.scene_identifier

    (record,) = [
        r for r in host.get_containers()
        if r["loader"] == "LoadEditorialPackage"
    ]
    assert record["_item"].GetUniqueId() == second.scene_identifier
    assert record["representation"] == contexts[1].representation_id
