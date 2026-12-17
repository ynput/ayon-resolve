from __future__ import annotations

import json
import os
from typing import Any
from pathlib import Path
from pprint import pformat

import pyblish.api
from ayon_core.lib import StringTemplate, filter_profiles
from ayon_core.pipeline import (
    Anatomy,
    get_current_project_name,
    publish,
    PublishError,
)
from ayon_core.pipeline.context_tools import get_current_task_entity
from ayon_resolve.api.lib import (
    get_current_resolve_project,
    maintain_current_timeline,
    maintain_page_by_name,
)
from ayon_resolve.api.rendering import (
    RenderOverrideError,
    get_render_overrides,
    maintain_settings,
    modify_preset_file,
    render_clip_to_intermediate_file,
    render_timeline_intermediate_file,
    set_format_and_codec,
    set_render_preset_from_file,
)
from ayon_resolve.utils import RESOLVE_ADDON_ROOT


class ExtractProductResources(
    publish.Extractor,
    publish.ColormanagedPyblishPluginMixin
):
    """Extract product resources (intermediate files).

    Handles two product base types:
    - ``editorial_pkg``: renders the full active timeline to a video container
      and optionally exports an OTIO file alongside it.
    - ``clip``: renders the exact frame range of a single ``TimelineItem`` on
      the active timeline, producing either a video container or an image
      sequence depending on the configured format.

    Settings are resolved per-instance from
    ``resolve → publish → ExtractProductResources → profiles``, matched on task
    type / task name and ``product_base_type``.

    The representation collected from the clip's source media is replaced by
    the rendered outputs unless the profile has
    ``keep_original_representation`` enabled. Without a matching profile
    nothing is rendered and the original is kept. A matching profile must have
    output definitions. The plugin fails when the instance ends up with no
    representations.
    """

    label = "Extract Product Resources"
    order = pyblish.api.ExtractorOrder - 0.45
    families = ["editorial_pkg", "clip"]

    # settings
    profiles = []

    def process(self, instance):
        instance.data.setdefault("representations", [])
        profile, all_output_settings = self.get_settings(instance)

        # Drop the original representation when rendered outputs take its
        # place. Without a profile nothing is rendered, so it is kept.
        if profile and not profile["keep_original_representation"]:
            instance.data["representations"] = []

        for settings in all_output_settings:
            preset_path = Path(self.resolve_preset_path(settings["preset_path"]))
            product_base_type = instance.data["productBaseType"]

            if product_base_type in ("editorial_pkg", "plate"):
                self._warn_missing_colorspace(settings)
            try:
                if product_base_type == "editorial_pkg":
                    self._process_editorial_pkg(
                        instance, settings, preset_path)
                elif product_base_type == "plate":
                    self._process_plate(instance, settings, preset_path)
            except RenderOverrideError as exc:
                raise PublishError(
                    f"Render overrides of output '{settings['name']}'"
                    " failed.",
                    description=str(exc),
                ) from exc
            if product_base_type not in ("editorial_pkg", "plate"):
                self.log.warning(
                    "ExtractProductResources: unhandled product base type '%s', skipping.", product_base_type
                )
                return

        if not instance.data["representations"]:
            raise PublishError(
                self._get_no_representations_message(instance, profile)
            )

    def get_settings(
        self, instance
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Return the matching profile and normalised render settings.

        Looks up ``resolve → publish → ExtractProductResources → profiles``,
        then profile-matches on task type / task name / product_base_type.

        Returns a tuple of the matched profile and a list of flat dicts, one
        per output definition, with keys:
            ``file_format``, ``codec``, ``preset_path``,
            and for *editorial_pkg* only: ``export_otio``, ``otio_rootless``.
        When no profile matches, ``(None, [])`` is returned.

        Raises:
            PublishError: If the matching profile has no output definitions.
        """
        entity = get_current_task_entity()
        task_type = entity.get("taskType")
        task_name = entity.get("taskName")
        product_base_type = instance.data["productBaseType"]

        profile = filter_profiles(
            self.profiles,
            {
                "task_types": task_type,
                "task_names": task_name,
                "product_base_type": product_base_type,
            },
        )

        if not profile:
            self.log.info(
                "No matching profile found for task type '%s', task name '%s' "
                "and product base type '%s'. Nothing will be rendered.",
                task_type, task_name, product_base_type,
            )
            return None, []

        self.log.debug(f"Matched preset: {profile.get('name')}")

        result = []
        for preset in profile.get(product_base_type, []):
            normalized = self._normalize_preset(preset)
            result.append(normalized)

        if not result:
            raise PublishError(
                f"No output definitions found in profile "
                f"'{profile.get('name')}' matching task type '{task_type}', "
                f"task name '{task_name}' and product base type "
                f"'{product_base_type}'. Please add at least one output "
                "definition to this profile in the 'Extract Product "
                "Resources' settings of the Resolve addon."
            )

        return profile, result

    def _get_no_representations_message(self, instance, profile) -> str:
        """Explain why the instance ended up without any representation."""
        product_base_type = instance.data["productBaseType"]
        label = instance.data.get("label") or instance.name

        settings_hint = (
            "in the 'Extract Product Resources' settings of the Resolve addon"
        )
        if not profile:
            entity = get_current_task_entity()
            reason = (
                "No profile matches task type "
                f"'{entity.get('taskType')}', task name "
                f"'{entity.get('taskName')}' and product base type "
                f"'{product_base_type}', so nothing is rendered."
            )
            solution = (
                "Please add a profile matching the task and product base "
                f"type with at least one output definition {settings_hint}."
            )
            if product_base_type != "editorial_pkg":
                # nothing was rendered, so the clip's source media was the
                # only candidate to publish
                reason += (
                    " The clip has no source media to publish as is,"
                    " is it offline?"
                )
                solution = (
                    "Depending on what should be published, either bring the "
                    "clip's media online to publish it as is, or add a "
                    "profile matching the task and product base type with at "
                    f"least one output definition {settings_hint} to render "
                    "it."
                )
        else:
            reason = (
                f"Profile '{profile.get('name')}' did not produce any "
                "representation, check the warnings above."
            )
            solution = (
                "Please review the output definitions of this profile "
                f"{settings_hint}."
            )

        return (
            f"No representations to integrate for {product_base_type} "
            f"'{label}'. {reason} {solution}"
        )

    def _normalize_preset(self, preset):
        """Flatten the nested preset structure into a render-ready dict."""
        preset_type = preset["output_defs"]["preset_type"]
        fmt = preset["output_defs"][preset_type]
        overrides = preset["output_defs"].get("render_overrides") or {}

        normalized = {
            "name":        preset["shared"]["repre_name"],
            "file_format": fmt.get("format"),
            "codec":       fmt.get("codec"),
            "preset_path": fmt.get("preset_path"),
            "with_handles": preset["output_defs"].get("with_handles"),
            "tags":        preset["shared"]["tags"],
            "custom_tags": preset["shared"]["custom_tags"],
            "export_otio": preset["output_defs"].get("export_otio"),
            "otio_rootless": preset["output_defs"].get("otio_rootless"),
            "colorspace": preset["shared"].get("colorspace"),
            # explicit overrides, for built-in and custom presets
            "color_output": overrides.get("color_output", "preset"),
            "render_settings": self._get_render_overrides(overrides),
            # JSON overrides, only for custom presets
            "settings_overrides": self._parse_json_overrides(
                fmt.get("settings_overrides"),
                "settings_overrides",
            ),
        }
        self.log.debug(f"{normalized = }")
        return normalized

    def _warn_missing_colorspace(self, settings: dict[str, Any]) -> None:
        """The OCIO colorspace of the representation is not derived from
        the Colour Output: name it when the output was changed."""
        color_output = settings.get("color_output")
        if color_output in (None, "", "preset") or settings.get("colorspace"):
            return
        self.log.warning(
            f"Output '{settings['name']}' renders with Colour Output"
            f" '{color_output}' but has no 'Colorspace' in its shared"
            " attributes: the representation gets no matching OCIO"
            " colorspace."
        )

    def _get_render_overrides(self, overrides: dict) -> dict[str, Any]:
        """Render settings of the 'Render Overrides' of an output def."""
        try:
            return get_render_overrides(
                overrides.get("color_output"),
                overrides.get("disable_data_burn_in", False),
            )
        except ValueError as exc:
            raise PublishError(
                f"{exc} Please pick a Colour Output in the Extract Product"
                " Resources settings of the Resolve addon."
            )

    def _parse_json_overrides(self, value, label: str) -> dict[str, Any]:
        """Parse a JSON object string from settings, empty -> {}.

        The server validates the JSON on save, this guards against
        overrides that reached the settings some other way.
        """
        if not value or not str(value).strip():
            return {}
        try:
            data = json.loads(value)
        except ValueError as exc:
            raise PublishError(
                f"Invalid JSON in Extract Product Resources '{label}':"
                f" {exc}. Please fix it in the Resolve addon settings."
            )
        if not isinstance(data, dict):
            raise PublishError(
                f"Extract Product Resources '{label}' must be a JSON object"
                f" like {{\"key\": \"value\"}}, got: {value}"
            )
        return data

    def resolve_preset_path(self, preset_path):
        """Resolve the path to a render preset file.

        The path can be defined in settings and can contain template keys
        and environment variables. This method will try to resolve the path
        and return the first valid path found. If no valid path is found,
        it will return the original path.
        """
        # If the path is set and it's found on disk, return it directly
        if preset_path and os.path.exists(preset_path):
            return preset_path

        # We may have path for another platform, like C:/path/to/file
        # or a path with template keys, like {project[code]} or both.
        # Try to fill path with environments and anatomy roots
        project_name = get_current_project_name()
        anatomy = Anatomy(project_name)

        # Simple check whether the path contains any template keys
        if "{" in preset_path:
            fill_data = dict(os.environ.items())
            fill_data["root"] = anatomy.roots
            fill_data["project"] = {
                "name": project_name,
                "code": anatomy.project_code,
            }
            # Add custom key for AYON bundled presets
            fill_data["ayon_render_presets"] = os.path.join(
                RESOLVE_ADDON_ROOT, "presets", "render")

            # Format the template using local fill data
            result = StringTemplate.format_template(preset_path, fill_data)
            if not result.solved:
                return preset_path

            preset_path = result.normalized()
            if os.path.exists(preset_path):
                return preset_path

        # If the path were set in settings using a Windows path and we
        # are now on a Linux system, we try to convert the solved path to
        # the current platform.
        while True:
            try:
                solved_path = anatomy.path_remapper(preset_path)
            except KeyError as missing_key:
                raise KeyError(
                    f"Could not solve key '{missing_key}'"
                    f" in template path '{preset_path}'"
                )

            if solved_path is None:
                solved_path = preset_path
            if solved_path == preset_path:
                break
            preset_path = solved_path

        solved_path = os.path.normpath(solved_path)
        return solved_path

    # ------------------------------------------------------------------
    # Product Base Type handlers
    # ------------------------------------------------------------------
    def _process_editorial_pkg(self, instance, settings, preset_path):
        """Render the active timeline.

        And produce an intermediate representation.
        """
        folder_path = instance.data["folderPath"]
        timeline_mp_item = instance.data.get("mediaPoolItem")
        if timeline_mp_item is None:
            self.log.warning(
                "No mediaPoolItem on instance — cannot render editorial_pkg."
            )
            return

        timeline_name = timeline_mp_item.GetName()
        folder_path_name = folder_path.lstrip("/").replace("/", "_")
        staging_dir = os.path.normpath(
            os.path.join(
                self.staging_dir(instance),
                f"{folder_path_name}_{timeline_name}",
            )
        )
        self.log.info("Staging directory: %s", staging_dir)

        with maintain_current_timeline(timeline_mp_item) as timeline:
            if instance.data.get("creator_settings", {}).get("clear_marks", False):
                timeline.ClearMarkInOut()
            self.log.info(f"Rendering timeline: {timeline.GetName()}")
            with maintain_settings(
                timeline,
                settings.get("settings_overrides"),
                settings.get("color_output"),
            ):
                rendered = render_timeline_intermediate_file(
                    timeline,
                    Path(staging_dir),
                    preset_path,
                    settings["file_format"],
                    settings["codec"],
                    settings.get("render_settings"),
                )

        self.log.debug("Rendered output: %s", rendered)

        representation = {
            "name":       settings["name"],
            "outputName": settings["name"],
            "tags":       settings.get("tags", []),
            "custom_tags": settings.get("custom_tags", []),
            "link_to_otio": True,
            "export_otio":   settings.get("export_otio", True),
            "otio_rootless": settings.get("otio_rootless", True),
        }
        # check if rendered is a list (multiple files) or a single file
        if isinstance(rendered, list):
            files = [file.name for file in rendered]
            representation.update({
                "ext":        rendered[0].suffix.lstrip(".").lower(),
                "files":      files,
                "stagingDir": str(rendered[0].parent),
                "frameStart": timeline.GetStartFrame(),
                "frameEnd":   timeline.GetEndFrame(),
            })
        else:
            representation.update({
                "ext":        rendered.suffix.lstrip(".").lower(),
                "files":      rendered.name,
                "stagingDir": str(rendered.parent),
            })

        # ensure valid name
        if not representation["name"]:
            self.log.warning("Could not find representation name from settings, using extension")
            representation["name"] = representation["ext"]

        # attach colorspace to the representation
        if settings.get("colorspace"):
            colorspace = settings["colorspace"]
            self.set_representation_colorspace(
                representation, instance.context, colorspace)
            self.log.debug("Set colorspace: %s", colorspace)

        instance.data["representations"].append(representation)
        self.log.info(
            "Added intermediate representation: %s",
            representation["stagingDir"],
        )

    def _process_plate(self, instance, settings, preset_path):
        """Render a single TimelineItem's frame range on the active timeline."""
        timeline_item = instance.data.get("timelineItem")
        if timeline_item is None:
            raise RuntimeError(
                "instance.data['timelineItem'] is required for 'plate' "
                "products, but was not found."
            )

        # Adjust handles - use track item handles if they are shorter
        # than expected instance handles.
        available_head = min(
            instance.data["handleStart"], timeline_item.GetLeftOffset())
        available_tail = min(
            instance.data["handleEnd"], timeline_item.GetRightOffset())
        clip_duration = int(timeline_item.GetDuration())
        self.log.info(
            "Available handles: start=%s, end=%s, clip_duration=%s",
            available_head, available_tail, clip_duration)

        frame_start = instance.data["frameStart"]

        folder_slug = instance.data["folderPath"].lstrip("/").replace("/", "_")
        clip_name = timeline_item.GetName()
        staging_dir = (
            Path(self.staging_dir(instance)) / f"{folder_slug}_{clip_name}_{settings['name']}"
        )
        staging_dir.mkdir(parents=True, exist_ok=True)
        self.log.info("Staging directory: %s", staging_dir)

        preset_data = {}
        if settings["with_handles"]:
            preset_data.update({
                "NumFramesOfHandles": max(available_head, available_tail)
            })
            repre_frame_start = frame_start - available_head
            repre_frame_end = frame_start + available_tail + clip_duration - 1
        else:
            repre_frame_start = frame_start
            repre_frame_end = frame_start + clip_duration - 1

        # Modify preset file
        modified_preset_path = modify_preset_file(
            preset_path,
            Path(self.staging_dir(instance)),
            preset_data,
        )
        self.log.info("Modified preset path: %s", modified_preset_path)

        with maintain_page_by_name("Deliver"):
            if not set_render_preset_from_file(modified_preset_path.as_posix()):
                raise RuntimeError(
                    f"Unable to load render preset: {modified_preset_path}"
                )

            format_ext = set_format_and_codec(
                settings["file_format"], settings["codec"]
            )
            if not format_ext:
                raise RuntimeError(
                    f"Unable to set render format '{settings['file_format']}' "
                    f"/ codec '{settings['codec']}'."
                )
            # the clip renders from the current timeline
            timeline = get_current_resolve_project().GetCurrentTimeline()
            with maintain_settings(
                timeline,
                settings.get("settings_overrides"),
                settings.get("color_output"),
            ):
                rendered = render_clip_to_intermediate_file(
                    timeline_item,
                    staging_dir,
                    settings.get("render_settings"),
                )

        representation = {
            "name":       settings["name"],
            "outputName": settings["name"],
            "stagingDir": str(staging_dir),
            "tags":       settings.get("tags", []),
            "custom_tags": settings.get("custom_tags", []),
        }

        # check if rendered_file is folder and return first file
        if isinstance(rendered, list):
            files = [file.name for file in rendered]
            representation.update({
                "ext":        rendered[0].suffix.lstrip(".").lower(),
                "files":      files,
                "stagingDir": str(rendered[0].parent),
                "frameStart": repre_frame_start,
                "frameEnd":   repre_frame_end,
            })
        else:
            representation.update({
                "ext":        rendered.suffix.lstrip(".").lower(),
                "files":      rendered.name,
            })

        # ensure valid name
        if not representation["name"]:
            self.log.warning("Could not find representation name from settings, using extension")
            representation["name"] = representation["ext"]

        # attach colorspace to the representation
        if settings.get("colorspace"):
            colorspace = settings["colorspace"]
            self.set_representation_colorspace(
                representation, instance.context, colorspace)
            self.log.debug("Set colorspace: %s", colorspace)

        self.log.debug(f"Representation: {pformat(representation)}")
        instance.data["representations"].append(representation)
        self.log.info("Added clip intermediate representation: %s", staging_dir)
