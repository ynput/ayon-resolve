"""
Basic AYON integration
"""
import os
import json
import contextlib
from collections import OrderedDict
import sys
import uuid

from pyblish import api as pyblish
from qtpy import QtWidgets

from ayon_core.lib import Logger
from ayon_core.pipeline import (
    register_loader_plugin_path,
    register_creator_plugin_path,
    register_inventory_action_path,
    AYON_CONTAINER_ID,
)
from ayon_core.pipeline.context_tools import (
    get_current_task_entity,
    get_current_project_name
)
from ayon_core.settings import get_project_settings
from ayon_core.host import (
    HostBase,
    IWorkfileHost,
    ILoadHost,
    IPublishHost
)

from . import constants
from . import lib
from .utils import (
    get_resolve_module,
    set_resolve_module
)
from .workio import (
    open_file,
    save_file,
    file_extensions,
    has_unsaved_changes,
    current_file,
    handle_project_db_override,
)

log = Logger.get_logger(__name__)

HOST_DIR = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
PLUGINS_DIR = os.path.join(HOST_DIR, "plugins")
PUBLISH_PATH = os.path.join(PLUGINS_DIR, "publish")
LOAD_PATH = os.path.join(PLUGINS_DIR, "load")
CREATE_PATH = os.path.join(PLUGINS_DIR, "create")
INVENTORY_PATH = os.path.join(PLUGINS_DIR, "inventory")


class ResolveHost(HostBase, IWorkfileHost, ILoadHost, IPublishHost):
    name = "resolve"
    supports_new_workfile = True
    _app = None

    def install(self):
        """Install resolve-specific functionality of AYON.

        This is where you install menus and register families, data
        and loaders into resolve.

        It is called automatically when installing via `api.install(resolve)`.

        See the Maya equivalent for inspiration on how to implement this.

        """

        log.info("ayon_resolve installed")

        pyblish.register_host(self.name)
        pyblish.register_plugin_path(PUBLISH_PATH)
        print("Registering DaVinci Resolve plug-ins..")

        register_loader_plugin_path(LOAD_PATH)
        register_creator_plugin_path(CREATE_PATH)
        register_inventory_action_path(INVENTORY_PATH)

        # DaVinci Resolve version >= 20
        # Set api resolve modules from undocumented injected cached app.
        # https://forum.blackmagicdesign.com/viewtopic.php?f=21&t=113252
        try:
            bmdvf = self._app
            bmdvr = self._app.GetResolve()

            if not bmdvr:
                raise RuntimeError("Expecting valid Resolve module from app.")

            set_resolve_module(bmdvr, bmdvf)

        # If any issue, default to DaVinci Resolve Studio mechanism.
        except Exception as error:
            log.info(
                "Could not gather resolve apps from cached entry point %r. "
                "Default to DaVinci Resolve Studio specific logic.",
                error,
            )
            get_resolve_module()

        # register callback for switching publishable
        pyblish.register_callback("instanceToggled",
                                  on_pyblish_instance_toggled)


    def open_workfile(self, filepath):
        success = open_file(filepath)
        if success:
            self._show_ayon_settings_confirmation_windows()

        return success

    def save_workfile(self, filepath=None):
        self._show_ayon_settings_confirmation_windows()
        return save_file(filepath)

    def create_new_workfile(self, new_workfile_context):
        """Create a new Resolve project, exported on the first save.

        The project is named after the folder and task with a random suffix
        to be unique in the Project Manager folder. Saving it with the
        Workfiles tool renames and exports it to the workfile path.
        """
        settings = new_workfile_context.project_settings["resolve"]
        if settings["project_db"]["enabled"]:
            if not handle_project_db_override(
                new_workfile_context.project_name, settings["project_db"]
            ):
                raise RuntimeError(
                    "Failed to create Resolve project: invalid project "
                    "database override."
                )

        task_entity = new_workfile_context.task_entity
        resolve_project_name = "{}_{}_{}".format(
            new_workfile_context.folder_entity["name"],
            task_entity["name"],
            uuid.uuid4().hex[:8],
        )
        if not lib.get_project_manager().CreateProject(resolve_project_name):
            raise RuntimeError(
                f"Failed to create Resolve project '{resolve_project_name}'."
            )

        if not settings["report_fps_resolution"]:
            return

        for issue in (
            lib.set_project_fps(task_entity),
            lib.set_project_resolution(task_entity),
        ):
            if issue:
                log.warning(issue)

    def get_current_workfile(self):
        return current_file()

    def workfile_has_unsaved_changes(self):
        return has_unsaved_changes()

    def get_workfile_extensions(self):
        return file_extensions()

    def get_containers(self):
        return ls()

    def get_context_data(self):
        # TODO: implement to support persisting context attributes
        return {}

    def update_context_data(self, data, changes):
        # TODO: implement to support persisting context attributes
        pass

    @classmethod
    def set_resolve_modules_from_app(cls, app):
        """ Cache injected entry point "app" as class variable for re-use.
        """
        cls._app = app

    @staticmethod
    def _show_ayon_settings_confirmation_windows():
        """
        """
        settings = get_project_settings(
            get_current_project_name()
        )

        # Only display this confirmation window if relevant setting is enabled.
        if not settings["resolve"]["report_fps_resolution"]:
            return

        current_task = get_current_task_entity()
        mismatch_fps = lib.detect_project_fps_mismatch(current_task)
        mismatch_res = lib.detect_project_resolution_mismatch(current_task)

        if not mismatch_fps and not mismatch_res:
            log.info("Current resolve project matches task settings.")
            return

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
        if QtWidgets.QMessageBox.information(
            app.activeWindow(),
            "Report project settings from AYON task ?",
            (
                "Your project settings mismatch the current task context. "
                "Would you like to reset it to match the task attributes?\n"
            ) + "".join([f"\n - {info}" for info in [mismatch_fps, mismatch_res] if info]),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
        ) == QtWidgets.QMessageBox.Yes:

            issues_fps = lib.set_project_fps(current_task) or ""
            issues_resolution = lib.set_project_resolution(current_task) or ""
            if issues_fps or issues_resolution:
                QtWidgets.QMessageBox.warning(
                    app.activeWindow(),
                    "Cannot edit settings from AYON task.",
                    (
                        f"{issues_fps}\n{issues_resolution}\n\nMore information available at: "
                        "https://docs.ayon.dev/docs/addon_resolve_artist#report-fps-and-resolution-from-ayon-task"
                    )
                )


def containerise(timeline_item,
                 name,
                 namespace,
                 context,
                 loader=None,
                 data=None):
    """Bundle Resolve's object into an assembly and imprint it with metadata

    Containerization enables a tracking of version, author and origin
    for loaded assets.

    Arguments:
        timeline_item (resolve.TimelineItem): The object to containerise
        name (str): Name of resulting assembly
        namespace (str): Namespace under which to host container
        context (dict): Asset information
        loader (str, optional): Name of node used to produce this container.

    Returns:
        timeline_item (resolve.TimelineItem): containerized object

    """

    data_imprint = OrderedDict({
        "schema": "ayon:container-3.0",
        "id": AYON_CONTAINER_ID,
        "name": str(name),
        "namespace": str(namespace),
        "loader": str(loader),
        "representation": context["representation"]["id"],
    })

    if data:
        data_imprint.update(data)

    lib.set_timeline_item_ayon_tag(timeline_item, data_imprint)

    return timeline_item


def ls():
    """List available containers.

    This function is used by the Container Manager in Nuke. You'll
    need to implement a for-loop that then *yields* one Container at
    a time.

    See the `container.json` schema for details on how it should look.
    """

    # Media Pool instances from Load Media loader
    for clip in lib.iter_all_media_pool_clips():
        data = clip.GetMetadata(constants.AYON_TAG_NAME)
        if not data:
            continue

        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            log.warning(
                f"Failed to parse json data from media pool item: "
                f"{clip.GetName()}"
            )
            continue

        # treat data as container
        # There might be cases where clip's metadata are having additional
        # because it needs to store 'load' and 'publish' data. In that case
        # we need to get only 'load' data
        if data.get("load"):
            data = data["load"]

        # If not all required data, skip it
        required = ['schema', 'id', 'loader', 'representation']
        if not all(key in data for key in required):
            continue

        container = {key: data[key] for key in required}
        container["objectName"] = clip.GetName()  # Get path in folders
        container["namespace"] = clip.GetName()
        container["name"] = clip.GetUniqueId()
        container["_item"] = clip
        yield container

    # Timeline instances from Load Clip loader
    # get all track items from current timeline
    all_timeline_items = lib.get_current_timeline_items(filter=False)

    for timeline_item_data in all_timeline_items:
        timeline_item = timeline_item_data["clip"]["item"]
        container = parse_container(timeline_item)
        if container:
            yield container


def parse_container(timeline_item, validate=True):
    """Return container data from timeline_item's marker data.

    Args:
        timeline_item (resolve.TimelineItem): A containerized track item.
        validate (bool)[optional]: Not used. Kept for backwards
            compatibility.

    Returns:
        dict: The container schema data for input containerized track item.

    """
    # convert tag metadata to normal keys names
    data = lib.get_timeline_item_ayon_tag(timeline_item)

    if not isinstance(data, dict):
        return

    # If not all required data return the empty container
    required = ['schema', 'id', 'name',
                'namespace', 'loader', 'representation']

    if not all(key in data for key in required):
        return

    container = {key: data[key] for key in required}

    container["objectName"] = timeline_item.GetName()

    # Store reference to the node object
    container["_timeline_item"] = timeline_item

    return container


def update_container(timeline_item, data=None):
    """Update container data to input timeline_item's ayon marker data.

    Args:
        timeline_item (resolve.TimelineItem): A containerized track item.
        data (dict)[optional]: dictionary with data to be updated

    Returns:
        bool: True if container was updated correctly

    """
    data = data or {}

    container = lib.get_timeline_item_ayon_tag(timeline_item)

    for _key, _value in container.items():
        try:
            container[_key] = data[_key]
        except KeyError:
            pass

    log.info("Updating container: `{}`".format(timeline_item))
    return bool(lib.set_timeline_item_ayon_tag(timeline_item, container))


@contextlib.contextmanager
def maintained_selection():
    """Maintain selection during context

    Example:
        >>> with maintained_selection():
        ...     node['selected'].setValue(True)
        >>> print(node['selected'].value())
        False
    """
    try:
        # do the operation
        yield
    finally:
        pass


def reset_selection():
    """Deselect all selected nodes
    """
    pass


def on_pyblish_instance_toggled(instance, old_value, new_value):
    """Toggle node passthrough states on instance toggles."""

    log.info("instance toggle: {}, old_value: {}, new_value:{} ".format(
        instance, old_value, new_value))

    from ayon_resolve.api import set_publish_attribute

    # Whether instances should be passthrough based on new value
    timeline_item = instance.data["item"]
    set_publish_attribute(timeline_item, new_value)
