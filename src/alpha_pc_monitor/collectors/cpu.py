"""Processeur : informations statiques et mesures temps réel (psutil)."""
from __future__ import annotations

import platform
import sys
from typing import Optional

import psutil

_VENDORS = {"GenuineIntel": "Intel", "AuthenticAMD": "AMD", "HygonGenuine": "Hygon"}


def _read_proc_cpuinfo() -> dict:
    out: dict = {}
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k = k.strip()
                if k in ("model name", "vendor_id") and k not in out:
                    out[k] = v.strip()
                if len(out) == 2:
                    break
    except OSError:
        pass
    return out


def _read_windows_registry() -> dict:
    out: dict = {}
    if sys.platform != "win32":
        return out
    try:
        import winreg  # stdlib, Windows uniquement
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            for name in ("ProcessorNameString", "VendorIdentifier"):
                try:
                    out[name] = str(winreg.QueryValueEx(key, name)[0]).strip()
                except OSError:
                    pass
    except OSError:
        pass
    return out


def cpu_info() -> dict:
    if sys.platform == "win32":
        reg = _read_windows_registry()
        name, vendor = reg.get("ProcessorNameString"), reg.get("VendorIdentifier")
    else:
        info = _read_proc_cpuinfo()
        name, vendor = info.get("model name"), info.get("vendor_id")
    name = name or platform.processor() or None
    vendor = _VENDORS.get(vendor, vendor)
    try:
        freq = psutil.cpu_freq()
    except Exception:
        freq = None
    return {
        "name": name,
        "vendor": vendor,
        "physical_cores": psutil.cpu_count(logical=False),
        "logical_threads": psutil.cpu_count(logical=True),
        "max_freq_mhz": (freq.max or None) if freq else None,
    }


class CpuCollector:
    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)
        self.max_freq_seen: Optional[float] = None

    def sample(self) -> dict:
        per_core = psutil.cpu_percent(interval=None, percpu=True)
        total = psutil.cpu_percent(interval=None)
        try:
            freq = psutil.cpu_freq()
            current = freq.current if freq and freq.current else None
        except Exception:
            current = None
        if current is not None:
            self.max_freq_seen = max(self.max_freq_seen or 0.0, current)
        return {
            "percent": total,
            "per_core": per_core,
            "freq_mhz": current,
            "max_freq_seen_mhz": self.max_freq_seen,
        }
