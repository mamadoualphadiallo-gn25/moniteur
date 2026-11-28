"""Paramètres utilisateur (JSON local), validés et bornés."""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .paths import config_path

DEFAULT_THRESHOLDS = {
    "ram_percent": 90.0,
    "cpu_percent": 90.0,
    "cpu_sustained_s": 30.0,
    "disk_free_percent": 10.0,
    "temp_cpu_c": 85.0,
    "temp_gpu_c": 85.0,
    "temp_disk_c": 60.0,
}
ALERT_KINDS = ("ram_high", "cpu_high", "disk_low", "temp_high", "network_down")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN
        return default
    return max(lo, min(hi, f))


@dataclass
class Settings:
    refresh_interval_s: float = 1.0
    history_interval_s: int = 10
    retention_days: int = 90
    theme: str = "dark"
    language: str = "fr"
    accent_color: str = "#00B4D8"
    start_with_windows: bool = False
    minimize_to_tray: bool = True
    alert_cooldown_s: int = 300
    thresholds: dict = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    alerts_enabled: dict = field(default_factory=lambda: {k: True for k in ALERT_KINDS})

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        d = cls()
        d.refresh_interval_s = _num(data.get("refresh_interval_s"), 0.5, 60, d.refresh_interval_s)
        d.history_interval_s = int(_num(data.get("history_interval_s"), 1, 3600, d.history_interval_s))
        d.retention_days = int(_num(data.get("retention_days"), 1, 3650, d.retention_days))
        d.alert_cooldown_s = int(_num(data.get("alert_cooldown_s"), 10, 86400, d.alert_cooldown_s))
        if data.get("theme") in ("dark", "light"):
            d.theme = data["theme"]
        if data.get("language") in ("fr", "en"):
            d.language = data["language"]
        color = data.get("accent_color")
        if isinstance(color, str) and _COLOR_RE.match(color):
            d.accent_color = color
        for key in ("start_with_windows", "minimize_to_tray"):
            if isinstance(data.get(key), bool):
                setattr(d, key, data[key])
        th = data.get("thresholds")
        if isinstance(th, dict):
            for k, default in DEFAULT_THRESHOLDS.items():
                d.thresholds[k] = _num(th.get(k), 1, 1000, default)
        en = data.get("alerts_enabled")
        if isinstance(en, dict):
            for k in ALERT_KINDS:
                if isinstance(en.get(k), bool):
                    d.alerts_enabled[k] = en[k]
        return d


def load_settings(path: Optional[Path] = None) -> Settings:
    path = Path(path) if path else config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    return Settings.from_dict(data) if isinstance(data, dict) else Settings()


def save_settings(settings: Settings, path: Optional[Path] = None) -> None:
    path = Path(path) if path else config_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(settings), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
