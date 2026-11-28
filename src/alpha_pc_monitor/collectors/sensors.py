"""Températures et ventilateurs.

Règle absolue : on n'affiche QUE ce qu'un fournisseur de capteurs retourne réellement.
Aucun fournisseur => liste vide => l'interface affiche « Non disponible (matériel ou pilote) ».
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional, Protocol

import psutil

from . import platform_windows as pw

log = logging.getLogger("alpha_pc_monitor.sensors")


@dataclass
class SensorReading:
    id: str
    label: str
    category: str          # cpu | gpu | disk | board | other
    kind: str              # temperature | fan
    value: Optional[float]
    source: str


class SensorProvider(Protocol):
    name: str

    def read(self) -> list[SensorReading]: ...


def classify(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("gpu", "nvidia", "amdgpu", "radeon", "geforce")):
        return "gpu"
    if any(k in t for k in ("nvme", "drivetemp", "ssd", "hdd", "disk")):
        return "disk"
    if any(k in t for k in ("cpu", "core", "package", "tctl", "tdie", "k10temp", "coretemp")):
        return "cpu"
    if any(k in t for k in ("board", "acpitz", "systin", "mainboard", "lpc", "pch")):
        return "board"
    return "other"


class PsutilSensorProvider:
    """Capteurs exposés par le système via psutil (principalement Linux ; vide sous Windows)."""
    name = "psutil"

    def read(self) -> list[SensorReading]:
        out: list[SensorReading] = []
        if hasattr(psutil, "sensors_temperatures"):
            try:
                for chip, entries in (psutil.sensors_temperatures() or {}).items():
                    for i, e in enumerate(entries):
                        label = e.label or f"{chip} {i}"
                        out.append(SensorReading(f"psutil/{chip}/{i}", f"{chip} {label}".strip(),
                                                 classify(f"{chip} {label}"), "temperature", e.current, self.name))
            except Exception as exc:  # noqa: BLE001
                log.debug("sensors_temperatures: %s", exc)
        if hasattr(psutil, "sensors_fans"):
            try:
                for chip, entries in (psutil.sensors_fans() or {}).items():
                    for i, e in enumerate(entries):
                        label = e.label or f"{chip} {i}"
                        out.append(SensorReading(f"psutil/fan/{chip}/{i}", f"{chip} {label}".strip(),
                                                 classify(chip), "fan", e.current, self.name))
            except Exception as exc:  # noqa: BLE001
                log.debug("sensors_fans: %s", exc)
        return out


def category_from_lhm_identifier(identifier: str) -> str:
    i = (identifier or "").lower()
    if "gpu" in i:
        return "gpu"
    if "cpu" in i:
        return "cpu"
    if any(k in i for k in ("nvme", "hdd", "ssd")):
        return "disk"
    if any(k in i for k in ("lpc", "mainboard", "motherboard")):
        return "board"
    return "other"


class LibreHardwareMonitorWmiProvider:
    """Lit les capteurs publiés par LibreHardwareMonitor (application lancée en administrateur) via WMI.
    À VALIDER sur Windows. L'intégration directe de la DLL (sans application tierce ouverte) est prévue en Phase 3."""
    name = "LibreHardwareMonitor"

    def read(self) -> list[SensorReading]:
        out: list[SensorReading] = []
        for r in pw.wmi_query("Sensor", namespace="root\\LibreHardwareMonitor"):
            stype = (r.get("SensorType") or "").lower()
            if stype not in ("temperature", "fan"):
                continue
            ident = r.get("Identifier") or r.get("Name") or ""
            out.append(SensorReading(f"lhm{ident}", r.get("Name") or ident,
                                     category_from_lhm_identifier(ident),
                                     "temperature" if stype == "temperature" else "fan",
                                     float(r["Value"]) if r.get("Value") is not None else None, self.name))
        return out


class SensorHub:
    """Agrège les fournisseurs et mémorise min/max de la session pour chaque capteur."""

    def __init__(self, providers: Optional[list] = None):
        self.providers = providers if providers is not None else [PsutilSensorProvider()] + (
            [LibreHardwareMonitorWmiProvider()] if pw.IS_WINDOWS else [])
        self._minmax: dict[str, list[float]] = {}

    def read(self) -> list[dict]:
        rows: list[dict] = []
        for prov in self.providers:
            try:
                readings = prov.read()
            except Exception as exc:  # noqa: BLE001 - un fournisseur défaillant ne doit pas bloquer les autres
                log.warning("Fournisseur de capteurs %s en échec : %s", getattr(prov, "name", prov), exc)
                continue
            for r in readings:
                if r.value is None:
                    continue
                mm = self._minmax.setdefault(r.id, [r.value, r.value])
                mm[0], mm[1] = min(mm[0], r.value), max(mm[1], r.value)
                rows.append({"id": r.id, "label": r.label, "category": r.category, "kind": r.kind,
                             "value": r.value, "min": mm[0], "max": mm[1], "source": r.source})
        return rows
