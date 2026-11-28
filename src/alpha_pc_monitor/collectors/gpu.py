"""GPU : NVIDIA via NVML (nvidia-ml-py) ; autres cartes détectées via WMI sans mesures inventées."""
from __future__ import annotations

import logging
from typing import Any, Optional

from . import platform_windows as pw

log = logging.getLogger("alpha_pc_monitor.gpu")


def vendor_from_name(name: Optional[str]) -> Optional[str]:
    n = (name or "").lower()
    if "nvidia" in n or "geforce" in n or "quadro" in n:
        return "NVIDIA"
    if "amd" in n or "radeon" in n or "ati " in n:
        return "AMD"
    if "intel" in n:
        return "Intel"
    return None


def _try(fn, *args) -> Any:
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - NVMLError et assimilés : donnée simplement indisponible
        return None


class GpuCollector:
    def __init__(self) -> None:
        self._nvml: Any = None
        self._nvml_tried = False
        self._others: Optional[list[dict]] = None

    def _init_nvml(self) -> Any:
        if self._nvml_tried:
            return self._nvml
        self._nvml_tried = True
        try:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            self._nvml = pynvml
        except Exception as exc:  # noqa: BLE001
            log.info("NVML indisponible : %s", exc)
            self._nvml = None
        return self._nvml

    def _nvidia(self) -> list[dict]:
        nv = self._init_nvml()
        if nv is None:
            return []
        out = []
        count = _try(nv.nvmlDeviceGetCount) or 0
        for i in range(count):
            h = _try(nv.nvmlDeviceGetHandleByIndex, i)
            if h is None:
                continue
            name = _try(nv.nvmlDeviceGetName, h)
            if isinstance(name, bytes):
                name = name.decode("utf-8", "replace")
            mem = _try(nv.nvmlDeviceGetMemoryInfo, h)
            util = _try(nv.nvmlDeviceGetUtilizationRates, h)
            power = _try(nv.nvmlDeviceGetPowerUsage, h)
            out.append({
                "name": name, "vendor": "NVIDIA", "source": "NVML",
                "vram_total": mem.total if mem else None,
                "vram_used": mem.used if mem else None,
                "percent": float(util.gpu) if util else None,
                "engine_percent": float(util.gpu) if util else None,
                "freq_mhz": _try(nv.nvmlDeviceGetClockInfo, h, nv.NVML_CLOCK_GRAPHICS),
                "temp_c": _try(nv.nvmlDeviceGetTemperature, h, nv.NVML_TEMPERATURE_GPU),
                "power_w": (power / 1000.0) if power is not None else None,
            })
        return out

    def _other_gpus(self) -> list[dict]:
        """Cartes non NVIDIA détectées (WMI) : nom/fabricant seulement ; mesures None tant qu'aucune source fiable
        n'est branchée (compteurs « GPU Engine » Windows prévus en Phase 3)."""
        if self._others is None:
            self._others = []
            for v in pw.wmi_query("Win32_VideoController"):
                name = v.get("Name")
                if vendor_from_name(name) == "NVIDIA":
                    continue
                self._others.append({
                    "name": name, "vendor": vendor_from_name(name) or v.get("AdapterCompatibility"),
                    "source": "WMI", "vram_total": None, "vram_used": None, "percent": None,
                    "engine_percent": None, "freq_mhz": None, "temp_c": None, "power_w": None,
                })
        return [dict(g) for g in self._others]

    def sample(self) -> list[dict]:
        return self._nvidia() + self._other_gpus()

    def close(self) -> None:
        if self._nvml is not None:
            _try(self._nvml.nvmlShutdown)
            self._nvml = None
