"""Emplacements des fichiers (données, config, logs). Mode portable supporté."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME, PUBLISHER


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def is_portable() -> bool:
    """Mode portable : un fichier 'portable.flag' est présent à côté de l'application."""
    return (app_root() / "portable.flag").exists()


def data_dir() -> Path:
    override = os.environ.get("ALPHA_PCM_DATA_DIR")
    if override:
        base = Path(override)
    elif is_portable():
        base = app_root() / "data"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home()) / PUBLISHER / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "alpha-pc-monitor"
    base.mkdir(parents=True, exist_ok=True)
    return base


def db_path() -> Path:
    return data_dir() / "alpha_pc_monitor.db"


def config_path() -> Path:
    return data_dir() / "settings.json"


def log_path() -> Path:
    return data_dir() / "alpha_pc_monitor.log"
