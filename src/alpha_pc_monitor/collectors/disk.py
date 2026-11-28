"""Volumes et débits d'entrée/sortie disque (psutil)."""
from __future__ import annotations

import time
from typing import Optional

import psutil


def volumes() -> list[dict]:
    out, seen = [], set()
    for p in psutil.disk_partitions(all=False):
        opts = (p.opts or "").lower()
        if "cdrom" in opts or not p.fstype or p.device in seen:
            continue
        try:
            usage = psutil.disk_usage(p.mountpoint)
        except (PermissionError, OSError):
            continue
        seen.add(p.device)
        out.append({
            "device": p.device,
            "mountpoint": p.mountpoint,
            "fstype": p.fstype,
            "removable": "removable" in opts,
            "readonly": "ro" in opts.split(","),
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent": usage.percent,
        })
    return out


class DiskIoCollector:
    """Calcule les débits lecture/écriture à partir des compteurs cumulés."""

    def __init__(self) -> None:
        self._prev_total = None
        self._prev_disk: Optional[dict] = None
        self._prev_t: Optional[float] = None

    def sample(self) -> dict:
        now = time.monotonic()
        try:
            total = psutil.disk_io_counters(perdisk=False)
            per = psutil.disk_io_counters(perdisk=True) or {}
        except Exception:
            total, per = None, {}
        result = {"read_bps": None, "write_bps": None, "per_disk": {}}
        if self._prev_t is not None:
            dt = max(now - self._prev_t, 1e-6)
            if total is not None and self._prev_total is not None:
                result["read_bps"] = max(0.0, (total.read_bytes - self._prev_total.read_bytes) / dt)
                result["write_bps"] = max(0.0, (total.write_bytes - self._prev_total.write_bytes) / dt)
            for name, c in per.items():
                p = (self._prev_disk or {}).get(name)
                if p is not None:
                    result["per_disk"][name] = {
                        "read_bps": max(0.0, (c.read_bytes - p.read_bytes) / dt),
                        "write_bps": max(0.0, (c.write_bytes - p.write_bytes) / dt),
                    }
        self._prev_total, self._prev_disk, self._prev_t = total, per, now
        return result
