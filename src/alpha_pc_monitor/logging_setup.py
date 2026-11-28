"""Journalisation des erreurs dans un fichier local avec rotation."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .paths import log_path

_configured = False


def setup_logging(level: int = logging.INFO) -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger("alpha_pc_monitor")
    root.setLevel(level)
    try:
        handler = RotatingFileHandler(log_path(), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    except OSError:
        root.addHandler(logging.NullHandler())
    _configured = True
