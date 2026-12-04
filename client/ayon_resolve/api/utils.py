#! python3

"""
Resolve's tools for setting environment
"""

import os
import sys

from ayon_core.lib import Logger

log = Logger.get_logger(__name__)


def get_resolve_module():
    from ayon_resolve import api
    # dont run if already loaded
    if api.bmdvr:
        log.info(("resolve module is assigned to "
                  f"`ayon_resolve.api.bmdvr`: {api.bmdvr}"))
        return api.bmdvr
    try:
        """
        The PYTHONPATH needs to be set correctly for this import
        statement to work. An alternative is to import the
        DaVinciResolveScript by specifying absolute path
        (see ExceptionHandler logic)
        """
        import DaVinciResolveScript as bmd
    except ImportError:
        if sys.platform.startswith("darwin"):
            expected_path = ("/Library/Application Support/Blackmagic Design"
                             "/DaVinci Resolve/Developer/Scripting/Modules")
        elif sys.platform.startswith("win") \
                or sys.platform.startswith("cygwin"):
            expected_path = os.path.normpath(
                os.getenv('PROGRAMDATA') + (
                    "/Blackmagic Design/DaVinci Resolve/Support/Developer"
                    "/Scripting/Modules"
                )
            )
        elif sys.platform.startswith("linux"):
            expected_path = "/opt/resolve/libs/Fusion/Modules"
        else:
            raise NotImplementedError(
                "Unsupported platform: {}".format(sys.platform)
            )

        # check if the default path has it...
        print(("Unable to find module DaVinciResolveScript from "
               "$PYTHONPATH - trying default locations"))

        module_path = os.path.normpath(
            os.path.join(
                expected_path,
                "DaVinciResolveScript.py"
            )
        )

        try:
            import imp
            bmd = imp.load_source('DaVinciResolveScript', module_path)
        except ImportError:
            # No fallbacks ... report error:
            log.error(
                ("Unable to find module DaVinciResolveScript - please "
                 "ensure that the module DaVinciResolveScript is "
                 "discoverable by python")
            )
            log.error(
                ("For a default DaVinci Resolve installation, the "
                 f"module is expected to be located in: {expected_path}")
            )
            sys.exit()
    # assign global var and return
    bmdvr = bmd.scriptapp("Resolve")
    if bmdvr is None:
        raise RuntimeError(
            "Unable to connect to DaVinci Resolve through its scripting API."
            " Make sure that:\n"
            "- DaVinci Resolve is running.\n"
            "- You are using DaVinci Resolve Studio. The free version does"
            " not support external scripting.\n"
            "- 'External scripting using' is set to 'Local' in DaVinci"
            " Resolve Preferences > System > General."
        )
    bmdvf = bmd.scriptapp("Fusion")
    set_resolve_module(bmdvr, bmdvf)


def set_resolve_module(resolve_app, fusion_app):
    """ Set Fusion and Resolve app as public api modules.
    """
    from ayon_resolve import api

    api.bmdvr = resolve_app
    api.bmdvf = fusion_app

    log.info(("Assigning resolve module to "
              f"`ayon_resolve.api.bmdvr`: {api.bmdvr}"))
    log.info(("Assigning resolve module to "
              f"`ayon_resolve.api.bmdvf`: {api.bmdvf}"))
