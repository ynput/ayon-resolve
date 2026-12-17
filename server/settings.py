import json

from pydantic import validator
from ayon_server.settings import (
    BaseSettingsModel,
    SettingsField,
    ensure_unique_names,
    task_types_enum
)

from .imageio import ResolveImageIOModel


def _intermediate_builtin_format_enum():
    return [
        {"value": "QuickTime", "label": "QuickTime"},
        {"value": "EXR", "label": "EXR"},
    ]

def _intermediate_custom_format_enum():
    return [
        {"value": "AVI", "label": "AVI"},
        {"value": "Cineon", "label": "Cineon"},
        {"value": "DCP", "label": "DCP"},
        {"value": "DPX", "label": "DPX"},
        {"value": "EXR", "label": "EXR"},
        {"value": "GIF", "label": "GIF"},
        {"value": "IMF", "label": "IMF"},
        {"value": "JPEG", "label": "JPEG"},
        {"value": "JPEG 2000", "label": "JPEG 2000"},
        {"value": "MJ2", "label": "MJ2"},
        {"value": "MKV", "label": "MKV"},
        {"value": "MP4", "label": "MP4"},
        {"value": "MXF OP-Atom", "label": "MXF OP-Atom"},
        {"value": "MXF OP1A", "label": "MXF OP1A"},
        {"value": "PNG", "label": "PNG"},
        {"value": "QuickTime", "label": "QuickTime"},
        {"value": "TIFF", "label": "TIFF"},
        {"value": "WebP", "label": "WebP"}
    ]


def _builtin_timeline_presets():
    return [
        {
            "label": "QuickTime H264",
            "value": "{ayon_render_presets}/timeline/QuickTime_H264.xml"
        },
        {
            "label": "QuickTime H265",
            "value": "{ayon_render_presets}/timeline/QuickTime_H265.xml"
        },
        {
            "label": "QuickTime Prores422Hq",
            "value": "{ayon_render_presets}/timeline/QuickTime_Prores422Hq.xml"
        },
        {
            "label": "QuickTime ProresLT",
            "value": "{ayon_render_presets}/timeline/QuickTime_ProresLT.xml"
        },
        {
            "label": "QuickTime ProresXQ",
            "value": "{ayon_render_presets}/timeline/QuickTime_ProresXQ.xml"
        },
    ]


def _builtin_plate_presets():
    return [
        {
            "label": "EXR RGB half (DWAA)",
            "value": "{ayon_render_presets}/clip/EXR_RGB_half_(DWAA).xml"
        },
        {
            "label": "EXR RGB float (ZIP)",
            "value": "{ayon_render_presets}/clip/EXR_RGB_float_(ZIP).xml"
        },
        {
            "label": "QuickTime H264",
            "value": "{ayon_render_presets}/timeline/QuickTime_H264.xml"
        },
    ]


def _preset_types_enum():
    return [
        {"value": "custom_preset", "label": "Custom"},
        {"value": "builtin_preset", "label": "Built-in"},
    ]


def _product_base_types_enum():
    return [
        {"value": "editorial_pkg", "label": "Editorial Package"},
        {"value": "plate", "label": "Plate Clip"},
    ]


class CreateShotClipModels(BaseSettingsModel):
    use_selection: bool = SettingsField(
        True,
        title="Use only clips with Chocolate clip color",
        description=(
            "Default state of the matching toggle in the publisher. "
            "When disabled, all clips on the current timeline are "
            "considered, whatever their clip color."
        ),
        section="Clip Selection"
    )
    hierarchy: str = SettingsField(
        "{folder}/{sequence}",
        title="Shot parent hierarchy",
        section="Shot Hierarchy And Rename Settings"
    )
    clipRename: bool = SettingsField(
        True,
        title="Rename clips"
    )
    clipName: str = SettingsField(
        "{track}{sequence}{shot}",
        title="Clip name template"
    )
    countFrom: int = SettingsField(
        10,
        title="Count sequence from"
    )
    countSteps: int = SettingsField(
        10,
        title="Stepping number"
    )

    folder: str = SettingsField(
        "shots",
        title="{folder}",
        section="Shot Template Keywords"
    )
    episode: str = SettingsField(
        "ep01",
        title="{episode}"
    )
    sequence: str = SettingsField(
        "sq01",
        title="{sequence}"
    )
    track: str = SettingsField(
        "{_track_}",
        title="{track}"
    )
    shot: str = SettingsField(
        "sh###",
        title="{shot}"
    )

    vSyncOn: bool = SettingsField(
        False,
        title="Enable Vertical Sync",
        section="Vertical Synchronization Of Attributes"
    )

    workfileFrameStart: int = SettingsField(
        1001,
        title="Workfile Start Frame",
        section="Shot Attributes"
    )
    handleStart: int = SettingsField(
        10,
        title="Handle start (head)"
    )
    handleEnd: int = SettingsField(
        10,
        title="Handle end (tail)"
    )
    plate_product_types: list[str] = SettingsField(
        default_factory=list,
        title="Plate Product types",
        description="Optional list of product types for plate products."
    )
    audio_product_types: list[str] = SettingsField(
        default_factory=list,
        title="Audio Product types",
        description="Optional list of product types for audio products."
    )


class BuiltinTimelineFormatModel(BaseSettingsModel):
    _layout = "expanded"
    format: str = SettingsField(
        "QuickTime",
        title="Format",
        enum_resolver=_intermediate_builtin_format_enum,
    )
    preset_path: str = SettingsField(
        "{ayon_render_presets}/timeline/QuickTime_H264.xml",
        title="Preset",
        enum_resolver=_builtin_timeline_presets,
    )
    codec: str = SettingsField(
        "H.264",
        title="Codec",
    )

class BuiltinPlateFormatModel(BaseSettingsModel):
    _layout = "expanded"
    format: str = SettingsField(
        "EXR",
        title="Format",
        enum_resolver=_intermediate_builtin_format_enum,
    )
    preset_path: str = SettingsField(
        "{ayon_render_presets}/clip/EXR_RGB_half_(DWAA).xml",
        title="Preset",
        enum_resolver=_builtin_plate_presets,
    )
    # todo: this needs to be a selection for the user
    codec: str = SettingsField(
        "RGB half (DWAA)",
        title="Codec",
    )

SETTINGS_OVERRIDES_DESCRIPTION = (
    "JSON object of project/timeline settings set only while rendering"
    " and restored afterwards, applied after 'Render Overrides' so they"
    " win, e.g. {\"colorAcesODT\": \"ACEScg - CSC\"}. A key is set on the"
    " rendered timeline when it uses custom settings and has that key,"
    " otherwise on the project. A key Resolve refuses is skipped with a"
    " warning. List the keys in the Resolve console with"
    " 'project.GetSetting()' or 'timeline.GetSetting()'."
)


def _validate_json_object(value: str) -> str:
    """Allow empty or a JSON object, fail on save otherwise."""
    if not value or not value.strip():
        return ""
    try:
        data = json.loads(value)
    except ValueError as exc:
        raise ValueError(f"Invalid JSON: {exc}")
    if not isinstance(data, dict):
        raise ValueError('Must be a JSON object like {"key": "value"}.')
    return value


def _color_output_enum():
    return [
        {"value": "preset", "label": "Keep render preset tags"},
        {"value": "project", "label": "Same as project output (tags only)"},
        {"value": "rec709_gamma24", "label": "Rec.709 Gamma 2.4 (BT.1886)"},
        {"value": "srgb", "label": "sRGB"},
        {"value": "p3d65_gamma26", "label": "P3-D65 Gamma 2.6"},
        {"value": "rec2020_gamma24", "label": "Rec.2020 Gamma 2.4"},
        {"value": "acescg", "label": "ACEScg (linear AP1)"},
    ]


class RenderOverridesModel(BaseSettingsModel):
    """Render options a render preset XML does not keep."""
    _layout = "expanded"
    color_output: str = SettingsField(
        "preset",
        title="Colour Output",
        enum_resolver=_color_output_enum,
        description=(
            "'Keep render preset tags' renders as before. 'Same as project"
            " output' keeps the project/timeline output and tags the file"
            " with it. Any other value switches the output transform only"
            " while rendering (ACES Output Transform, or the output colour"
            " space of DaVinci YRGB Color Managed, which needs automatic"
            " color management off) and tags the file with it; the grading"
            " setup is restored after. Plain DaVinci YRGB has no output"
            " transform: there the file is only tagged. Set 'Colorspace' in"
            " the shared attributes to the matching OCIO colorspace."
        ),
    )
    disable_data_burn_in: bool = SettingsField(
        False,
        title="Disable Data Burn-in",
        description=(
            "Render without the project's data burn-in."
            " Needs DaVinci Resolve 21.0.4 or newer."
        ),
    )


class CustomPresetModel(BaseSettingsModel):
    _layout = "expanded"
    format: str = SettingsField(
        "QuickTime",
        title="Format",
        enum_resolver=_intermediate_custom_format_enum,
    )
    preset_path: str = SettingsField(
        "",
        title="Preset Path",
        placeholder="shared storage path with `{root[work]}` token",
    )
    codec: str = SettingsField(
        "H.264",
        title="Codec",
    )
    settings_overrides: str = SettingsField(
        "",
        title="Project/Timeline Settings during Render (JSON)",
        description=SETTINGS_OVERRIDES_DESCRIPTION,
        widget="textarea",
    )

    @validator("settings_overrides")
    def validate_json_object(cls, value):
        return _validate_json_object(value)


class TimelineIntermediateFormatModel(BaseSettingsModel):
    _layout = "expanded"
    export_otio: bool = SettingsField(
        True,
        title="Export OTIO",
        description="When enabled AYON will export OTIO file"
        " along with intermediate file.",
        section="Timeline Options",
    )
    otio_rootless: bool = SettingsField(
        True,
        title="Use rootless OTIO paths",
        description="When enabled AYON will convert all paths"
        " in OTIO to be rootless.",
    )
    preset_type: str = SettingsField(
        "builtin_preset",
        title="Preset Type",
        enum_resolver=_preset_types_enum,
        conditional_enum=True,
        section="Preset Options",
    )
    builtin_preset: BuiltinTimelineFormatModel = SettingsField(
        default_factory=BuiltinTimelineFormatModel,
        title="Builtin Preset",
    )
    custom_preset: CustomPresetModel = SettingsField(
        default_factory=CustomPresetModel,
        title="Custom Preset",
    )
    render_overrides: RenderOverridesModel = SettingsField(
        default_factory=RenderOverridesModel,
        title="Render Overrides",
        section="Render Overrides",
    )

class PlateFormatModel(BaseSettingsModel):
    _layout = "expanded"
    preset_type: str = SettingsField(
        "builtin_preset",
        title="Preset Type",
        enum_resolver=_preset_types_enum,
        conditional_enum=True,
        section="Preset Options",
    )
    builtin_preset: BuiltinPlateFormatModel = SettingsField(
        default_factory=BuiltinPlateFormatModel,
        title="Builtin Preset",
    )
    custom_preset: CustomPresetModel = SettingsField(
        default_factory=CustomPresetModel,
        title="Custom Preset",
    )
    with_handles: bool = SettingsField(
        False,
        title="With Handles",
    )
    render_overrides: RenderOverridesModel = SettingsField(
        default_factory=RenderOverridesModel,
        title="Render Overrides",
        section="Render Overrides",
    )


class ProductTypeSharedModel(BaseSettingsModel):
    _layout = "expanded"
    repre_name: str = SettingsField(
        "",
        title="Name",
        section="Representation Attributes",
    )
    tags: list[str] = SettingsField(
        default_factory=list,
        title="Tags",
        description="Currently only partly supporting reviewable workflow.",
    )
    custom_tags: list[str] = SettingsField(
        default_factory=list,
        title="Custom Tags",
        description=(
            "Ideal for additional filtering under Extract Review plugin.")
    )
    colorspace: str = SettingsField(
        "",
        title="Colorspace",
        description="The colorspace to be added to colorspace metadata."
    )


class EditorialPKGModel(BaseSettingsModel):
    output_defs: TimelineIntermediateFormatModel = SettingsField(
        default_factory=TimelineIntermediateFormatModel,
    )
    shared: ProductTypeSharedModel = SettingsField(
        default_factory=ProductTypeSharedModel,
    )


class PlateModel(BaseSettingsModel):
    output_defs: PlateFormatModel = SettingsField(
        default_factory=PlateFormatModel,
        title="Plate Attributes",
    )
    shared: ProductTypeSharedModel = SettingsField(
        default_factory=ProductTypeSharedModel,
        title="Shared Attributes"
    )


class ProductResourcesPresetModel(BaseSettingsModel):
    """Product Resources Preset."""
    name: str = SettingsField(
        "",
        title="Profile Name",
        description=(
            "The name of the profile. If left empty, "
            "a default name based on selected product base type will be assigned on save. "
            "No further logic is connected to this."
        )
    )
    task_types: list[str] = SettingsField(
        default_factory=list,
        title="Task Types",
        enum_resolver=task_types_enum,
        section="Profile Filtering",
    )
    task_names: list[str] = SettingsField(
        default_factory=list,
        title="Task Names"
    )
    product_base_type: str = SettingsField(
        "editorial_pkg",
        title="Product Base Type",
        enum_resolver=_product_base_types_enum,
        conditional_enum=True
    )
    keep_original_representation: bool = SettingsField(
        False,
        title="Publish clip's original media",
        description=(
            "When enabled the timeline item's original media is published as "
            "additional representation next to the rendered outputs. "
            "Without a matching profile nothing is rendered and the original "
            "media is always published."
        )
    )

    # conditional properties based on product_base_type
    editorial_pkg: list[EditorialPKGModel] = SettingsField(
        default_factory=list,
        title="Output Definitions",
        description="Configures Resolve render settings for each representation to be exported."
    )
    plate: list[PlateModel] = SettingsField(
        default_factory=list,
        title="Output Definitions",
        description="Configures Resolve render settings for each representation to be exported."
    )

    @validator("editorial_pkg", "plate")
    def validate_unique_outputs(cls, value):
        # ensure_unique_names unfortunately is hardcoded to use `name` as field key
        names = []
        for val in value:
            if val.shared.repre_name in names:
                raise ValueError(f"Duplicate representation name: {val.shared.repre_name}")
            names.append(val.shared.repre_name)

        return value


class ExtractProductResourcesModel(BaseSettingsModel):
    """Extract Product Resources.
    """
    profiles: list[ProductResourcesPresetModel] = SettingsField(
        default_factory=list,
        title="Profiles",
        description=(
            "Additional product resources profiles to be used in product "
            "resource extraction."
        )
    )

    @validator("profiles")
    def validate_profile_names(cls, value):
        # Assign a default name to unnamed profiles using the first free
        # number for its product base type, e.g. 'Plate Profile #2'
        labels = {
            "plate": "Plate Profile",
            "editorial_pkg": "Editorial PKG Profile",
        }
        used_names = {profile.name for profile in value if profile.name}
        for profile in value:
            label = labels.get(profile.product_base_type)
            if profile.name or label is None:
                continue
            idx = 1
            while f"{label} #{idx}" in used_names:
                idx += 1
            profile.name = f"{label} #{idx}"
            used_names.add(profile.name)

        ensure_unique_names(value)
        return value


class CreateEditorialPackageModel(BaseSettingsModel):
    review: bool = SettingsField(
        True,
        title="Make intermediate media reviewable",
        description=(
            "Default state of the matching toggle when creating an "
            "Editorial Package in the publisher. Artists can still change "
            "it per instance."
        ),
    )
    clear_marks: bool = SettingsField(
        True,
        title="Clear Marks",
        description="Clears In/Out marks before rendering the timeline."
    )


class CreatorPluginsModel(BaseSettingsModel):
    CreateEditorialPackage: CreateEditorialPackageModel = SettingsField(
        default_factory=CreateEditorialPackageModel,
        title="Create Editorial Package"
    )
    CreateShotClip: CreateShotClipModels = SettingsField(
        default_factory=CreateShotClipModels,
        title="Create Shot Clip"
    )


class MetadataMappingModel(BaseSettingsModel):
    """Metadata mapping

    Representation document context data are used for formatting of
    anatomy tokens. Following are supported:
    - version
    - task
    - asset

    """
    name: str = SettingsField(
        "",
        title="Metadata property name"
    )
    value: str = SettingsField(
        "",
        title="Metadata value template"
    )


class LoadMediaModel(BaseSettingsModel):
    clip_color_last: str = SettingsField(
        "Olive",
        title="Clip color for last version"
    )
    clip_color_old: str = SettingsField(
        "Orange",
        title="Clip color for old version"
    )
    media_pool_bin_path: str = SettingsField(
        "Loader/{folder[path]}",
        title="Media Pool bin path template"
    )
    metadata: list[MetadataMappingModel] = SettingsField(
        default_factory=list,
        title="Metadata mapping",
        description=(
            "Set these media pool item metadata values on load and update. The"
            " keys must match the exact Resolve metadata names like"
            " 'Clip Name' or 'Shot'"
        )
    )

    @validator("metadata")
    def validate_unique_outputs(cls, value):
        ensure_unique_names(value)
        return value


class LoaderPluginsModel(BaseSettingsModel):
    LoadMedia: LoadMediaModel = SettingsField(
        default_factory=LoadMediaModel,
        title="Load Media"
    )

class PublishPluginModel(BaseSettingsModel):
    ExtractProductResources: ExtractProductResourcesModel = SettingsField(
        default_factory=ExtractProductResourcesModel,
        title="Extract Product Resources"
    )


class ProjectDatabaseOverrideModel(BaseSettingsModel):
    enabled: bool = SettingsField(
        default=False,
    )
    db_type: str = SettingsField(
        "Disk",
        enum_resolver=lambda: ["Disk", "PostgreSQL"],
        title="Database Type"
    )
    db_name: str = SettingsField(
        default="Local Database",
        title="Database Name"
    )
    db_ip: str = SettingsField(
        default="",
        title="Database IP",
        description=(
            "IP address of the database server. Not used if db_type is 'Disk'."
        )
    )
    use_db_project_folder: bool = SettingsField(
        default=False,
        title="Use Project Folders in Database",
        description=(
            "Enable to store workfiles in database folders named after the project."
        )
    )


class ResolveSettings(BaseSettingsModel):
    check_compatible_version_on_start: bool = SettingsField(
        True,
        title="Check Resolve license version compatibility on start",
        description=(
            "Resolve 21 dropped the external python support in the free version. "
            "This validates you are running Studio licensed build when using Resolve 21+."
        )
    )
    launch_ayon_menu_on_start: bool = SettingsField(
        False, title="Launch AYON menu on start of Resolve"
    )
    report_fps_resolution: bool = SettingsField(
        False, title="Set FPS and Resolution from current task"
    )
    rename_db_project_on_increment: bool = SettingsField(
        True,
        title="Rename project to match AYON project",
        description=(
            "If enabled, the currently loaded project will be renamed "
            "to match the AYON project name to be incremented to. "
            "If disabled, the currently loaded project will be "
            "exported as the new project and the old project will be imported "
            "to ensure AYON workfiles and Resolve's DB projects are in sync."
        )
    )
    project_db: ProjectDatabaseOverrideModel = SettingsField(
        default_factory=ProjectDatabaseOverrideModel,
        title="Project Database Override"
    )
    imageio: ResolveImageIOModel = SettingsField(
        default_factory=ResolveImageIOModel,
        title="Color Management (ImageIO)"
    )
    create: CreatorPluginsModel = SettingsField(
        default_factory=CreatorPluginsModel,
        title="Creator plugins",
    )
    load: LoaderPluginsModel = SettingsField(
        default_factory=LoaderPluginsModel,
        title="Loader plugins",
    )
    publish: PublishPluginModel = SettingsField(
        default_factory=PublishPluginModel,
        title="Publish plugins",
    )


DEFAULT_VALUES = {
    "check_compatible_version_on_start": True,
    "launch_ayon_menu_on_start": False,
    "report_fps_resolution": False,
    "rename_db_project_on_increment": True,
    "create": {
        "CreateEditorialPackage": {
            "review": True,
            "clear_marks": True
        },
        "CreateShotClip": {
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
            "handleEnd": 10
        }
    },
    "load": {
        "LoadMedia": {
            "clip_color_last": "Olive",
            "clip_color_old": "Orange",
            "media_pool_bin_path": (
                "Loader/{folder[path]}"
            ),
            "metadata": [
                {
                    "name": "Comments",
                    "value": "{version[attrib][comment]}"
                },
                {
                    "name": "Shot",
                    "value": "{folder[path]}"
                },
                {
                    "name": "Take",
                    "value": "{product[name]} {version[name]}"
                },
                {
                    "name": "Clip Name",
                    "value": (
                        "{folder[path]} {product[name]} "
                        "{version[name]} ({representation[name]})"
                    )
                }
            ]
        }
    },
    "publish": {
        "ExtractProductResources": {
            "profiles": [
                {
                    "name": "Plate Profile #1",
                    "task_types": [],
                    "task_names": [],
                    "product_base_type": "plate",
                    "editorial_pkg": [],
                    "plate": [
                        {
                            "output_defs": {
                                "preset_type": "builtin_preset",
                                "builtin_preset": {
                                    "format": "EXR",
                                    "preset_path": "{ayon_render_presets}/clip/EXR_RGB_half_(DWAA).xml",
                                    "codec": "RGB half (DWAA)",
                                },
                                "custom_preset": {
                                    "format": "QuickTime",
                                    "preset_path": "",
                                    "codec": "H.264",
                                },
                                "with_handles": True,
                            },
                            "shared": {
                                "repre_name": "exr",
                                "tags": [],
                                "custom_tags": [],
                                "colorspace": "",
                            },
                        }
                    ],
                },
                {
                    "name": "Editorial PKG Profile #1",
                    "task_types": [],
                    "task_names": [],
                    "product_base_type": "editorial_pkg",
                    "editorial_pkg": [
                        {
                            "output_defs": {
                                "export_otio": True,
                                "otio_rootless": True,
                                "preset_type": "builtin_preset",
                                "builtin_preset": {
                                    "format": "QuickTime",
                                    "preset_path": "{ayon_render_presets}/timeline/QuickTime_H264.xml",
                                    "codec": "H.264",
                                },
                                "custom_preset": {
                                    "format": "QuickTime",
                                    "preset_path": "",
                                    "codec": "H.264",
                                },
                            },
                            "shared": {
                                "repre_name": "mov",
                                "tags": ["passing"],
                                "custom_tags": [],
                                "colorspace": "",
                            },
                        }
                    ],
                    "plate": [],
                },
            ]
        }
    },
}
