from __future__ import annotations

import collections
import copy
import re
import uuid
from pathlib import Path
from typing import Any, Optional

import ayon_api

from ayon_core.pipeline.constants import AYON_INSTANCE_ID
from ayon_core.pipeline import (
    Creator,
    HiddenCreator,
    Anatomy
)
from ayon_core.pipeline.load import (
    ContainerItem,
    LoadItem,
    LoadItemResult,
    LoadPlugin,
    RepresentationContext,
    get_representation_path_with_anatomy,
)

from . import lib, constants
from .pipeline import containerise, ls, parse_container


SHARED_DATA_KEY = "ayon.resolve.instances"


class ResolveLoadPlugin(LoadPlugin):
    """Base class for Resolve load plugins.

    The 'scene_identifier' of a container is the unique id of its media pool
        item or timeline item, which stays the same between listings.
        Containers keep that Resolve object as 'item' in their transient
        data and the record of 'ls' as 'host_record'.
    """
    skip_discovery = True
    settings_category = "resolve"

    def get_anatomy(self, project_name: str) -> Anatomy:
        """Anatomy of a project, shared by the plugins of an operation."""
        anatomies = self.load_context.operation_shared_data.setdefault(
            "resolve.anatomies", {}
        )
        anatomy = anatomies.get(project_name)
        if anatomy is None:
            anatomy = Anatomy(project_name)
            anatomies[project_name] = anatomy
        return anatomy

    def filepath_from_context(self, context: RepresentationContext) -> str:
        return get_representation_path_with_anatomy(
            context.representation_entity,
            self.get_anatomy(context.project_name),
        )

    def find_items(self, unique_ids: set[str]) -> dict[str, Any]:
        """Find Resolve objects of containers by their unique id.

        Args:
            unique_ids (set[str]): Scene identifiers of containers.

        Returns:
            dict[str, Any]: Found objects by unique id.
        """
        return lib.get_media_pool_items_by_id(unique_ids)

    def get_items(self, containers: list[ContainerItem]) -> list[Any]:
        """Resolve object of each container, None when it was not found."""
        missing = {
            container.scene_identifier
            for container in containers
            if container.transient_data.get("item") is None
        }
        found = self.find_items(missing) if missing else {}
        output = []
        for container in containers:
            item = container.transient_data.get("item")
            if item is None:
                item = found.get(container.scene_identifier)
                if item is not None:
                    container.transient_data["item"] = item
            output.append(item)
        return output

    def collect_containers(self) -> list[ContainerItem]:
        """Containers of this plugin, 'ls' runs once for all plugins."""
        data = self.load_context.collection_shared_data
        records_by_loader = data.get("resolve_containers")
        if records_by_loader is None:
            records_by_loader = collections.defaultdict(list)
            for record in ls():
                records_by_loader[record["loader"]].append(record)
            data["resolve_containers"] = records_by_loader
        return [
            self.container_from_record(record)
            for record in records_by_loader.get(self.identifier, [])
        ]

    def container_from_record(self, record: dict[str, Any]) -> ContainerItem:
        """Container of a record of 'ls', with its Resolve object."""
        if "_item" in record:
            item = record["_item"]
        else:
            item = record["_timeline_item"]
        return ContainerItem(
            load_plugin_identifier=self.identifier,
            scene_identifier=item.GetUniqueId(),
            project_name=(
                record.get("project_name")
                or self.load_context.get_project_name()
            ),
            representation_id=record["representation"],
            label=record["name"],
            namespace=record["namespace"],
            version_locked=bool(record.get("version_locked")),
            transient_data={"host_record": record, "item": item},
        )

    def containerise(
        self,
        timeline_item: Any,
        context: RepresentationContext,
        name: str,
        namespace: str,
        data: Optional[dict[str, Any]] = None,
    ) -> ContainerItem:
        """Imprint a timeline item as container of this plugin."""
        containerise(
            timeline_item,
            name,
            namespace,
            context.to_legacy_dict(),
            self.identifier,
            data,
        )
        return self.container_from_record(parse_container(timeline_item))

    def get_latest_version_ids(
        self, contexts: list[RepresentationContext]
    ) -> set[str]:
        """Ids of the latest versions of the products, one query per project.
        """
        product_ids_by_project = collections.defaultdict(set)
        for context in contexts:
            product_ids_by_project[context.project_name].add(
                context.version_entity["productId"]
            )
        output = set()
        for project_name, product_ids in product_ids_by_project.items():
            last_versions = ayon_api.get_last_versions(
                project_name, product_ids, fields={"id"}
            )
            output.update(
                version["id"]
                for version in last_versions.values()
                if version
            )
        return output

    def switch_batch(
        self,
        items: list[tuple[ContainerItem, RepresentationContext]],
    ) -> list[LoadItemResult]:
        """Take over containers of other plugins in one batch.

        They are loaded in one 'load_batch' and then removed in one call,
            instead of one load and one remove per container. Own
            containers are switched by the default.
        """
        results: list[Optional[LoadItemResult]] = [None] * len(items)
        own = []
        others = []
        for index, (container, _) in enumerate(items):
            if container.load_plugin_identifier == self.identifier:
                own.append(index)
            else:
                others.append(index)
        if own:
            own_results = super().switch_batch([items[i] for i in own])
            for index, result in zip(own, own_results):
                results[index] = result

        if others:
            contexts = [items[index][1] for index in others]
            defaults = self.get_default_options(contexts)
            load_results = self.load_batch([
                LoadItem(
                    context,
                    options=dict(defaults),
                    parent_id=items[index][0].parent_scene_identifier,
                    replaces=items[index][0],
                )
                for index, context in zip(others, contexts)
            ])
            loaded = [
                (index, result)
                for index, result in zip(others, load_results)
                if result.success
            ]
            remove_result = self.load_context.remove_containers(
                [items[index][0] for index, _ in loaded]
            )
            remove_errors = {
                index: item_result.error
                for (index, _), item_result in zip(
                    loaded, remove_result.items
                )
                if not item_result.success
            }
            for index, load_result in zip(others, load_results):
                if not load_result.success:
                    results[index] = LoadItemResult(
                        items[index],
                        error=load_result.error,
                        traceback=load_result.traceback,
                    )
                    continue
                error = remove_errors.get(index)
                if error:
                    error = (
                        "Loaded the new representation but failed to"
                        f" remove the old container: {error}"
                    )
                results[index] = LoadItemResult(
                    items[index], load_result.containers, error=error
                )
        return results


def get_media_file_info(
    context: RepresentationContext,
    anatomy: Anatomy,
    skip_slate_frames: bool = True,
) -> dict[str, Any]:
    """Return media info for Resolve 'MediaPool.ImportMedia'.

    Resolve imports a single file from its path and an image sequence
    from a printf-style frame token path with its first and last frame,
    e.g. clip "file_[001-100].dpx":
        {"FilePath": "file_%03d.dpx", "StartIndex": 1, "EndIndex": 100}

    Args:
        context (RepresentationContext): Representation to import.
        anatomy (Anatomy): Anatomy of the representation's project.
        skip_slate_frames (bool): Start the sequence after the slate frames.
            They may differ in resolution, which makes Resolve split the
            sequence into multiple media items.

    Returns:
        dict[str, Any]: 'FilePath', with 'StartIndex' and 'EndIndex' for
            an image sequence.
    """
    representation = context.representation_entity

    # Get path to representation with correct frame number
    repre_path = get_representation_path_with_anatomy(
        representation, anatomy)

    first_frame = representation["context"].get("frame")
    if first_frame is None:
        return {"FilePath": repre_path}

    repre_files = [
        file["path"].format(root=anatomy.roots)
        for file in representation["files"]
    ]

    # Get path with printf-style frame token, e.g. 'file.%06d.exr'.
    frame_padding = len(first_frame)
    frame_repre = copy.deepcopy(representation)
    frame_repre["attrib"]["template"] = re.sub(
        r"\{frame:[^}]*\}", "{frame}", frame_repre["attrib"]["template"]
    )
    frame_repre["context"]["frame"] = f"%0{frame_padding}d"
    abs_filepath = Path(
        get_representation_path_with_anatomy(frame_repre, anatomy)
    )

    slate_frames = 0
    if skip_slate_frames:
        slate_frames = representation.get("data", {}).get("slateFrames", 0)
    if slate_frames >= len(repre_files):
        raise RuntimeError(
            f"Representation has {slate_frames} slate frame(s) but only"
            f" {len(repre_files)} file(s). Nothing to import."
        )

    return {
        "FilePath": abs_filepath.as_posix(),
        "StartIndex": int(first_frame) + slate_frames,
        "EndIndex": int(first_frame) + len(repre_files) - 1,
    }


def get_or_import_bin_media(
    media_pool, requests: list[tuple[str, str, dict[str, Any]]]
) -> list[Any]:
    """Media pool item of a file in a bin, imported when the bin has none.

    A bin that has a media item whose file name contains the file name is
    re-used. The missing media of each bin are imported in one call.

    Args:
        media_pool (resolve.MediaPool): Media pool of the project.
        requests (list[tuple[str, str, dict[str, Any]]]): Bin path, file
            name and import info (see 'get_media_file_info') per media.

    Returns:
        list[Optional[resolve.MediaPoolItem]]: Item per request, None when
            Resolve did not import it.
    """
    output = [None] * len(requests)
    indexes_by_bin = collections.defaultdict(list)
    for index, (bin_path, _, _) in enumerate(requests):
        indexes_by_bin[bin_path].append(index)

    for bin_path, indexes in indexes_by_bin.items():
        # create project bin for the media to be imported into
        media_bin = lib.create_bin(bin_path)
        bin_media = [
            (
                lib.get_reformated_path(
                    clip.GetClipProperty("File Name"), first=True
                ),
                clip,
            )
            for clip in media_bin.GetClipList()
        ]

        import_indexes = []
        for index in indexes:
            file_name = requests[index][1]
            output[index] = next(
                (clip for name, clip in bin_media if file_name in name),
                None,
            )
            if output[index] is None:
                import_indexes.append(index)
        if not import_indexes:
            continue

        # The same file is imported once, others re-use it as from the bin
        file_infos = []
        info_index_by_key = {}
        for index in import_indexes:
            key = requests[index][1]
            if key not in info_index_by_key:
                info_index_by_key[key] = len(file_infos)
                file_infos.append(requests[index][2])
        imported = lib.import_media(media_pool, file_infos)
        for index in import_indexes:
            output[index] = imported[info_index_by_key[requests[index][1]]]
    return output


class ClipLoader:
    """Place a media pool item on a timeline as clip of a representation.

    Arguments:
        context (RepresentationContext): Representation of the clip.
        options (dict[str, Any]): Load options, possible keys: 'handles',
            'load_how' ('sequentially').
        timeline (resolve.Timeline): Timeline to place the clip on.
    """

    def __init__(self, context, options, timeline=None):
        self.data = {}
        self.context = context

        # try to get value from options or evaluate key value for `handles`
        self.with_handles = options.get("handles") is True

        # try to get value from options or evaluate key value for `load_how`
        self.sequential_load = (
            options.get("sequentially") or
            options.get("load_how") == "Sequentially in order"
        )

        self._populate_data()
        self.active_timeline = timeline

    def _populate_data(self):
        """ Gets context and convert it to self.data
        data structure:
            {
                "name": "assetName_productName_representationName"
                "binPath": "projectBinPath",
            }
        """
        # create name
        folder_entity = self.context.folder_entity
        product_name = self.context.product_name
        representation_name = self.context.representation_name

        folder_name = folder_entity["name"]
        folder_path = folder_entity["path"]

        self.data["clip_name"] = "_".join([
            folder_name,
            product_name,
            representation_name
        ])
        self.data["versionAttributes"] = self.context.version_entity["attrib"]

        self.data["timeline_basename"] = "timeline_{}_{}".format(
            product_name, representation_name)

        # video track name, the same for all versions of product
        # representation, so multiselection stays organized
        self.data["track_name"] = f"{product_name}_{representation_name}"

        # solve project bin structure path
        self.data["binPath"] = "Loader{}".format(folder_path)

        self.data["folderAttributes"] = copy.deepcopy(folder_entity["attrib"])

    def load(self, media_pool_item):
        """Place media pool item on the timeline

        Arguments:
            media_pool_item (resolve.MediaPoolItem): Media of the clip.

        Returns:
            resolve.TimelineItem: The placed clip.
        """
        _clip_property = media_pool_item.GetClipProperty
        source_in = int(_clip_property("Start"))
        source_out = int(_clip_property("End"))
        source_duration = int(_clip_property("Frames"))

        # Trim clip start if slate is present
        if "slate" in self.data["versionAttributes"]["families"]:
            source_in += 1
            source_duration = source_out - source_in + 1

        if not self.with_handles:
            # Load file without the handles of the source media
            # We remove the handles from the source in and source out
            # so that the handles are excluded in the timeline

            # get version data frame data from db
            version_attributes = self.data["versionAttributes"]
            frame_start = version_attributes.get("frameStart")
            frame_end = version_attributes.get("frameEnd")

            # The version data usually stored the frame range + handles of the
            # media however certain representations may be shorter because they
            # exclude those handles intentionally. Unfortunately the
            # representation does not store that in the database currently;
            # so we should compensate for those cases. If the media is too
            # short to contain the start handle and the frame range we assume
            # it is without handles and thus we do not need to remove the
            # handles from source and out.
            # The end handle is not required, reviews can miss a tail frame,
            # so the out frame is taken from the frame range duration.
            if frame_start is not None and frame_end is not None:
                # Version has frame range data, so we can compare media length
                handle_start = version_attributes.get("handleStart", 0)
                frame_duration = int(frame_end - frame_start + 1)
                if source_duration >= handle_start + frame_duration:
                    source_in += handle_start
                    source_out = source_in + frame_duration - 1

        # get timeline in
        timeline_start = self.active_timeline.GetStartFrame()
        if self.sequential_load:
            # place after the last item of the product track, if any
            timeline_in = int(timeline_start)
            track_index = lib.get_video_track_index_by_name(
                self.active_timeline, self.data["track_name"]
            )
            if track_index:
                track_end = lib.get_track_end_frame(
                    self.active_timeline, track_index
                )
                if track_end is not None:
                    timeline_in = max(timeline_in, track_end)
        else:
            # set timeline start frame + original clip in frame
            timeline_in = int(
                timeline_start + self.data["folderAttributes"]["clipIn"])

        # make track item from source in bin as item
        timeline_item = lib.create_timeline_item(
            media_pool_item,
            self.active_timeline,
            timeline_in,
            source_in,
            source_out,
            track_name=self.data["track_name"],
        )

        print("Loading clips: `{}`".format(self.data["clip_name"]))
        return timeline_item

    def update(self, timeline_item, media_pool_item):
        """Swap the media of a placed clip, keeping its trimming.

        Arguments:
            timeline_item (resolve.TimelineItem): Placed clip.
            media_pool_item (resolve.MediaPoolItem): New media of the clip.

        Returns:
            resolve.TimelineItem: The clip.
        """
        # Read trimming from timeline item
        timeline_item_in = timeline_item.GetLeftOffset()
        timeline_item_len = timeline_item.GetDuration()
        timeline_item_out = timeline_item_in + timeline_item_len

        lib.swap_clips(
            timeline_item,
            media_pool_item,
            timeline_item_in,
            timeline_item_out
        )

        print("Loading clips: `{}`".format(self.data["clip_name"]))
        return timeline_item


class ResolveCreator(Creator):
    """ Resolve Creator class wrapper"""

    skip_discovery = True
    settings_category = "resolve"
    host_name = "resolve"
    marker_color = "Purple"

    def create(self, product_name, instance_data, pre_create_data):
        # adding basic current context resolve objects
        self.project = lib.get_current_resolve_project()
        self.timeline = lib.get_current_timeline()

        if pre_create_data.get("use_selection", False):
            self.selected = lib.get_current_timeline_items(filter=True)
        else:
            self.selected = lib.get_current_timeline_items(filter=False)


class PublishableClip:
    """
    Convert a track item to publishable instance

    Args:
        timeline_item (hiero.core.TrackItem): hiero track item object
        kwargs (optional): additional data needed for rename=True (presets)

    Returns:
        hiero.core.TrackItem: hiero track item object with AYON tag
    """
    tag_data = {}
    types = {
        "shot": "shot",
        "folder": "folder",
        "episode": "episode",
        "sequence": "sequence",
        "track": "sequence",
    }

    # parents search pattern
    parents_search_pattern = r"\{([a-z]*?)\}"

    # default templates for non-ui use
    rename_default = False
    hierarchy_default = "{_folder_}/{_sequence_}/{_track_}"
    clip_name_default = "shot_{_trackIndex_:0>3}_{_clipIndex_:0>4}"
    variant_default = "<track_name>"
    review_source_default = None
    plate_product_type_default = "plate"
    count_from_default = 10
    count_steps_default = 10
    vertical_sync_default = False
    driving_layer_default = ""

    # Define which keys of the pre create data should also be 'tag data'
    tag_keys = {
        # renameHierarchy
        "hierarchy",
        # hierarchyData
        "folder", "episode", "sequence", "track", "shot",
        # publish settings
        "audio", "sourceResolution",
        # shot attributes
        "workfileFrameStart", "handleStart", "handleEnd"
    }

    def __init__(
            self,
            timeline_item_data: dict,
            vertical_clip_match: dict = None,
            vertical_clip_used: dict = None,
            pre_create_data: dict = None,
            media_pool_folder: str = None,
            rename_index: int = 0,
            data: dict = None,
        ):
        """ Initialize object

        Args:
            timeline_item_data (dict): timeline item data
            pre_create_data (dict): pre create data
            media_pool_folder (str): media pool folder
            rename_index (int): rename index
            data (dict): additional data

        """
        self.vertical_clip_match = vertical_clip_match
        self.vertical_clip_used = vertical_clip_used

        self.rename_index = rename_index
        self.tag_data = data or {}

        # get main parent objects
        self.timeline_item_data = timeline_item_data
        self.timeline_item = timeline_item_data["clip"]["item"]
        timeline_name = timeline_item_data["timeline"].GetName()
        self.timeline_name = str(timeline_name).replace(" ", "_")

        # track item (clip) main attributes
        self.ti_name = self.timeline_item.GetName()
        self.ti_index = int(timeline_item_data["clip"]["index"])

        # get track name and index
        track_name = timeline_item_data["track"]["name"]
        self.track_name = str(track_name).replace(" ", "_")  # TODO clarify
        self.track_index = int(timeline_item_data["track"]["index"])

        # adding ui inputs if any
        self.pre_create_data = pre_create_data or {}

        # adding media pool folder if any
        self.media_pool_folder = media_pool_folder

        # populate default data before we get other attributes
        self._populate_timeline_item_default_data()

        # use all populated default data to create all important attributes
        self._populate_attributes()

        # create parents with correct types
        self._create_parents()

    def convert(self):
        """ Convert track item to publishable instance.

        Returns:
            timeline_item (resolve.TimelineItem): timeline item with imprinted
                data in marker
        """
        # solve track item data and add them to tag data
        self._convert_to_tag_data()

        # if track name is in review track name and also if driving track name
        # is not in review track name: skip tag creation
        if (
            self.track_name in self.reviewable_source and
            self.hero_track not in self.reviewable_source
        ):
            return

        # deal with clip name
        new_name = self.tag_data.pop("newClipName")

        if self.rename:
            self.tag_data["asset"] = new_name
        else:
            media_pool_item = self.timeline_item.GetMediaPoolItem()
            media_name = ""
            if media_pool_item:
                media_name = media_pool_item.GetClipProperty("File Name")
            self.tag_data["asset"] = lib.get_folder_name_from_clip_name(
                self.ti_name, media_name
            )

        # AYON unique identifier
        folder_path = "/{}/{}".format(
            self.tag_data["hierarchy"],
            self.tag_data["asset"],
        )
        self.tag_data["folderPath"] = folder_path

        if not constants.AYON_MARKER_WORKFLOW:
            # create compound clip workflow
            lib.create_compound_clip(
                self.timeline_item_data,
                self.tag_data["asset"],
                self.media_pool_folder
            )

            # add timeline_item_data selection to tag
            self.tag_data.update({
                "track_data": self.timeline_item_data["track"]
            })

        return self.timeline_item

    def _populate_timeline_item_default_data(self):
        """ Populate default formatting data from track item. """

        self.timeline_item_default_data = {
            "_folder_": "shots",
            "_episode_": "sq01",
            "_sequence_": self.timeline_name,
            "_shot_": "sh###",
            "_track_": self.track_name,
            "_clip_": self.ti_name,
            "_trackIndex_": self.track_index,
            "_clipIndex_": self.ti_index,
        }

    def _populate_attributes(self):
        """ Populate main object attributes. """
        # track item frame range and parent track name for vertical sync check
        self.clip_in = int(self.timeline_item.GetStart())
        self.clip_out = int(self.timeline_item.GetEnd())

        # define ui inputs if non gui mode was used
        self.shot_num = self.ti_index

        # publisher ui attribute inputs or default values if gui was not used
        def get(key, default):
            """Shorthand access for code readability"""
            return self.pre_create_data.get(key) or default

        self.rename = get("clipRename", self.rename_default)
        self.clip_name = get("clipName", self.clip_name_default)
        self.hierarchy = get("hierarchy", self.hierarchy_default)
        self.count_from = get("countFrom", self.count_from_default)
        self.count_steps = get("countSteps", self.count_steps_default)
        self.variant = get("clip_variant", self.variant_default)
        self.plate_product_type = get(
            "plate_product_type", self.plate_product_type_default
        )
        self.vertical_sync = get("vSyncOn", self.vertical_sync_default)
        self.hero_track = get("vSyncTrack", self.driving_layer_default)
        self.hero_track = self.hero_track.replace(" ", "_")
        self.review_source = get(
            "reviewableSource", self.review_source_default
        )

        self.hierarchy_data = {
            key: get(key, self.timeline_item_default_data[f"_{key}_"])
            for key in ["folder", "episode", "sequence", "track", "shot"]
        }

        # build product name from layer name
        if self.variant == "<track_name>":
            self.variant = self.track_name

        # create product name for publishing
        # TODO: Use creator `get_product_name` to correctly define name
        self.product_name = self.plate_product_type + self.variant.capitalize()

    def _replace_hash_to_expression(self, name, text):
        """ Replace hash with number in correct padding. """
        _spl = text.split("#")
        _len = (len(_spl) - 1)
        _repl = "{{{0}:0>{1}}}".format(name, _len)
        new_text = text.replace(("#" * _len), _repl)
        return new_text

    def _convert_to_tag_data(self):
        """Convert internal data to tag data.

        Populating the tag data into internal variable self.tag_data
        """
        # define vertical sync attributes
        hero_track = True
        self.reviewable_source = ""

        if (
            self.vertical_sync
            and self.track_name not in self.hero_track
        ):
            hero_track = False

        # increasing steps by index of rename iteration
        self.count_steps *= self.rename_index

        hierarchy_formatting_data = {}
        _data = self.timeline_item_default_data.copy()
        if self.pre_create_data:

            # adding tag metadata from ui
            for _key, _value in self.pre_create_data.items():
                if _key in self.tag_keys:
                    self.tag_data[_key] = _value

            # backward compatibility for reviewableSource (2024.12.02)
            if "reviewTrack" in self.pre_create_data:
                _value = self.tag_data.pop("reviewTrack")
                self.tag_data["reviewableSource"] = _value

            # driving layer is set as positive match
            if hero_track or self.vertical_sync:
                # mark review track
                if self.review_source and (
                    self.review_source != self.review_source_default
                ):
                    # if review track is defined and not the same as default
                    self.reviewable_source = self.review_source

                # shot num calculate
                if self.rename_index == 0:
                    self.shot_num = self.count_from
                else:
                    self.shot_num = self.count_from + self.count_steps

            # clip name sequence number
            _data.update({"shot": self.shot_num})

            # solve # in test to pythonic expression
            for _key, _value in self.hierarchy_data.items():
                if "#" not in _value:
                    continue
                self.hierarchy_data[_key] = self._replace_hash_to_expression(
                    _key, _value
                )

            # fill up pythonic expresisons in hierarchy data
            for _key, _value in self.hierarchy_data.items():
                hierarchy_formatting_data[_key] = _value.format(**_data)
        else:
            # if no gui mode then just pass default data
            hierarchy_formatting_data = self.hierarchy_data

        tag_instance_data = self._solve_tag_hierarchy_data(
            hierarchy_formatting_data
        )

        tag_instance_data.update({"heroTrack": True})
        if hero_track and self.vertical_sync:
            self.vertical_clip_match.update(
                {
                    (self.clip_in, self.clip_out): tag_instance_data
                }
            )

        if not hero_track and self.vertical_sync:
            # driving layer is set as negative match
            for (hero_in, hero_out), hero_data in self.vertical_clip_match.items():  # noqa
                """Iterate over all clips in vertical sync match

                If clip frame range is outside of hero clip frame range
                then skip this clip and do not add to hierarchical shared
                metadata to them.
                """
                if self.clip_in < hero_in or self.clip_out > hero_out:
                    continue

                _distrib_data = copy.deepcopy(hero_data)
                _distrib_data["heroTrack"] = False

                # form used clip unique key
                data_product_name = hero_data["productName"]
                new_clip_name = hero_data["newClipName"]

                # get used names list for duplicity check
                used_names_list = self.vertical_clip_used.setdefault(
                    f"{new_clip_name}{data_product_name}", [])

                clip_product_name = self.product_name
                variant = self.variant

                # in case track name and product name is the same then add
                if self.variant == self.track_name:
                    clip_product_name = self.product_name

                # add track index in case duplicity of names in hero data
                # INFO: this is for case where hero clip product name
                #    is the same as current clip product name
                if clip_product_name in data_product_name:
                    clip_product_name = (
                        f"{clip_product_name}{self.track_index}")
                    variant = f"{variant}{self.track_index}"

                # in case track clip product name had been already used
                # then add product name with clip index
                if clip_product_name in used_names_list:
                    clip_product_name = (
                        f"{clip_product_name}{self.rename_index}")
                    variant = f"{variant}{self.rename_index}"

                _distrib_data["productName"] = clip_product_name
                _distrib_data["variant"] = variant
                # assign data to return hierarchy data to tag
                tag_instance_data = _distrib_data

                # add used product name to used list to avoid duplicity
                used_names_list.append(clip_product_name)
                break

        # add data to return data dict
        self.tag_data.update(tag_instance_data)

        # add uuid to tag data
        self.tag_data["uuid"] = str(uuid.uuid4())

        # add review track only to hero track
        if hero_track and self.reviewable_source:
            self.tag_data["reviewTrack"] = self.reviewable_source
        else:
            self.tag_data["reviewTrack"] = None

        # add only review related data if reviewable source is set
        if self.reviewable_source:
            review_switch = True
            reviewable_source = self.reviewable_source

            if self.vertical_sync and not hero_track:
                review_switch = False
                reviewable_source = False

            if review_switch:
                self.tag_data["review"] = True
            else:
                self.tag_data.pop("review", None)

            self.tag_data["reviewableSource"] = reviewable_source


    def _solve_tag_hierarchy_data(self, hierarchy_formatting_data):
        """ Solve tag data from hierarchy data and templates. """
        # fill up clip name and hierarchy keys
        hierarchy_filled = self.hierarchy.format(**hierarchy_formatting_data)
        clip_name_filled = self.clip_name.format(**hierarchy_formatting_data)

        return {
            "newClipName": clip_name_filled,
            "hierarchy": hierarchy_filled,
            "parents": self.parents,
            "hierarchyData": hierarchy_formatting_data,
            "productName": self.product_name,
            "productType": self.plate_product_type
        }

    def _convert_to_entity(self, key):
        """ Converting input key to key with type. """
        # convert to entity type
        folder_type = self.types.get(key)

        assert folder_type, "Missing folder type for `{}`".format(
            key
        )

        return {
            "folder_type": folder_type,
            "entity_name": self.hierarchy_data[key].format(
                **self.timeline_item_default_data
            )
        }

    def _create_parents(self):
        """ Create parents and return it in list. """
        self.parents = []

        pattern = re.compile(self.parents_search_pattern)
        par_split = [pattern.findall(t).pop()
                     for t in self.hierarchy.split("/")]

        for key in par_split:
            parent = self._convert_to_entity(key)
            self.parents.append(parent)


class HiddenResolvePublishCreator(HiddenCreator):
    skip_discovery = True
    host_name = "resolve"
    settings_category = "resolve"

    def collect_instances(self):
        pass

    def update_instances(self, update_list):
        pass

    def remove_instances(self, instances):
        pass


class ResolvePublishCreator(ResolveCreator):
    skip_discovery = True
    create_allow_context_change = True

    def collect_instances(self):
        pass

    def update_instances(self, update_list):
        pass

    def remove_instances(self, instances):
        pass


def get_editorial_publish_data(
    folder_path,
    product_name,
    version=None,
    task=None,
) -> dict:
    """Get editorial publish data from context.

    Args:
        folder_path (str): Folder path where editorial package is located.
        product_name (str): Editorial product name.
        version (Optional[str]): Editorial product version. Defaults to None.
        task (Optional[str]): Associated task name. Defaults to None (no task).

    Returns:
        dict: Editorial publish data.
    """
    data = {
        "id": AYON_INSTANCE_ID,
        "productType": "editorial_pkg",
        "productName": product_name,
        "folderPath": folder_path,
        "active": True,
        "publish": True,
    }

    if version:
        data["version"] = version

    if task:
        data["task"] = task

    return data


def get_representation_files(project_name, representation, anatomy=None):
    """
    Args:
        project_name (str): The name of the project.
        representation (dict): The representation to inspect.
        anatomy (Optional[Anatomy]): Anatomy of the project, created when
            not passed.

    Returns:
        list: The files associated to the representation.
    """
    if anatomy is None:
        anatomy = Anatomy(project_name)

    return [
        anatomy.fill_root(file_data["path"])
        for file_data in representation["files"]
    ]
