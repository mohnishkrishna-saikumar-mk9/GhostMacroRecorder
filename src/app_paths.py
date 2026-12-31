"""Application metadata, frozen-bundle resource resolution, and user data paths."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys

APP_NAME = "Ghost Macro Recorder"
APP_SLUG = "GhostMacroRecorder"
LEGACY_SLUG = "BackgroundMacroRecorder"
APP_VERSION = "1.0.0"
TEST_BUILD = APP_VERSION == "1.0.0"  # releases get their number from the tag; anything else was built by hand


def get_user_data_dir() -> Path:
    """Return a writable per-user directory for settings and saved macros."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / APP_SLUG
        legacy = Path(appdata) / LEGACY_SLUG
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_SLUG
        legacy = base.with_name(LEGACY_SLUG)
    else:
        base = Path.home() / f".{APP_SLUG.lower()}"
        legacy = Path.home() / f".{LEGACY_SLUG.lower()}"
    if not base.exists() and legacy.is_dir():
        # Carry settings & macros over from the app's previous name.
        try:
            shutil.copytree(legacy, base)
        except OSError:
            pass
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_settings_path() -> Path:
    return get_user_data_dir() / "config.json"


def get_macros_dir() -> Path:
    macros_dir = get_user_data_dir() / "macros"
    macros_dir.mkdir(parents=True, exist_ok=True)
    return macros_dir
