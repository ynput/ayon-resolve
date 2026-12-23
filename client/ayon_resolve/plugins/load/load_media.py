from __future__ import annotations

import json
import contextlib
from collections import defaultdict
from typing import Any, List, Optional, TypedDict

from ayon_core.lib import StringTemplate
from ayon_core.pipeline.colorspace import get_remapped_colorspace_to_native
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadError,
    LoadInstance,
    LoadItem,
    LoadItemResult,
    RemoveItem,
    RepresentationContext,
    UpdateItem,
)
from ayon_core.lib.transcoding import (
    VIDEO_EXTENSIONS,
    IMAGE_EXTENSIONS
)
from ayon_core.lib import BoolDef
from ayon_resolve.api import lib, constants
from ayon_resolve.api.pipeline import (
    AYON_CONTAINER_ID,
    parse_media_pool_container,
)
from ayon_resolve.api.plugin import ResolveLoadPlugin, get_media_file_info


RESOLVE_AUDIO_EXTENSIONS = {
    ".wav", ".aif", ".aiff", ".mp3", ".flac", ".aac", ".m4a", ".ac3"
}


class MetadataEntry(TypedDict):
    """Metadata entry is dict with {"name": "key", "value: "value"}"""
    name: str
    value: str


@contextlib.contextmanager
def project_color_science_mode(project=None, mode="davinciYRGBColorManagedv2"):
    """Set project color science mode during context.

    This is especially useful as context for setting the colorspace for media
    pool items, because when Resolve is not set to `davinciYRGBColorManagedv2`
    it fails to set its "Input Color Space" clip property even though it is
    accessible and settable via the Resolve User Interface.

    Args
        project (Project): The active Resolve Project.
        mode (Optional[str]): The color science mode to apply during the
            context. Defaults to 'davinciYRGBColorManagedv2'

    See Also:
        https://forum.blackmagicdesign.com/viewtopic.php?f=21&t=197441
    """

    if project is None:
        project = lib.get_current_resolve_project()

    original_mode = project.GetSetting("colorScienceMode")
    if original_mode != mode:
        project.SetSetting("colorScienceMode", mode)
    try:
        yield
    finally:
        if project.GetSetting("colorScienceMode") != original_mode:
            project.SetSetting("colorScienceMode", original_mode)


def set_colorspace(media_pool_item,
                   colorspace,
                   mode="davinciYRGBColorManagedv2"):
    """Set MediaPoolItem colorspace.

    This implements a workaround that you cannot set the input colorspace
    unless the Resolve project's color science mode is set to
    `davinciYRGBColorManagedv2`.

    Args:
        media_pool_item (MediaPoolItem): The media pool item.
        colorspace (str): The colorspace to apply.
        mode (Optional[str]): The Resolve project color science mode to be in
            while setting the colorspace.
            Defaults to 'davinciYRGBColorManagedv2'

    Returns:
        bool: Whether applying the colorspace succeeded.
    """
    with project_color_science_mode(mode=mode):
        return media_pool_item.SetClipProperty("Input Color Space", colorspace)


def find_clip_usages(
    media_pool_items, project=None, track_types=("video", "audio")
):
    """Return all Timeline Items in the project using the Media Pool Items.

    The timelines are searched once for all media pool items. Each entry is
    a tuple of Timeline and TimelineItem so that it's easy to know which
    Timeline the TimelineItem belongs to.

    All timelines are searched, the "Usage" clip property can count fewer
    timeline items than use the media pool item.

    Arguments:
        media_pool_items (list[MediaPoolItem]): The Media Pool Items to search
            for.
        project (Project): The resolve project the media pool items reside in.
        track_types (tuple[str, ...]): Types of tracks to search.

    Returns:
        dict[str, List[Tuple[Timeline, TimelineItem]]]: Timeline with
            timeline item per unique id of the media pool items.

    """
    media_ids = {
        media_pool_item.GetUniqueId() for media_pool_item in media_pool_items
    }
    matching_items = defaultdict(list)
    if not media_ids:
        return matching_items

    if project is None:
        project = lib.get_current_resolve_project()

    for timeline_idx in range(project.GetTimelineCount()):
        timeline = project.GetTimelineByIndex(timeline_idx + 1)

        for track_type in track_types:
            for track_idx in range(timeline.GetTrackCount(track_type)):
                timeline_items = timeline.GetItemListInTrack(track_type,
                                                             track_idx + 1)
                for timeline_item in timeline_items:
                    timeline_item_mpi = timeline_item.GetMediaPoolItem()
                    if not timeline_item_mpi:
                        continue

                    unique_id = timeline_item_mpi.GetUniqueId()
                    if unique_id in media_ids:
                        matching_items[unique_id].append(
                            (timeline, timeline_item)
                        )

    return matching_items


def group_by_timeline(clips):
    """Timeline items per timeline, Resolve objects are not hashable.

    Arguments:
        clips (Iterable[Tuple[Timeline, TimelineItem]]): Timeline items
            with their timeline.

    Returns:
        List[Tuple[Timeline, List[TimelineItem]]]: Timeline items per
            timeline.
    """
    timelines = {}
    timeline_items = defaultdict(list)
    for timeline, timeline_item in clips:
        timeline_id = timeline.GetUniqueId()
        timelines[timeline_id] = timeline
        timeline_items[timeline_id].append(timeline_item)
    return [
        (timeline, timeline_items[timeline_id])
        for timeline_id, timeline in timelines.items()
    ]


class LoadMedia(ResolveLoadPlugin):
    """Load product as media pool item."""

    product_base_types = {
        "render2d", "source", "plate", "render", "review", "audio", "image"
    }

    representations = {"*"}
    extensions = set(
        ext.lstrip(".")
        for ext in (
            IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | RESOLVE_AUDIO_EXTENSIONS
        )
    )

    label = "Load media"
    order = -20
    icon = {"type": "awesome-font", "name": "fa.code-fork", "color": "orange"}

    # presets
    clip_color_last = "Olive"
    clip_color_old = "Orange"

    media_pool_bin_path = "Loader/{folder[path]}"

    metadata: List[MetadataEntry] = []

    _host_imageio_settings = None

    def apply_settings(self, project_settings):
        super().apply_settings(project_settings)
        self._host_imageio_settings = project_settings["resolve"]["imageio"]

    def get_options(self, contexts):
        return [
            BoolDef(
                "load_to_timeline",
                label="Load to timeline",
                default=True,
                tooltip="Whether on load to automatically add it to the"
                        " current timeline"
            ),
            BoolDef(
                "load_once",
                label="Re-use existing",
                default=True,
                tooltip="When enabled - if this particular version is already"
                        "loaded it will not be loaded again but will be"
                        " re-used."
            )
        ]

    def load(self, items: list[LoadItem]) -> list[LoadItemResult]:
        results: list[Optional[LoadItemResult]] = [None] * len(items)
        containers: list[Optional[ContainerItem]] = [None] * len(items)

        # For loading multiselection, we store timeline before first load
        # because the current timeline can change with the imported media.
        current_timeline = lib.get_current_timeline()

        project = lib.get_current_resolve_project()
        media_pool = project.GetMediaPool()

        # Allow to use an existing media pool item and re-use it
        existing = {}
        if any(item.options.get("load_once", True) for item in items):
            existing = self._get_existing_containers({
                item.context.representation_id for item in items
            })

        import_indexes = []
        reused_index = {}
        imported_index_by_repre_id = {}
        for index, item in enumerate(items):
            repre_id = item.context.representation_id
            if item.options.get("load_once", True):
                container = existing.get(repre_id)
                if container is not None:
                    self.log.info(f"Re-using existing container: {container}")
                    containers[index] = container
                    continue
                if repre_id in imported_index_by_repre_id:
                    reused_index[index] = imported_index_by_repre_id[repre_id]
                    continue
            imported_index_by_repre_id.setdefault(repre_id, index)
            import_indexes.append(index)

        for index, container in self._import_media(
            media_pool, items, import_indexes, results
        ).items():
            containers[index] = container
        for index, imported_index in reused_index.items():
            if containers[imported_index] is None:
                results[index] = LoadItemResult(
                    items[index], error=results[imported_index].error
                )
            else:
                containers[index] = containers[imported_index]

        # Always update clip color - even if re-using existing clip
        latest_version_ids = self.get_latest_version_ids([
            item.context
            for item, container in zip(items, containers)
            if container is not None
        ])
        for item, container in zip(items, containers):
            if container is not None:
                container.transient_data["item"].SetClipColor(
                    self.get_item_color(item.context, latest_version_ids)
                )

        self._add_to_timelines(
            media_pool, items, containers, results, current_timeline
        )

        for index, (item, container) in enumerate(zip(items, containers)):
            if results[index] is None:
                results[index] = LoadItemResult(item, [container])
        return results

    def _get_existing_containers(
        self, representation_ids: set[str]
    ) -> dict[str, ContainerItem]:
        """Containers of this plugin by representation id."""
        output = {}
        for clip in lib.iter_all_media_pool_clips():
            record = parse_media_pool_container(clip)
            if (
                record
                and record["loader"] == self.identifier
                and record["representation"] in representation_ids
            ):
                output[record["representation"]] = (
                    self.container_from_record(record)
                )
        return output

    def _import_media(
        self,
        media_pool,
        items: list[LoadItem],
        indexes: list[int],
        results: list[Optional[LoadItemResult]],
    ) -> dict[int, ContainerItem]:
        """Import media to Resolve Media Pool, one call per bin.

        Also create a bin if `media_pool_bin_path` is set.

        Returns:
            dict[int, ContainerItem]: Container per index of imported items.
                Failed items have their result set in 'results'.
        """
        file_infos = {}
        indexes_by_bin = defaultdict(list)
        for index in indexes:
            context = items[index].context
            try:
                file_infos[index] = get_media_file_info(
                    context, self.get_anatomy(context.project_name)
                )

                # Create or set the bin folder, we add it in there
                # If bin path is not set we just add into the current active
                # bin
                bin_path = None
                if self.media_pool_bin_path:
                    bin_path = StringTemplate(
                        self.media_pool_bin_path
                    ).format_strict(context.to_legacy_dict())
            except Exception as exc:
                results[index] = LoadItemResult.from_exception(
                    items[index], exc
                )
                continue
            indexes_by_bin[bin_path].append(index)

        containers = {}
        for bin_path, bin_indexes in indexes_by_bin.items():
            if bin_path:
                folder = lib.create_bin(
                    # double slashes will create unconnected folders
                    name=bin_path.replace("//", "/"),
                    root=media_pool.GetRootFolder(),
                    set_as_current=False
                )
                media_pool.SetCurrentFolder(folder)

            imported = lib.import_media(
                media_pool, [file_infos[index] for index in bin_indexes]
            )
            for index, media_pool_item in zip(bin_indexes, imported):
                item = items[index]
                try:
                    if media_pool_item is None:
                        raise LoadError(
                            f"Resolve did not import {file_infos[index]}"
                        )
                    containers[index] = self._containerise(
                        media_pool_item, item.context
                    )
                except Exception as exc:
                    results[index] = LoadItemResult.from_exception(item, exc)
        return containers

    def _containerise(
        self, media_pool_item, context: RepresentationContext
    ) -> ContainerItem:
        self._set_metadata(media_pool_item, context)
        self._set_colorspace_from_representation(
            media_pool_item, context.representation_entity
        )

        data = self._get_container_data(context)

        # Add containerise data only needed on first load
        data.update({
            "schema": "ayon:container-3.0",
            "id": AYON_CONTAINER_ID,
            "loader": self.identifier,
        })

        media_pool_item.SetMetadata(constants.AYON_TAG_NAME, json.dumps(data))

        return self.container_from_record(
            parse_media_pool_container(media_pool_item)
        )

    def _add_to_timelines(
        self,
        media_pool,
        items: list[LoadItem],
        containers: list[Optional[ContainerItem]],
        results: list[Optional[LoadItemResult]],
        current_timeline,
    ) -> None:
        """Append media to their timeline, one call per timeline."""
        indexes_by_timeline_id = defaultdict(list)
        timeline_by_id = {}
        for index, (item, container) in enumerate(zip(items, containers)):
            if container is None:
                continue
            if not item.options.get("load_to_timeline", True):
                continue
            timeline = item.options.get("timeline") or current_timeline
            if not timeline:
                continue
            timeline_id = timeline.GetUniqueId()
            timeline_by_id[timeline_id] = timeline
            indexes_by_timeline_id[timeline_id].append(index)

        for timeline_id, indexes in indexes_by_timeline_id.items():
            timeline = timeline_by_id[timeline_id]
            # Add media to active timeline
            with lib.maintain_current_timeline(timeline):
                timeline_items = media_pool.AppendToTimeline([
                    {"mediaPoolItem": containers[index].transient_data["item"]}
                    for index in indexes
                ]) or []
            timeline_items += [None] * (len(indexes) - len(timeline_items))
            for index, timeline_item in zip(indexes, timeline_items):
                # Adding the item may fail whilst Resolve will still return a
                # TimelineItem instance - however all `Get*` calls return None
                if timeline_item is None or timeline_item.GetDuration() is None:
                    results[index] = LoadItemResult(
                        items[index],
                        [containers[index]],
                        error=(
                            "Media was imported but not added to timeline"
                            f" '{timeline.GetName()}'"
                        ),
                    )

    def _get_uses(
        self, containers: list[ContainerItem]
    ) -> dict[str, list[tuple[str, str, dict[str, Any]]]]:
        """Clips on the video tracks of all timelines that use the media.

        Returns:
            dict[str, list[tuple[str, str, dict[str, Any]]]]: Id, label and
                transient data ('item', 'timeline') of each clip, per
                container id.
        """
        usages = find_clip_usages(
            self.get_items(containers), track_types=("video",)
        )
        return {
            media_id: [
                (
                    timeline_item.GetUniqueId(),
                    f"{timeline.GetName()} @ {timeline_item.GetStart()}",
                    {"item": timeline_item, "timeline": timeline},
                )
                for timeline, timeline_item in usage
            ]
            for media_id, usage in usages.items()
        }

    def _move_clips(
        self, clips: list[tuple[Any, Any]], context: RepresentationContext
    ) -> ContainerItem:
        """Move clips to the media of a representation.

        The media is loaded when the media pool doesn't have it yet.

        Args:
            clips (list[tuple[Any, Any]]): Timeline items with their
                timeline.
            context (RepresentationContext): Representation of the media.

        Returns:
            ContainerItem: Container of the media the clips use.
        """
        result = self.load_context.load_representations(
            self.identifier,
            [context],
            {"load_to_timeline": False, "load_once": True},
        )
        if not result.success:
            raise LoadError(result.errors[0].error)
        (container,) = result.containers
        media_pool_item = container.transient_data["item"]
        for timeline, timeline_items in group_by_timeline(clips):
            with lib.maintain_current_timeline(timeline):
                for timeline_item in timeline_items:
                    lib.move_timeline_item(timeline_item, media_pool_item)
        return container

    @staticmethod
    def _delete_clips(clips: list[tuple[Any, Any]]) -> None:
        """Delete timeline items, one call per timeline.

        Args:
            clips (list[tuple[Any, Any]]): Timeline items with their
                timeline.
        """
        for timeline, timeline_items in group_by_timeline(clips):
            # Resolve only deletes clips of the current timeline
            with lib.maintain_current_timeline(timeline):
                if not timeline.DeleteClips(timeline_items):
                    raise LoadError(
                        "Failed to delete clips of timeline"
                        f" '{timeline.GetName()}'"
                    )

    def collect_containers(self) -> list[ContainerItem]:
        containers = super().collect_containers()
        uses = self._get_uses(containers)
        return [
            self.container_from_record(
                container.transient_data["host_record"],
                [LoadInstance(*use) for use in uses.get(container.id, [])],
            )
            for container in containers
        ]

    def update(self, items: list[UpdateItem]) -> list[LoadItemResult]:
        media_pool_items = self.get_items([item.container for item in items])
        latest_version_ids = self.get_latest_version_ids(
            [item.context for item in items]
        )
        results = []
        for item, media_pool_item in zip(items, media_pool_items):
            container = item.container
            try:
                if item.load_instance_ids:
                    results.append(LoadItemResult(
                        item,
                        self._update_load_instances(
                            container, item.context, item.load_instance_ids
                        ),
                    ))
                    continue
                if media_pool_item is None:
                    raise LoadError(
                        "Media pool item of container"
                        f" '{container.label}' was not found"
                    )
                self._update_item(
                    media_pool_item, item.context, latest_version_ids
                )
                results.append(LoadItemResult(item, [container]))
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        return results

    def _update_load_instances(
        self,
        container: ContainerItem,
        context: RepresentationContext,
        load_instance_ids: list[str],
    ) -> list[ContainerItem]:
        return [self._move_clips(
            self._get_clips(container, load_instance_ids), context
        )]

    def _update_item(
        self,
        item,
        context: RepresentationContext,
        latest_version_ids: set[str],
    ) -> None:
        # Update MediaPoolItem filepath and metadata

        # Get the existing metadata before we update because the
        # metadata gets removed
        data = json.loads(item.GetMetadata(constants.AYON_TAG_NAME))

        # Get metadata to preserve after the clip replacement
        # TODO: Maybe preserve more, like LUT, Alpha Mode, Input Sizing Preset
        colorspace_before = item.GetClipProperty("Input Color Space")

        # Update path
        path = self.filepath_from_context(context)
        success = item.ReplaceClip(path)
        if not success:
            raise RuntimeError(
                f"Failed to replace media pool item clip to filepath: {path}"
            )

        # Update the metadata
        update_data = self._get_container_data(context)
        data.update(update_data)
        item.SetMetadata(constants.AYON_TAG_NAME, json.dumps(data))

        self._set_metadata(media_pool_item=item, context=context)
        self._set_colorspace_from_representation(
            item,
            representation=context.representation_entity
        )

        # If no specific colorspace is set then we want to preserve the
        # colorspace a user might have set before the clip replacement
        if (
                item.GetClipProperty("Input Color Space") == "Project"
                and colorspace_before != "Project"
        ):
            result = set_colorspace(item, colorspace_before)
            if not result:
                self.log.warning(
                    f"Failed to re-apply colorspace: {colorspace_before}."
                )

        # Update the clip color
        item.SetClipColor(self.get_item_color(context, latest_version_ids))

    def remove(self, items: list[RemoveItem]) -> list[LoadItemResult]:
        # Clips first, a removed media pool item takes its clips with it
        results: list[Optional[LoadItemResult]] = [None] * len(items)
        for index, item in enumerate(items):
            if item.load_instance_ids:
                try:
                    self._remove_load_instances(
                        item.container, item.load_instance_ids
                    )
                    results[index] = LoadItemResult(item)
                except Exception as exc:
                    results[index] = LoadItemResult.from_exception(item, exc)
        indexes = [
            index for index, result in enumerate(results) if result is None
        ]

        # Remove MediaPoolItem entries
        project = lib.get_current_resolve_project()
        media_pool = project.GetMediaPool()
        media_pool_items = self.get_items(
            [items[index].container for index in indexes]
        )
        found_items = [item for item in media_pool_items if item is not None]

        # Delete any usages of the media pool item so there's no trail
        # left in existing timelines. Currently only the media pool item
        # gets removed which fits the Resolve workflow but is confusing
        # artists
        self._delete_clips([
            clip
            for usage in find_clip_usages(found_items, project).values()
            for clip in usage
        ])

        # Delete the media pool items
        if found_items:
            media_pool.DeleteClips(found_items)

        for index, media_pool_item in zip(indexes, media_pool_items):
            item = items[index]
            if media_pool_item is None:
                results[index] = LoadItemResult(
                    item,
                    error=(
                        "Media pool item of container"
                        f" '{item.container.label}' was not found"
                    ),
                )
            else:
                results[index] = LoadItemResult(item)
        return results

    def _remove_load_instances(
        self, container: ContainerItem, load_instance_ids: list[str]
    ) -> None:
        self._delete_clips(self._get_clips(container, load_instance_ids))

    @staticmethod
    def _get_clips(
        container: ContainerItem, load_instance_ids: list[str]
    ) -> list[tuple[Any, Any]]:
        """Timeline and timeline item of load instances."""
        return [
            (
                load_instance.transient_data["timeline"],
                load_instance.transient_data["item"],
            )
            for load_instance in container.load_instances
            if load_instance.id in load_instance_ids
        ]

    def _get_container_data(self, context: RepresentationContext) -> dict:
        """Return metadata related to the representation and version."""

        # add additional metadata from the version to imprint AYON knob
        version = context.version_entity
        data = {}

        # version.attrib
        for key in [
            "frameStart", "frameEnd",
            "handleStart", "handleEnd",
            "source", "fps", "colorSpace"
        ]:
            if key not in version["attrib"]:
                continue
            data[key] = version["attrib"][key]

        # version.data
        if "author" in version["data"]:
            data["author"] = version["data"]["author"]

        # add variables related to version context
        data.update({
            "representation": context.representation_id,
            "version": version["name"],
        })

        return data

    def get_item_color(
        self,
        context: RepresentationContext,
        latest_version_ids: set[str],
    ) -> str:
        """Return item color name.

        Coloring depends on whether representation is the latest version.
        """
        if context.version_entity["id"] in latest_version_ids:
            return self.clip_color_last
        return self.clip_color_old

    def _set_metadata(self, media_pool_item, context: RepresentationContext):
        """Set Media Pool Item Clip Properties"""

        # Set more clip metadata based on the loaded clip's context
        legacy_context = context.to_legacy_dict()
        for meta_item in self.metadata:
            clip_property = meta_item["name"]
            value = meta_item["value"]
            value_formatted = StringTemplate(value).format_strict(
                legacy_context
            )
            is_set = media_pool_item.SetClipProperty(
                clip_property,
                value_formatted
            )
            if not is_set:
                # Allow to set metadata instead of clip property using the same
                # configuration in settings.
                is_set = media_pool_item.SetMetadata(clip_property,
                                                     value_formatted)
                if not is_set:
                    self.log.warning(
                        "Failed to set clip property or metadata"
                        f" '{clip_property}': '{value_formatted}'"
                    )

    def _get_colorspace(self, representation: dict) -> Optional[str]:
        """Return Resolve native colorspace from OCIO colorspace data.

        Returns:
            Optional[str]: The Resolve native colorspace name, if any mapped.
        """

        data = representation.get("data", {}).get("colorspaceData", {})
        if not data:
            return

        ocio_colorspace = data["colorspace"]
        if not ocio_colorspace:
            return

        resolve_colorspace = get_remapped_colorspace_to_native(
            ocio_colorspace_name=ocio_colorspace,
            host_name="resolve",
            imageio_host_settings=self._host_imageio_settings
        )
        if resolve_colorspace:
            return resolve_colorspace
        else:
            self.log.warning(
                f"No mapping from OCIO colorspace '{ocio_colorspace}' "
                "found to a Resolve colorspace. "
                "Ignoring colorspace."
            )

    def _set_colorspace_from_representation(
            self, media_pool_item, representation: dict):
        """Set the colorspace for the media pool item.

        Args:
            media_pool_item (MediaPoolItem): The media pool item.
            representation (dict): The representation data.
        """
        # Set the Resolve Input Color Space for the media.
        colorspace = self._get_colorspace(representation)
        if colorspace:
            result = set_colorspace(media_pool_item, colorspace)
            if not result:
                self.log.warning(
                    f"Failed to apply colorspace: {colorspace}."
                )
