from __future__ import annotations

import json
from pathlib import Path
import random

from ayon_core.pipeline import AYON_CONTAINER_ID
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadError,
    LoadItem,
    LoadItemResult,
    RepresentationContext,
)

from ayon_resolve.api import lib, constants
from ayon_resolve.api.pipeline import parse_media_pool_container
from ayon_resolve.api.plugin import (
    ResolveLoadPlugin,
    get_editorial_publish_data,
)


class LoadEditorialPackage(ResolveLoadPlugin):
    """Load editorial package to timeline.

    Loading timeline from OTIO file included media sources
    and timeline structure.
    """

    product_base_types = {"editorial_pkg"}

    representations = {"*"}
    extensions = {"otio"}

    label = "Load as Timeline"
    order = -10
    icon = {"type": "awesome-font", "name": "ei.align-left", "color": "orange"}

    def load(self, item: LoadItem) -> list[ContainerItem]:
        return [self._load(item.context, dict(item.options))]

    def _load(self, context: RepresentationContext, data: dict) -> ContainerItem:
        files = self.filepath_from_context(context)
        name = context.product_name

        search_folder_path = Path(files).parent / "resources"
        if not search_folder_path.exists():
            search_folder_path = Path(files).parent

        project = lib.get_current_resolve_project()
        media_pool = project.GetMediaPool()
        folder_path = context.folder_path

        # create versioned bin for editorial package
        version_name = context.version_entity["name"]
        loaded_bin = lib.create_bin(f"{folder_path}/{name}/{version_name}")

        # make timeline unique name based on folder path
        folder_path_name = folder_path.replace("/", "_").lstrip("_")
        loaded_timeline_name = (
            f"{folder_path_name}_{name}_{version_name}_timeline")
        import_options = {
            "timelineName": loaded_timeline_name,
            "importSourceClips": True,
            "sourceClipsPath": search_folder_path.as_posix(),
        }

        # import timeline from otio file
        timeline = media_pool.ImportTimelineFromFile(files, import_options)

        # get timeline media pool item for metadata update
        timeline_media_pool_item = lib.get_timeline_media_pool_item(
            timeline, loaded_bin
        )

        # Update the metadata
        clip_data = self._get_container_data(
            context, data)

        timeline_media_pool_item.SetMetadata(
            constants.AYON_TAG_NAME, json.dumps(clip_data)
        )

        # set clip color based on random choice
        clip_color = self.get_random_clip_color()
        timeline_media_pool_item.SetClipColor(clip_color)

        # TODO: there are two ways to import timeline resources (representation
        #   and resources folder) but Resolve seems to ignore any of this
        #   since it is importing sources automatically. But we might need
        #   to at least set some metadata to those loaded media pool items
        print("Timeline imported: ", timeline)
        return self.container_from_record(
            parse_media_pool_container(timeline_media_pool_item),
            timeline_media_pool_item,
        )

    def update_batch(self, items):
        """Load the new version as another timeline.

        The timeline of the previous version stays, but is not a container
            anymore. The container of the new timeline replaces it.
        """
        timeline_media_pool_items = self.get_items(
            [container for container, _ in items]
        )
        results = []
        for item, timeline_media_pool_item in zip(
            items, timeline_media_pool_items
        ):
            container, context = item
            try:
                if timeline_media_pool_item is None:
                    raise LoadError(
                        f"Timeline of container '{container.label}'"
                        " was not found in the media pool"
                    )
                new_container = self._update(
                    container, context, timeline_media_pool_item
                )
                results.append(LoadItemResult(item, [new_container]))
            except Exception as exc:
                self.log.warning("Update failed", exc_info=True)
                results.append(LoadItemResult.from_exception(item, exc))
        new_containers = [
            container for result in results for container in result.containers
        ]
        self.load_context.add_containers(new_containers)
        return results

    def _update(
        self,
        container: ContainerItem,
        context: RepresentationContext,
        timeline_media_pool_item,
    ) -> ContainerItem:
        """Update the container with the latest version."""

        # Get the latest version of the container data
        clip_data = timeline_media_pool_item.GetMetadata(
            constants.AYON_TAG_NAME)
        clip_data = json.loads(clip_data)

        clip_data["load"] = {}

        # update publish key in publish container data to be False
        if clip_data["publish"]["publish"] is True:
            clip_data["publish"]["publish"] = False

        timeline_media_pool_item.SetMetadata(
            constants.AYON_TAG_NAME, json.dumps(clip_data))

        return self._load(context, container.scene_data)

    def _get_container_data(
        self,
        context: RepresentationContext,
        data: dict
    ) -> dict:
        """Return metadata related to the representation and version."""

        # add additional metadata from the version to imprint AYON knob
        version_entity = context.version_entity

        for key in ("_item", "name"):
            data.pop(key, None)  # remove unnecessary key from the data if it exists

        data = {
            "load": data,
        }

        # add version attributes to the load data
        data["load"].update(
            version_entity["attrib"]
        )

        # add variables related to version context
        data["load"].update(
            {
                "schema": "ayon:container-3.0",
                "id": AYON_CONTAINER_ID,
                "loader": self.identifier,
                "author": version_entity["data"]["author"],
                "representation": context.representation_id,
                "version": version_entity["version"],
            }
        )

        # add publish data for streamline publishing
        data["publish"] = get_editorial_publish_data(
            folder_path=context.folder_path,
            product_name=context.product_name,
            version=version_entity["version"],
            task=context.representation_entity["context"].get(
                "task", {}).get("name"),
        )

        return data

    def get_random_clip_color(self):
        """Return clip color."""

        # list of all available davinci resolve clip colors
        colors = [
            "Orange",
            "Apricot"
            "Yellow",
            "Lime",
            "Olive",
            "Green",
            "Teal",
            "Navy",
            "Blue",
            "Purple",
            "Violet",
            "Pink",
            "Tan",
            "Beige",
            "Brown",
            "Chocolate",
        ]

        # return one of the colors based on random position
        return random.choice(colors)
