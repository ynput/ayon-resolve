"""Run with ayon-core's client folder on PYTHONPATH:

    PYTHONPATH=<ayon-core>/client python -m pytest tests
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
# Read by the AYON menu when `ayon_resolve.api` is imported.
os.environ.setdefault("AYON_MENU_LABEL", "AYON")
