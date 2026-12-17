"""Render overrides of 'Extract Product Resources' (#164, adopts #161).

The timeline renders through the bundled QuickTime H.264 preset, the way
the editorial package does, and 'ffprobe' reads the colour tags Resolve
wrote. The pixels of a render with an override are compared with a render
where the same output is set in the project by hand: they must be equal.
The project is ACEScct with the output transform 'sRGB Piecewise': the
preset tags such a render as Rec.709, which is the reported problem.
Every override must leave the project and timeline settings as they were.
"""
import hashlib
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

# project settings the tests change, put back after each test: the
# project is shared by the whole session
COLOR_KEYS = (
    "colorScienceMode",
    "colorAcesODT",
    "isAutoColorManage",
    "separateColorSpaceAndGamma",
    "colorSpaceOutput",
    "colorSpaceOutputGamma",
    "useColorSpaceAwareGradingTools",
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffprobe") is None or shutil.which("ffmpeg") is None,
    reason="needs ffprobe and ffmpeg on PATH",
)


@pytest.fixture(autouse=True)
def restore_color_settings(resolve_project):
    before = {key: resolve_project.GetSetting(key) for key in COLOR_KEYS}
    yield
    # colour science first, the keys of its mode exist only after it
    for key in COLOR_KEYS:
        if resolve_project.GetSetting(key) != before[key]:
            resolve_project.SetSetting(key, before[key])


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


def _exr_equal(first, second):
    """True when 'oiiotool --diff' finds the two images equal."""
    if shutil.which("oiiotool") is None:
        pytest.skip("needs oiiotool on PATH")
    result = subprocess.run(
        ["oiiotool", "--diff", str(first), str(second)],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _frame_hash(path):
    """Hash of the first frame decoded to RGB, to compare pixels."""
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "rgb48le", "-",
        ],
        capture_output=True,
        check=True,
    )
    return hashlib.sha1(result.stdout).hexdigest()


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
def test_color_output_pixels_match_the_output_set_by_hand(
    rendering, resolve_project, aces_timeline, tmp_path, color_output
):
    with rendering.maintain_settings(aces_timeline, None, color_output):
        override = _render(rendering, aces_timeline, tmp_path / "override")
        odt = resolve_project.GetSetting("colorAcesODT")
    assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT

    assert resolve_project.SetSetting("colorAcesODT", odt)
    by_hand = _render(rendering, aces_timeline, tmp_path / "by_hand")
    assert _frame_hash(override) == _frame_hash(by_hand)


def test_color_output_changes_the_pixels(
    rendering, aces_timeline, tmp_path
):
    project_output = _render(rendering, aces_timeline, tmp_path / "project")
    with rendering.maintain_settings(aces_timeline, None, "rec709_gamma24"):
        override = _render(rendering, aces_timeline, tmp_path / "override")
    assert _frame_hash(override) != _frame_hash(project_output)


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
    assert aces_timeline.SetSetting("useCustomSettings", "0")


def _managed_project(project, separate):
    assert project.SetSetting("colorScienceMode", "davinciYRGBColorManagedv2")
    assert project.SetSetting("isAutoColorManage", "0")
    assert project.SetSetting("separateColorSpaceAndGamma", separate)
    if separate == "1":
        assert project.SetSetting("colorSpaceOutput", "Rec.709")
        assert project.SetSetting("colorSpaceOutputGamma", "Gamma 2.4")
    else:
        assert project.SetSetting("colorSpaceOutput", "Rec.709 Gamma 2.4")


@pytest.mark.parametrize("separate", ["0", "1"])
@pytest.mark.parametrize("color_output", sorted(EXPECTED_TAGS))
def test_davinci_color_managed_takes_every_output(
    rendering, resolve_project, timeline, color_output, separate
):
    timeline.add_clips(["clip.mov"])
    current = resolve_project.GetCurrentTimeline()
    _managed_project(resolve_project, separate)
    before = (
        resolve_project.GetSetting("colorSpaceOutput"),
        resolve_project.GetSetting("colorSpaceOutputGamma"),
    )
    spec = rendering.COLOR_OUTPUTS[color_output]
    expected = (
        spec["output_separate"] if separate == "1"
        else (spec["output"], before[1])
    )

    with rendering.maintain_settings(current, None, color_output):
        assert (
            resolve_project.GetSetting("colorSpaceOutput"),
            resolve_project.GetSetting("colorSpaceOutputGamma"),
        ) == expected

    assert (
        resolve_project.GetSetting("colorSpaceOutput"),
        resolve_project.GetSetting("colorSpaceOutputGamma"),
    ) == before


def test_davinci_color_managed_pixels_match_the_output_set_by_hand(
    rendering, resolve_project, timeline, tmp_path
):
    timeline.add_clips(["clip.mov"])
    current = resolve_project.GetCurrentTimeline()
    _managed_project(resolve_project, "0")
    assert resolve_project.SetSetting("colorSpaceOutput", "Rec.709 Gamma 2.4")

    with rendering.maintain_settings(current, None, "srgb"):
        override = _render(rendering, current, tmp_path / "override")
    output = resolve_project.GetSetting("colorSpaceOutput")
    assert output == "Rec.709 Gamma 2.4"

    assert resolve_project.SetSetting("colorSpaceOutput", "sRGB")
    by_hand = _render(rendering, current, tmp_path / "by_hand")
    assert _frame_hash(override) == _frame_hash(by_hand)


def test_automatic_color_management_is_not_switched_off(
    rendering, resolve_project, timeline
):
    """Turning it off brings back the manual colour spaces: the look
    would change, not only the output."""
    timeline.add_clips(["clip.mov"])
    current = resolve_project.GetCurrentTimeline()
    assert resolve_project.SetSetting(
        "colorScienceMode", "davinciYRGBColorManagedv2"
    )
    assert resolve_project.SetSetting("isAutoColorManage", "1")

    with pytest.raises(
        rendering.RenderOverrideError, match="automatic colour management"
    ):
        with rendering.maintain_settings(current, None, "srgb"):
            pass
    assert resolve_project.GetSetting("isAutoColorManage") == "1"


def test_plain_davinci_yrgb_is_only_tagged(
    rendering, resolve_project, timeline, tmp_path
):
    timeline.add_clips(["clip.mov"])
    current = resolve_project.GetCurrentTimeline()
    assert resolve_project.SetSetting("colorScienceMode", "davinciYRGB")
    before = resolve_project.GetSetting()

    with rendering.maintain_settings(current, None, "srgb"):
        assert resolve_project.GetSetting() == before
        rendered = _render(
            rendering,
            current,
            tmp_path,
            rendering.get_render_overrides("srgb"),
        )
    assert _probe(rendered) == EXPECTED_TAGS["srgb"]


def test_json_values_are_sent_as_resolve_strings(
    rendering, resolve_project, aces_timeline
):
    assert resolve_project.SetSetting("useColorSpaceAwareGradingTools", "0")
    with rendering.maintain_settings(
        aces_timeline, {"useColorSpaceAwareGradingTools": True}
    ):
        assert (
            resolve_project.GetSetting("useColorSpaceAwareGradingTools")
            == "1"
        )
    assert resolve_project.GetSetting("useColorSpaceAwareGradingTools") == "0"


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
    with pytest.raises(rendering.RenderOverrideError, match="GammaTag"):
        rendering.apply_render_settings(
            resolve_project, {"GammaTag": "no such gamma"}
        )


def test_data_burn_in_override_is_accepted(
    rendering, aces_timeline, tmp_path
):
    """The key is taken and the render goes on; whether a burn-in was on
    is a project preset the API cannot set up."""
    rendered = _render(
        rendering,
        aces_timeline,
        tmp_path,
        rendering.get_render_overrides(None, disable_data_burn_in=True),
    )
    assert os.path.exists(rendered)


def test_exr_clip_pixels_match_the_output_set_by_hand(
    rendering, resolve_project, aces_timeline, tmp_path
):
    """A plate renders EXR. Resolve takes the tags there but writes no
    chromaticities, so the pixels are what counts."""
    from pathlib import Path

    from ayon_resolve.api.lib import maintain_page_by_name

    item = aces_timeline.GetItemListInTrack("video", 1)[0]

    def render(target_dir, render_settings=None):
        with maintain_page_by_name("Deliver"):
            assert rendering.set_render_preset_from_file(CLIP_PRESET)
            assert rendering.set_format_and_codec("EXR", "RGB half (DWAA)")
            rendered = rendering.render_clip_to_intermediate_file(
                item, Path(target_dir), render_settings
            )
        return rendered[0] if isinstance(rendered, list) else rendered

    with rendering.maintain_settings(aces_timeline, None, "acescg"):
        override = render(
            tmp_path / "override", rendering.get_render_overrides("acescg")
        )
    assert resolve_project.GetSetting("colorAcesODT") == PROJECT_ODT

    assert resolve_project.SetSetting("colorAcesODT", "ACEScg - CSC")
    by_hand = render(tmp_path / "by_hand")
    assert _exr_equal(override, by_hand)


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
