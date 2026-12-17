"""
Rendering API wrapper for Blackmagic Design DaVinci Resolve.
"""
from __future__ import annotations

import contextlib
import io
import time
from pathlib import Path
from pprint import pformat
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from ayon_core.lib import Logger

from .lib import (
    get_current_resolve_project,
    maintain_current_timeline,
    maintain_page_by_name,
)

if TYPE_CHECKING:
    # Import the actual class here; it only runs during linting/type-checking
    from .utils import get_resolve_module
    resolve = get_resolve_module()

log = Logger.get_logger(__name__)


_SLEEP_TIME = 1
_PROCESSING_JOBS = []

# File extensions produced by Resolve that are image sequences (not containers)
_IMAGE_SEQUENCE_EXTS = frozenset({
    "exr", "dpx", "png", "tiff", "tif", "jpg", "jpeg", "cin",
})


def _collect_rendered_files(
    target_render_directory: Path,
    pattern: str = "*",
) -> list[Path]:
    """Return sorted rendered files matching *pattern* in the directory.

    Searches *target_render_directory* recursively, so both flat and nested
    (one or more levels of sub-folders) layouts are handled.

    Hidden files and folders (name starting with ``.``) are skipped. macOS
    writes an AppleDouble ``._<name>`` twin for every file, and ``.DS_Store``
    files, when rendering to a share without Apple metadata support. These
    are not part of the render output.

    Args:
        target_render_directory (Path): Directory where rendered files are.
        pattern (str): Glob pattern for file names.

    Returns:
        list[Path]: Sorted list of rendered file paths.
    """
    return sorted(
        path
        for path in target_render_directory.rglob(pattern)
        if path.is_file()
        and not any(
            part.startswith(".")
            for part in path.relative_to(target_render_directory).parts
        )
    )


# Colour outputs offered by the 'Render Overrides' settings. Each lists the
# values Resolve takes for that output per colour science, the newest
# Resolve names first (Resolve 21 renamed e.g. 'Rec.709' to
# 'Rec.709 BT.1886'), and the colour space / gamma tags of the render.
COLOR_OUTPUTS = {
    "rec709_gamma24": {
        "aces_odt": ("Rec.709 BT.1886", "Rec.709"),
        "output": "Rec.709 Gamma 2.4",
        "output_separate": ("Rec.709", "Gamma 2.4"),
        "tags": ("Rec.709", "Gamma 2.4"),
    },
    "srgb": {
        "aces_odt": ("sRGB Piecewise", "sRGB"),
        "output": "sRGB",
        "output_separate": ("Rec.709", "sRGB"),
        "tags": ("Rec.709", "sRGB"),
    },
    "p3d65_gamma26": {
        "aces_odt": ("P3-D65",),
        "output": "P3-D65",
        "output_separate": ("P3-D65", "Gamma 2.6"),
        "tags": ("P3-D65", "Gamma 2.6"),
    },
    "rec2020_gamma24": {
        "aces_odt": ("Rec.2020",),
        "output": "Rec.2020 Gamma 2.4",
        "output_separate": ("Rec.2020", "Gamma 2.4"),
        "tags": ("Rec.2020", "Gamma 2.4"),
    },
    "acescg": {
        "aces_odt": ("ACEScg - CSC", "ACEScg"),
        "output": "ACEScg",
        "output_separate": ("ACES (AP1)", "Linear"),
        "tags": ("ACES (AP1)", "Linear"),
    },
}
# keep the tags of the render preset / tag as the project output
COLOR_OUTPUT_PRESET = "preset"
COLOR_OUTPUT_PROJECT = "project"
_ACES_MODES = ("acescc", "acescct")
_MANAGED_MODES = ("davinciYRGBColorManaged", "davinciYRGBColorManagedv2")


class RenderOverrideError(RuntimeError):
    """Resolve refused a render override the settings ask for."""


def _as_setting(value) -> str:
    """A value as Resolve settings take it: strings, '1'/'0' for bools.

    Resolve returns a few settings as numbers (e.g. 'timelineFrameRate'
    24.0) but sets them from strings without a needless '.0'.
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _resolve_version() -> str:
    from . import bmdvr

    try:
        return bmdvr.GetVersionString()
    except Exception:  # only used in messages
        return "unknown"


def get_render_overrides(
    color_output: str | None = None,
    disable_data_burn_in: bool = False,
) -> dict:
    """Render settings of the explicit 'Render Overrides' settings.

    Args:
        color_output (str | None): 'preset' (or None) keeps the tags of the
            render preset, 'project' tags the file as the project or
            timeline output, any key of ``COLOR_OUTPUTS`` tags it as that
            output.
        disable_data_burn_in (bool): Render without the data burn-in.

    Returns:
        dict: Render setting name -> value for ``Project.SetRenderSettings``.
    """
    render_settings = {}
    if color_output == COLOR_OUTPUT_PROJECT:
        render_settings["ColorSpaceTag"] = "Same as Project"
        render_settings["GammaTag"] = "Same as Project"
    elif color_output in COLOR_OUTPUTS:
        color_space, gamma = COLOR_OUTPUTS[color_output]["tags"]
        render_settings["ColorSpaceTag"] = color_space
        render_settings["GammaTag"] = gamma
    elif color_output not in (None, "", COLOR_OUTPUT_PRESET):
        raise ValueError(f"Unknown colour output '{color_output}'.")
    if disable_data_burn_in:
        render_settings["DataBurnIn"] = "None"
    return render_settings


def apply_render_settings(bmr_project, render_settings: dict | None) -> None:
    """Apply render settings key by key, after the render preset was loaded.

    Loading a preset resets the render settings, so this must come after
    it. Each key is set alone so the error names the one Resolve refused.

    Args:
        bmr_project: Resolve project.
        render_settings (dict | None): Render setting name -> value as
            accepted by ``Project.SetRenderSettings``.

    Raises:
        RenderOverrideError: Resolve refused a key or value. The render
            would not be what the settings ask for, so it does not go on.
    """
    refused = []
    for key, value in (render_settings or {}).items():
        if bmr_project.SetRenderSettings({key: value}):
            log.info(f"Render setting override: {key} = {value!r}")
        else:
            refused.append(f"{key} = {value!r}")
    if refused:
        raise RenderOverrideError(
            "DaVinci Resolve {} refused the render settings: {}. The key or"
            " the value is not available for this format or Resolve"
            " version, please change 'Render Overrides' in the Extract"
            " Product Resources settings.".format(
                _resolve_version(), ", ".join(refused))
        )


def _settings_owner(timeline, project, key: str):
    """Return the object a setting applies to and a label for logging.

    A timeline with 'useCustomSettings' owns the settings it knows (e.g.
    its own ACES ODT), everything else lives on the project.
    """
    uses_custom = (
        timeline is not None
        and timeline.GetSetting("useCustomSettings") == "1"
    )
    if uses_custom:
        timeline_settings = timeline.GetSetting() or {}
        if key in timeline_settings:
            return timeline, f"timeline '{timeline.GetName()}'"
    return project, "project"


class _SettingsSwap:
    """Set project/timeline settings and remember how to put them back."""

    def __init__(self, timeline, project):
        self.timeline = timeline
        self.project = project
        self.restore = []

    def get(self, key: str):
        owner, _ = _settings_owner(self.timeline, self.project, key)
        return owner.GetSetting(key)

    def set(self, key: str, value) -> bool:
        """Set one setting, True when it has the value now."""
        owner, label = _settings_owner(self.timeline, self.project, key)
        previous = owner.GetSetting(key)
        if _as_setting(previous) == _as_setting(value):
            log.info(f"{label} setting '{key}' already {value!r}.")
            return True
        if not owner.SetSetting(key, _as_setting(value)):
            return False
        self.restore.append((owner, label, key, previous))
        log.info(
            f"{label} setting override: {key} = {value!r}"
            f" (was {previous!r})"
        )
        return True

    def set_first(self, key: str, values) -> None:
        """Set the first of *values* Resolve takes, fail when none."""
        if any(self.set(key, value) for value in values):
            return
        raise RenderOverrideError(
            "DaVinci Resolve {} refused '{}' = {} on the {}.".format(
                _resolve_version(),
                key,
                " / ".join(repr(value) for value in values),
                _settings_owner(self.timeline, self.project, key)[1],
            )
        )

    def put_back(self) -> None:
        for owner, label, key, previous in reversed(self.restore):
            if owner.SetSetting(key, _as_setting(previous)):
                log.info(f"Restored {label} setting {key} = {previous!r}")
            else:
                log.error(
                    f"Failed to restore {label} setting {key} to"
                    f" {previous!r}, please reset it manually."
                )
        self.restore = []


def _set_color_output(swap: _SettingsSwap, color_output: str) -> None:
    """Switch the output colour of the project/timeline to *color_output*.

    The output transform depends on the colour science: the ACES Output
    Transform for ACES, the output colour space (and gamma) for DaVinci
    YRGB Color Managed. Plain DaVinci YRGB has no output transform: the
    file is what the grade outputs, only the tags of the render say which
    output it is.

    Raises:
        RenderOverrideError: Resolve refused the output, or the project
            uses automatic colour management: turning it off for the
            render brings back the manual colour spaces, which change the
            look, not only the output.
    """
    spec = COLOR_OUTPUTS[color_output]
    mode = swap.get("colorScienceMode")
    if mode in _ACES_MODES:
        swap.set_first("colorAcesODT", spec["aces_odt"])
        return
    if mode not in _MANAGED_MODES:
        log.warning(
            f"Colour science '{mode}' has no output transform, the render"
            f" is only tagged as '{color_output}': the grade must output"
            " it."
        )
        return
    if swap.get("isAutoColorManage") == "1":
        raise RenderOverrideError(
            f"Colour Output '{color_output}' cannot switch the output of"
            " a project with automatic colour management. Please turn"
            " 'Automatic color management' off in Project Settings > Color"
            " Management, or set Colour Output to 'Same as project output'."
        )
    if swap.get("separateColorSpaceAndGamma") == "1":
        color_space, gamma = spec["output_separate"]
        swap.set_first("colorSpaceOutput", (color_space,))
        swap.set_first("colorSpaceOutputGamma", (gamma,))
    else:
        swap.set_first("colorSpaceOutput", (spec["output"],))


@contextlib.contextmanager
def maintain_settings(
    timeline,
    overrides: dict | None = None,
    color_output: str | None = None,
):
    """Temporarily override project/timeline settings while rendering.

    Each key is set where it is effective: on the timeline when it uses
    custom settings and has the key, otherwise on the project. Previous
    values are restored on the same object on exit, also when rendering
    fails, so the grading setup is never left changed.

    Args:
        timeline: Timeline being rendered, None for project only.
        overrides (dict | None): Setting name -> value, the JSON of a
            custom preset. Applied after *color_output*, so they win. A
            key Resolve refuses is skipped with a warning. Values are sent
            as strings, Resolve settings are string based.
        color_output (str | None): A key of ``COLOR_OUTPUTS`` to switch
            the output transform to; 'preset', 'project' or None keep it.

    Raises:
        RenderOverrideError: Resolve refused the output transform of
            *color_output*, or cannot switch it (automatic colour
            management).
    """
    swap = _SettingsSwap(timeline, get_current_resolve_project())
    try:
        if color_output in COLOR_OUTPUTS:
            _set_color_output(swap, color_output)
        for key, value in (overrides or {}).items():
            if not swap.set(key, value):
                log.warning(
                    f"Setting override '{key}' = {value!r} was refused by"
                    " Resolve (unknown key or invalid value), skipped."
                )
        yield
    finally:
        swap.put_back()


def add_timeline_to_render(
    bmr_project,
    target_render_directory,
    render_settings: dict | None = None,
):
    base_settings = {
        "SelectAllFrames": 1,
        "TargetDir": target_render_directory.as_posix(),
    }
    log.info(f"Render settings: {pformat(base_settings)}")

    bmr_project.SetRenderSettings(base_settings)
    apply_render_settings(bmr_project, render_settings)
    return bmr_project.AddRenderJob()


def _render_timelines(
    timelines,
    target_render_directory,
    render_settings: dict | None = None,
):
    """Render timelines to target directory

    Args:
        timelines (list[resolve.Timeline]): List of Timeline objects
        target_render_directory (Path): Path to target render directory
        render_settings (dict | None): Extra render settings.

    Returns:
        bool: True if all renders are successful, False otherwise
    """
    bmr_project = get_current_resolve_project()
    failed_timelines = []
    for timeline_to_render in timelines:
        with maintain_current_timeline(timeline_to_render):
            job_id = add_timeline_to_render(
                bmr_project,
                target_render_directory,
                render_settings,
            )
        if job_id:
            # adding job id into list of processing
            # jobs in module constant list
            _PROCESSING_JOBS.append(job_id)
            log.info(f"Created render Job ID: {job_id}")
        else:
            failed_timelines.append(timeline_to_render.GetName())
    if len(failed_timelines) != len(timelines):
        bmr_project.StartRendering(_PROCESSING_JOBS, isInteractiveMode=False)
        wait_for_rendering_completion()
        delete_all_processed_jobs()
    if failed_timelines:
        log.error(f"Failed to render timelines: {failed_timelines}")
        return False
    log.info("Rendering is completed.")
    return True


def render_all_timelines(target_render_directory):
    """Render all of the timelines of current project.

    Args:
        target_render_directory (Path): Path to target render directory

    Returns:
        bool: True if all renders are successful, False otherwise
    """
    bmr_project = get_current_resolve_project()
    with maintain_page_by_name("Deliver"):
        timelineCount = bmr_project.GetTimelineCount()
        all_timelines = [
            bmr_project.GetTimelineByIndex(index + 1)
            for index in range(0, int(timelineCount))
        ]
        return _render_timelines(all_timelines, target_render_directory)


def render_single_timeline(
    timeline,
    target_render_directory,
    render_settings: dict | None = None,
):
    """Render single timeline

    Process is taking a defined timeline and render it to temporary
    intermediate file which will be lately used by Extract Review plugin
    for conversion to review file.

    Args:
        timeline (resolve.Timeline): Timeline object
        target_render_directory (Path): Path to target render directory
        render_settings (dict | None): Extra render settings.

    Returns:
        bool: True if rendering is successful, False otherwise
    """
    return _render_timelines(
        [timeline], target_render_directory, render_settings)


def is_rendering_in_progress():
    """Check if rendering is in progress"""
    bmr_project = get_current_resolve_project()
    if not bmr_project:
        return False

    return bmr_project.IsRenderingInProgress()


def wait_for_rendering_completion():
    """Wait for rendering completion"""
    while is_rendering_in_progress():
        time.sleep(_SLEEP_TIME)
    return


def apply_drx_to_all_timeline_items(timeline, path, grade_mode=0):
    trackCount = timeline.GetTrackCount("video")

    clips = {}
    for index in range(1, int(trackCount) + 1):
        clips.update(timeline.GetItemsInTrack("video", index))
    return timeline.ApplyGradeFromDRX(path, int(grade_mode), clips)


def apply_drx_to_all_timelines(path, grade_mode=0):
    bmr_project = get_current_resolve_project()
    if not bmr_project:
        return False
    timelineCount = bmr_project.GetTimelineCount()

    for index in range(0, int(timelineCount)):
        timeline = bmr_project.GetTimelineByIndex(index + 1)
        bmr_project.SetCurrentTimeline(timeline)
        if not apply_drx_to_all_timeline_items(timeline, path, grade_mode):
            return False
    return True


def delete_all_processed_jobs():
    """Delete all processed jobs"""
    bmr_project = get_current_resolve_project()
    if not _PROCESSING_JOBS:
        return

    for job_id in _PROCESSING_JOBS:
        bmr_project.DeleteRenderJob(job_id)

    _PROCESSING_JOBS.clear()


@contextlib.contextmanager
def _solo_video_track(timeline_item):
    """Disable all video tracks except the one containing *timeline_item*.

    Saves the enabled state of every video track on the current timeline,
    disables all tracks that are not the clip's own track, ensures the
    clip's track is enabled, then restores every track to its original
    state on exit.  This prevents neighbouring clips on other tracks from
    being baked into a single-clip render job.

    If the timeline item does not live on a video track the context
    manager is a no-op.

    Args:
        timeline_item: A Resolve ``TimelineItem`` whose track should be
            the only active video track during the context.
    """
    bmr_project = get_current_resolve_project()
    timeline = bmr_project.GetCurrentTimeline()

    track_type, item_track_index = timeline_item.GetTrackTypeAndIndex()

    if track_type != "video":
        yield
        return

    track_count = int(timeline.GetTrackCount(track_type))
    original_states = {
        i: timeline.GetIsTrackEnabled(track_type, i)
        for i in range(1, track_count + 1)
    }

    with maintain_page_by_name("Edit"):
        # Disable every enabled video track that is not the clip's track.
        for i, enabled in original_states.items():
            if i != item_track_index and enabled:
                timeline.SetTrackEnable(track_type, i, False)

        # Guarantee the clip's own track is enabled.
        if not original_states.get(item_track_index):
            timeline.SetTrackEnable(track_type, item_track_index, True)

    try:
        yield
    finally:
        with maintain_page_by_name("Edit"):
            for i, was_enabled in original_states.items():
                if timeline.GetIsTrackEnabled(track_type, i) != was_enabled:
                    timeline.SetTrackEnable(track_type, i, was_enabled)


def render_clip_to_intermediate_file(
    timeline_item: resolve.TimelineItem,
    target_render_directory: Path,
    render_settings: dict | None = None,
) -> Path | list[Path]:
    """Render a single TimelineItem's range on the currently active timeline.

    Uses the render settings already configured on the project (format, codec,
    preset). Caller is responsible for setting those up before calling this
    function (e.g. via ``set_render_preset_from_file`` and
    ``set_format_and_codec``).

    Args:
        timeline_item: A Resolve ``TimelineItem`` object from the active timeline.
        target_render_directory (Path): Directory where rendered files are written.
        render_settings (dict | None): Extra render settings applied after
            the clip range settings, e.g. ``{"DataBurnIn": "None"}``.

    Returns:
        Path: Single file path for container formats (QuickTime, MXF, …).
        list[Path]: Sorted list of frame paths for image sequences (EXR, DPX, …).

    Raises:
        RuntimeError: If the render job cannot be created, started, or completes
            with a non-"Complete" status, or if no output files are found.
    """
    bmr_project = get_current_resolve_project()
    media_pool_item = timeline_item.GetMediaPoolItem()

    clip_settings = {
        "SelectAllFrames": False,
        "MarkIn":    timeline_item.GetStart(),
        "MarkOut":   timeline_item.GetEnd() - 1,
        "TargetDir": target_render_directory.as_posix(),
        "CustomName": timeline_item.GetName(),
        "FrameRate": float(media_pool_item.GetClipProperty("FPS")),
    }
    log.info(f"Clip render settings: {pformat(clip_settings)}")

    if not bmr_project.SetRenderSettings(clip_settings):
        raise RuntimeError("SetRenderSettings failed for clip render.")
    apply_render_settings(bmr_project, render_settings)

    with _solo_video_track(timeline_item):
        job_id = bmr_project.AddRenderJob()
        if not job_id:
            raise RuntimeError("AddRenderJob failed for clip render.")

        log.info(f"Clip render job created: {job_id}")
        try:
            if not bmr_project.StartRendering([job_id], isInteractiveMode=False):
                raise RuntimeError(f"StartRendering failed for job '{job_id}'.")
            wait_for_rendering_completion()

            status = bmr_project.GetRenderJobStatus(job_id)
            if status.get("JobStatus") != "Complete":
                raise RuntimeError(
                    f"Clip render job '{job_id}' did not complete: {status}"
                )
        finally:
            log.info(f"Deleting clip render job: {job_id}")
            bmr_project.DeleteRenderJob(job_id)

    rendered = _collect_rendered_files(target_render_directory)
    if not rendered:
        msg = f"No rendered files found in '{target_render_directory}'."
        raise RuntimeError(msg)

    if rendered[0].suffix.lstrip(".").lower() in _IMAGE_SEQUENCE_EXTS:
        log.info("Clip rendered as image sequence: %d frames", len(rendered))
        return rendered  # list[Path]

    log.info("Clip rendered as single file: %s", rendered[0])
    return rendered[0]  # Path



def set_render_preset_from_file(preset_file_path):
    from . import bmdvr

    bmr_project = get_current_resolve_project()
    preset_path = Path(preset_file_path)

    # make sure the file exists
    if not preset_path.exists():
        log.error(f"File not found: {preset_file_path}")
        return

    # get only the file name without extension
    preset_name = preset_path.stem

    # check if the render preset already exists
    if bmr_project.LoadRenderPreset(preset_name):
        delete_preset = bmr_project.DeleteRenderPreset(preset_name)
        log.info(f"Deleted already existing preset: {delete_preset}")

    log.info(
        "Render preset does not exists. "
        f"Creating new render preset: '{preset_name}'"
    )
    return bmdvr.ImportRenderPreset(preset_path.as_posix())



def set_format_and_codec(render_format, render_codec):
    bmr_project = get_current_resolve_project()

    available_render_formats = bmr_project.GetRenderFormats()
    log.debug(f"Available formats: {pformat(available_render_formats)}")

    # get render format value from key
    render_format_val = available_render_formats.get(render_format)
    if not render_format_val:
        log.error(f"Invalid render format: '{render_format}'")
        return False

    available_render_codecs = bmr_project.GetRenderCodecs(render_format_val)
    log.debug(
        f"Available codecs for format '{render_format_val}': "
        f"{pformat(available_render_codecs)}"
    )

    # get render codec value from key
    render_codec_val = available_render_codecs.get(render_codec)
    if not render_codec_val:
        log.error(f"Invalid render codec: '{render_codec}'")
        return False

    if not bmr_project.SetCurrentRenderFormatAndCodec(
        render_format_val, render_codec_val
    ):
        log.error(
            f"Failed to set render format '{render_format}' "
            f"and codec '{render_codec}'"
        )
        return False

    return render_format_val


def render_timeline_intermediate_file(
    timeline: resolve.Timeline,
    target_render_directory: Path,
    preset_path: Path,
    file_format: str,
    codec: str,
    render_settings: dict | None = None,
) -> Path | list[Path]:
    """Render *timeline* to an intermediate file in *target_render_directory*.

    Args:
        timeline: Active Resolve Timeline object.
        target_render_directory (Path): Staging directory for the output.
        preset_path (Path): Path to the render preset XML file.
        file_format (str): Resolve format name (e.g. ``"QuickTime"``).
        codec (str): Resolve codec name (e.g. ``"H.264"``).
        render_settings (dict | None): Extra render settings applied after
            the preset was loaded.

    Returns:
        Path: Path to the rendered file.
        list[Path]: List of paths to the rendered files.

    Raises:
        RuntimeError: If the render preset cannot be loaded, the format and codec
            cannot be set, or the timeline cannot be rendered.
    """
    log.info(f"Rendering timeline to '{target_render_directory}'")

    with maintain_page_by_name("Deliver"):
        if not set_render_preset_from_file(preset_path.as_posix()):
            raise RuntimeError("Unable to load render preset.")

        format_extension = set_format_and_codec(file_format, codec)
        if not format_extension:
            raise RuntimeError("Unable to set render format and codec.")

        if not render_single_timeline(
            timeline, target_render_directory, render_settings
        ):
            raise RuntimeError("Unable to render timeline.")

    rendered_files = _collect_rendered_files(
        target_render_directory, f"*.{format_extension}"
    )
    if not rendered_files:
        msg = (
            f"No rendered files with extension '{format_extension}' found "
            f"in '{target_render_directory}'."
        )
        raise RuntimeError(msg)

    if len(rendered_files) > 1:
        return rendered_files

    return rendered_files[0]


def _extract_prolog(text: str) -> str:
    """Return the XML prolog — everything before the root element.

    Consumed tokens: whitespace, ``<?...?>`` processing instructions (including
    the XML declaration), and ``<!--...-->`` comments.  Stops at the first
    character that could start a real element tag.

    Python's :mod:`xml.etree.ElementTree` silently drops prolog-level comments
    when parsing.  Extracting the prolog as raw text lets ``modify_preset_file``
    re-attach it to the written output so nothing is lost.
    """
    pos = 0
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
        elif text[pos:pos + 2] == "<?":
            end = text.find("?>", pos)
            pos = end + 2
        elif text[pos:pos + 4] == "<!--":
            end = text.find("-->", pos)
            pos = end + 3
        else:
            break
    return text[:pos]


def modify_preset_file(
    xml_path: Path,
    staging_dir: Path,
    data: dict,
) -> Path:
    """Copy *xml_path* to *staging_dir* and apply *data* overrides.

    Each key in *data* is either a bare element tag name (e.g.
    ``"NumFramesOfHandles"``) or a slash-separated path expression (e.g.
    ``"Parent/Child"``).

    * **Bare name** – every matching element in the document is updated.
    * **Path** – the leaf element at the given path is updated; if absent
      it is created as the first child of its parent element.

    Args:
        xml_path (Path): Source XML preset file.
        staging_dir (Path): Directory where the modified copy is written.
        data (dict): Mapping of XML tag / path → new text value.

    Returns:
        Path: Path to the modified copy of the preset in *staging_dir*.

    Raises:
        AttributeError: Logged as a warning when a bare tag is not found.
    """
    temp_path = staging_dir / xml_path.name

    # Read raw text upfront so we can extract the prolog (XML declaration +
    # any prolog-level comments).  Python's ElementTree parser drops prolog
    # comments silently; we preserve them by re-attaching the prolog to the
    # written output.
    raw_text = xml_path.read_text(encoding="utf-8")
    prolog = _extract_prolog(raw_text)

    # insert_comments=True preserves comments that live *inside* elements.
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    tree = ET.parse(xml_path, parser=parser)

    for key, value in data.items():
        log.debug(f"Setting {key} to {value}")
        try:
            if "/" in key:
                # Normalise to a descendant XPath expression.
                xpath = key if key.startswith("./") else f".//{key}"

                *parent_parts, leaf = xpath.split("/")
                parent_path = "/".join(parent_parts)

                parent = tree.find(parent_path)
                element = parent.find(leaf)
                if element is None:
                    _append_element(parent, leaf, value)
                else:
                    log.debug(f"Setting string 1 {key} to {value}")
                    element.text = str(value)
            else:
                elements = tree.findall(f".//{key}")
                if not elements:
                    raise AttributeError(key)
                for element in elements:
                    log.debug(f"Setting string 2 {key} to {value}")
                    element.text = str(value)
        except AttributeError:
            log.warning(f"Cannot set '{key}': tag not found. Skipping.")

    # Write the modified element tree as unicode text (no xml_declaration —
    # the original prolog, which already contains the declaration and any
    # prolog-level comments, is prepended directly).
    buf = io.StringIO()
    tree.write(buf, encoding="unicode", xml_declaration=False)
    temp_path.write_text(prolog + buf.getvalue(), encoding="utf-8")

    return temp_path


def _append_element(parent: ET.Element, tag: str, value) -> None:
    """Insert a new *tag* element with *value* as the first child of *parent*."""
    element = ET.Element(tag)
    element.text = str(value)
    parent.insert(0, element)
    log.debug(f"Appended new XML element <{tag}> = {value!r}")
