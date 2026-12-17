"""Render overrides of 'Extract Product Resources' (#164, adopts #161).

The timeline renders through the bundled QuickTime H.264 preset, the way
the editorial package does, and 'ffprobe' reads the colour tags Resolve
wrote. The project is ACEScct with the output transform 'sRGB Piecewise':
the preset tags such a render as Rec.709, which is the reported problem.
Every override must leave the project and timeline settings as they were.
"""
import importlib.util
import json
import os
import shutil
import subprocess

import pytest

ADDON_CLIENT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "client",
    "ayon_resolve",
)
TIMELINE_PRESET = os.path.join(
    ADDON_CLIENT, "presets", "render", "timeline", "QuickTime_H264.xml"
)
EXTRACT_PLUGIN = os.path.join(
    ADDON_CLIENT, "plugins", "publish", "extract_product_resources.py"
)
CLIP_PRESET = os.path.join(
    ADDON_CLIENT, "presets", "render", "clip", "EXR_RGB_half_(DWAA).xml"
)
PROJECT_ODT = "sRGB Piecewise"

# What Resolve 21.2 writes for each colour output in a QuickTime H.264:
# (primaries, transfer); None is a transfer without a code (Gamma 2.4).
EXPECTED_TAGS = {
    "rec709_gamma24": ("bt709", None),
    "srgb": ("bt709", "iec61966-2-1"),
    "p3d65_gamma26": ("smpte432", "smpte428"),
    "rec2020_gamma24": ("bt2020", None),
    "acescg": (None, "linear"),
}

pytestmark = pytest.mark.skipif(
    shutil.which("ffprobe") is None, reason="needs ffprobe on PATH"
)


@pytest.fixture
def rendering():
    from ayon_resolve.api import rendering

    return rendering


@pytest.fixture
def aces_timeline(resolve_project, timeline):
    """An ACEScct project with the output 'sRGB Piecewise', one clip."""
    assert resolve_project.SetSetting("colorScienceMode", "acescct")
    assert resolve_project.SetSetting("colorAcesODT", PROJECT_ODT)
    timeline.add_clips(["clip.mov"])
    return resolve_project.GetCurrentTimeline()


def _probe(path):
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=color_primaries,color_transfer",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(result.stdout)["streams"][0]
    return stream.get("color_primaries"), stream.get("color_transfer")


def _render(rendering, timeline, target_dir, render_settings=None):
    from pathlib import Path

    rendered = rendering.render_timeline_intermediate_file(
        timeline,
        Path(target_dir),
        Path(TIMELINE_PRESET),
        "QuickTime",
        "H.264",
        render_settings,
    )
    return rendered[0] if isinstance(rendered, list) else rendered


def test_preset_tags_do_not_follow_the_output(
    rendering, aces_timeline, tmp_path
):
    """The reported problem: sRGB pixels, tagged as Rec.709."""
    rendered = _render(rendering, aces_timeline, tmp_path)
    assert _probe(rendered) == ("bt709", "bt709")


def test_same_as_project_tags_follow_the_output(
    rendering, aces_timeline, tmp_path
):
    rendered = _render(
        rendering,
        aces_timeline,
        tmp_path,
        rendering.get_render_overrides("project"),
    )
    assert _probe(rendered) == ("bt709", "iec61966-2-1")


@pytest.mark.parametrize("color_output", sorted(EXPECTED_TAGS))
def test_color_output_renders_and_restores(
    rendering, resolve_project, aces_timeline, tmp_path, color_output
):
    with rendering.maintain_settings(aces_timeline, None, color_output):
        assert resolve_project.GetSetting("colorAcesODT") in (
            rendering.COLOR_OUTPUTS[color_output]["aces_odt"]
        )
        rendered = _render(
            rendering,
            aces_timeline,
            tmp_path,
            rendering.get_render_overrides(color_output),
        )
    assert _probe(rendered) == EXPECTED_TAGS[color_output]
    assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT


def test_timeline_with_custom_settings_owns_the_override(
    rendering, resolve_project, aces_timeline
):
    assert aces_timeline.SetSetting("useCustomSettings", "1")
    assert aces_timeline.SetSetting("colorAcesODT", "P3-D65")

    with rendering.maintain_settings(aces_timeline, None, "rec709_gamma24"):
        assert aces_timeline.GetSetting("colorAcesODT") == "Rec.709 BT.1886"
        assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT

    assert aces_timeline.GetSetting("colorAcesODT") == "P3-D65"


def test_davinci_color_managed_output_is_switched_and_restored(
    rendering, resolve_project, timeline
):
    timeline.add_clips(["clip.mov"])
    current = resolve_project.GetCurrentTimeline()
    assert resolve_project.SetSetting(
        "colorScienceMode", "davinciYRGBColorManagedv2"
    )
    assert resolve_project.SetSetting("isAutoColorManage", "0")
    assert resolve_project.SetSetting("separateColorSpaceAndGamma", "1")
    assert resolve_project.SetSetting("colorSpaceOutput", "Rec.709")
    assert resolve_project.SetSetting("colorSpaceOutputGamma", "Gamma 2.4")

    with rendering.maintain_settings(current, None, "srgb"):
        assert resolve_project.GetSetting("colorSpaceOutputGamma") == "sRGB"

    assert resolve_project.GetSetting("colorSpaceOutput") == "Rec.709"
    assert resolve_project.GetSetting("colorSpaceOutputGamma") == "Gamma 2.4"


def test_settings_are_restored_when_the_render_fails(
    rendering, resolve_project, aces_timeline
):
    with pytest.raises(RuntimeError, match="render failed"):
        with rendering.maintain_settings(
            aces_timeline, {"colorAcesODT": "ACEScg - CSC"}, "srgb"
        ):
            # the JSON of a custom preset is applied last, so it wins
            assert (
                resolve_project.GetSetting("colorAcesODT") == "ACEScg - CSC"
            )
            raise RuntimeError("render failed")

    assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT


def test_refused_json_override_is_skipped(
    rendering, resolve_project, aces_timeline
):
    with rendering.maintain_settings(
        aces_timeline, {"colorAcesODT": "no such transform"}
    ):
        assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT


def test_refused_render_setting_stops_the_render(
    rendering, resolve_project, aces_timeline
):
    with pytest.raises(RuntimeError, match="GammaTag"):
        rendering.apply_render_settings(
            resolve_project, {"GammaTag": "no such gamma"}
        )


def test_data_burn_in_can_be_disabled(rendering, aces_timeline, tmp_path):
    rendered = _render(
        rendering,
        aces_timeline,
        tmp_path,
        rendering.get_render_overrides(None, disable_data_burn_in=True),
    )
    assert os.path.exists(rendered)


def test_exr_clip_takes_the_acescg_tags(
    rendering, resolve_project, aces_timeline, tmp_path
):
    """A plate renders EXR: the tags must be accepted there too."""
    from pathlib import Path

    from ayon_resolve.api.lib import maintain_page_by_name

    item = aces_timeline.GetItemListInTrack("video", 1)[0]
    with maintain_page_by_name("Deliver"):
        assert rendering.set_render_preset_from_file(CLIP_PRESET)
        assert rendering.set_format_and_codec("EXR", "RGB half (DWAA)")
        with rendering.maintain_settings(aces_timeline, None, "acescg"):
            rendered = rendering.render_clip_to_intermediate_file(
                item,
                Path(tmp_path),
                rendering.get_render_overrides("acescg"),
            )
    assert rendered
    assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT


def _output_def(preset_type, render_overrides=None, settings_overrides=""):
    preset = {"format": "QuickTime", "preset_path": "", "codec": "H.264"}
    output_defs = {
        "preset_type": preset_type,
        "builtin_preset": dict(preset),
        "custom_preset": dict(preset, settings_overrides=settings_overrides),
    }
    if render_overrides is not None:
        output_defs["render_overrides"] = render_overrides
    return {
        "output_defs": output_defs,
        "shared": {"repre_name": "h264", "tags": [], "custom_tags": []},
    }


@pytest.mark.parametrize(
    "preset_type, render_overrides, settings_overrides, expected",
    [
        # settings saved before the overrides existed render as before
        ("builtin_preset", None, "", ("preset", {}, {})),
        (
            "builtin_preset",
            {"color_output": "srgb", "disable_data_burn_in": True},
            # the JSON belongs to the custom preset only
            '{"colorAcesODT": "P3-D65"}',
            (
                "srgb",
                {
                    "ColorSpaceTag": "Rec.709",
                    "GammaTag": "sRGB",
                    "DataBurnIn": "None",
                },
                {},
            ),
        ),
        (
            "custom_preset",
            {"color_output": "project", "disable_data_burn_in": False},
            '{"colorAcesODT": "P3-D65"}',
            (
                "project",
                {
                    "ColorSpaceTag": "Same as Project",
                    "GammaTag": "Same as Project",
                },
                {"colorAcesODT": "P3-D65"},
            ),
        ),
    ],
)
def test_extractor_reads_the_overrides(
    resolve_session, preset_type, render_overrides, settings_overrides,
    expected,
):
    spec = importlib.util.spec_from_file_location(
        "_ayon_resolve_tests_extract_product_resources", EXTRACT_PLUGIN
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plugin = module.ExtractProductResources()

    normalized = plugin._normalize_preset(
        _output_def(preset_type, render_overrides, settings_overrides)
    )
    assert (
        normalized["color_output"],
        normalized["render_settings"],
        normalized["settings_overrides"],
    ) == expected
