from __future__ import annotations

import os
import uuid
from typing import Any, Optional

from ayon_core.lib import BoolDef, EnumDef
from ayon_core.lib.transcoding import (
    VIDEO_EXTENSIONS,
    IMAGE_EXTENSIONS
)
from ayon_core.pipeline.load import (
    LoadItem,
    LoadItemResult,
    RemoveItem,
    RepresentationContext,
    UpdateItem,
)

from ayon_resolve.api import lib, plugin
from ayon_resolve.api.pipeline import (
    containerise,
    parse_container,
    update_container,
)


class LoadClip(plugin.ResolveLoadPlugin):
    """Load a product to timeline as clip

    Place clip to timeline on its asset origin timings collected
    during conforming to project
    """

    product_base_types = {"render2d", "source", "plate", "render", "review"}

    representations = {"*"}
    extensions = set(
        ext.lstrip(".") for ext in IMAGE_EXTENSIONS.union(VIDEO_EXTENSIONS)
    )

    label = "Load as clip"
    order = -10
    icon = {"type": "awesome-font", "name": "fa.code-fork", "color": "orange"}

    # presets
    clip_color_last = "Olive"
    clip_color = "Orange"

    def get_options(self, contexts):
        return [
            BoolDef(
                "handles",
                label="Include handles",
                default=False,
                tooltip="Load with handles or without?"
            ),
            EnumDef(
                "load_to",
                label="Where to load clips",
                items=[
                    "Current timeline",
                    "New timeline"
                ],
                default="Current timeline",
                tooltip="Where do you want clips to be loaded?"
            ),
            EnumDef(
                "load_how",
                label="How to load clips",
                items=[
                    "Original timing",
                    "Sequentially in order"
                ],
                default="Original timing",
                tooltip="Would you like to place it at original timing?"
            )
        ]

    def load(self, items: list[LoadItem]) -> list[LoadItemResult]:
        results: list[Optional[LoadItemResult]] = [None] * len(items)

        # One new timeline for all clips loaded to a new timeline
        new_timeline = None
        loaders = {}
        for index, item in enumerate(items):
            options = item.options
            try:
                if (
                    options.get("newTimeline")
                    or options.get("load_to") == "New timeline"
                ):
                    if new_timeline is None:
                        new_timeline = lib.get_new_timeline(
                            "timeline_{}_{}_{}".format(
                                item.context.product_name,
                                item.context.representation_name,
                                str(uuid.uuid4())[:8]
                            )
                        )
                    timeline = new_timeline
                else:
                    timeline = (
                        lib.get_current_timeline() or lib.get_new_timeline()
                    )
                loaders[index] = plugin.ClipLoader(
                    item.context, options, timeline
                )
            except Exception as exc:
                results[index] = LoadItemResult.from_exception(item, exc)

        media_pool_items = self._get_media_pool_items(
            items,
            {index: items[index].context for index in loaders},
            loaders,
            results,
        )
        latest_version_ids = self.get_latest_version_ids([
            items[index].context for index in media_pool_items
        ])
        for index, media_pool_item in media_pool_items.items():
            item = items[index]
            context = item.context
            try:
                timeline_item = loaders[index].load(media_pool_item)
                namespace = timeline_item.GetName()

                # update color of clip regarding the version order
                self.set_item_color(
                    timeline_item, context, latest_version_ids
                )

                data_imprint = self.get_tag_data(
                    context, context.product_name, namespace
                )
                containerise(
                    timeline_item,
                    context.product_name,
                    namespace,
                    context.to_legacy_dict(),
                    self.identifier,
                    data_imprint,
                )
                container = self.container_from_record(
                    parse_container(timeline_item)
                )
                results[index] = LoadItemResult(item, [container])
            except Exception as exc:
                self.log.warning("Load failed", exc_info=True)
                results[index] = LoadItemResult.from_exception(item, exc)
        return results

    def _get_media_pool_items(
        self,
        batch_items: list[Any],
        contexts: dict[int, RepresentationContext],
        loaders: dict[int, plugin.ClipLoader],
        results: list[Optional[LoadItemResult]],
    ) -> dict[int, Any]:
        """Media pool item per index, imported in one call per bin.

        Failed items have their result set in 'results'.
        """
        indexes = []
        requests = []
        for index, context in contexts.items():
            try:
                anatomy = self.get_anatomy(context.project_name)
                files = plugin.get_representation_files(
                    context.project_name,
                    context.representation_entity,
                    anatomy,
                )
                # make sure files list is not empty and first available file
                # exists
                filepath = next((f for f in files if os.path.isfile(f)), None)
                if not filepath:
                    raise FileNotFoundError(
                        "No file found in input files list"
                    )
                file_info = plugin.get_media_file_info(
                    context, anatomy, skip_slate_frames=False
                )
            except Exception as exc:
                results[index] = LoadItemResult.from_exception(
                    batch_items[index], exc
                )
                continue
            indexes.append(index)
            requests.append((
                loaders[index].data["binPath"],
                os.path.basename(filepath),
                file_info,
            ))

        project = lib.get_current_resolve_project()
        media_pool_items = plugin.get_or_import_bin_media(
            project.GetMediaPool(), requests
        )
        output = {}
        for index, request, media_pool_item in zip(
            indexes, requests, media_pool_items
        ):
            if media_pool_item is None:
                results[index] = LoadItemResult(
                    batch_items[index],
                    error=f"Failed to import media: {request[2]}",
                )
            else:
                output[index] = media_pool_item
        return output

    def update(self, items: list[UpdateItem]) -> list[LoadItemResult]:
        results: list[Optional[LoadItemResult]] = [None] * len(items)
        timeline_items = self.get_items([item.container for item in items])

        loaders = {}
        for index, (item, timeline_item) in enumerate(
            zip(items, timeline_items)
        ):
            container = item.container
            if timeline_item is None:
                results[index] = LoadItemResult(
                    item,
                    error=(
                        f"Timeline item of container '{container.label}'"
                        " was not found in the current timeline"
                    ),
                )
                continue
            loaders[index] = plugin.ClipLoader(item.context, {})

        media_pool_items = self._get_media_pool_items(
            items,
            {index: items[index].context for index in loaders},
            loaders,
            results,
        )
        latest_version_ids = self.get_latest_version_ids([
            items[index].context for index in media_pool_items
        ])

        # Media pool items of the updated clips, removed when unused
        previous_media = {}
        for index, media_pool_item in media_pool_items.items():
            item = items[index]
            container, context = item.container, item.context
            timeline_item = timeline_items[index]
            try:
                previous = timeline_item.GetMediaPoolItem()
                previous_media[previous.GetUniqueId()] = previous

                loaders[index].update(timeline_item, media_pool_item)

                # update color of clip regarding the version order
                self.set_item_color(
                    timeline_item, context, latest_version_ids
                )

                record = container.transient_data["host_record"]
                data_imprint = self.get_tag_data(
                    context, record["name"], record["namespace"]
                )
                update_container(timeline_item, data_imprint)
                results[index] = LoadItemResult(item, [container])
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                results[index] = LoadItemResult.from_exception(item, exc)

        # if original media pool item has no remaining usages left
        # remove it from the media pool
        self._remove_unused_media(previous_media.values())
        return results

    def get_tag_data(self, context, name, namespace):
        """Return data to be imprinted on the timeline item marker"""

        repre_entity = context.representation_entity
        version_entity = context.version_entity
        version_attributes = version_entity["attrib"]
        colorspace = version_attributes.get("colorSpace", None)
        object_name = "{}_{}".format(name, namespace)

        # add additional metadata from the version to imprint AYON tag
        # move all version data keys to tag data
        add_version_data_keys = [
            "frameStart", "frameEnd", "source", "author",
            "fps", "handleStart", "handleEnd"
        ]
        data = {
            key: version_attributes.get(key, "None")
            for key in add_version_data_keys
        }

        # add variables related to version context
        data.update({
            "representation": repre_entity["id"],
            "version": version_entity["version"],
            "colorspace": colorspace,
            "objectName": object_name
        })
        return data

    def set_item_color(self, timeline_item, context, latest_version_ids):
        """Color timeline item based on whether it is outdated or latest"""
        # set clip colour
        if context.version_entity["id"] in latest_version_ids:
            timeline_item.SetClipColor(self.clip_color_last)
        else:
            timeline_item.SetClipColor(self.clip_color)

    def remove(self, items: list[RemoveItem]) -> list[LoadItemResult]:
        timeline_items = self.get_items([item.container for item in items])
        found_items = [item for item in timeline_items if item is not None]
        media_pool_items = {}
        for timeline_item in found_items:
            media_pool_item = timeline_item.GetMediaPoolItem()
            media_pool_items[media_pool_item.GetUniqueId()] = media_pool_item

        timeline = lib.get_current_timeline()
        # DeleteClips function was added in Resolve 18.5+
        # by checking None we can detect whether the
        # function exists in Resolve
        if not found_items:
            pass
        elif timeline.DeleteClips is not None:
            timeline.DeleteClips(found_items)
        else:
            # Resolve versions older than 18.5 can't delete clips via API
            # so all we can do is just remove the ayon marker to 'untag' it
            for timeline_item in found_items:
                if lib.get_ayon_marker(timeline_item):
                    # Note: We must call `get_ayon_marker` because
                    # `delete_ayon_marker` uses a global variable set by
                    # `get_ayon_marker` to delete the right marker
                    # TODO: Improve code to avoid the global
                    #   `temp_marker_frame`
                    lib.delete_ayon_marker(timeline_item)

        # if media pool item has no remaining usages left
        # remove it from the media pool
        self._remove_unused_media(media_pool_items.values())

        results = []
        for item, timeline_item in zip(items, timeline_items):
            if timeline_item is None:
                results.append(LoadItemResult(
                    item,
                    error=(
                        f"Timeline item of container '{item.container.label}'"
                        " was not found in the current timeline"
                    ),
                ))
            else:
                results.append(LoadItemResult(item))
        return results

    @staticmethod
    def _remove_unused_media(media_pool_items):
        unused = [
            media_pool_item
            for media_pool_item in media_pool_items
            if int(media_pool_item.GetClipProperty("Usage")) == 0
        ]
        if unused:
            media_pool = lib.get_current_resolve_project().GetMediaPool()
            media_pool.DeleteClips(unused)
