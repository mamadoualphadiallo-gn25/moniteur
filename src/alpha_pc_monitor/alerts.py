"""Moteur d'alertes : seuils configurables, alertes désactivables, anti-répétition (cooldown)."""
from __future__ import annotations

import time
from typing import Optional

from .config import Settings
from .utils import format_bytes

TEMP_THRESHOLD_KEYS = {"cpu": "temp_cpu_c", "gpu": "temp_gpu_c", "disk": "temp_disk_c"}


class AlertEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._last_fired: dict[tuple, float] = {}
        self._cpu_over_since: Optional[float] = None
        self._net_was_connected: Optional[bool] = None

    def _allowed(self, kind: str, key: str, now: float) -> bool:
        if not self.settings.alerts_enabled.get(kind, True):
            return False
        last = self._last_fired.get((kind, key))
        if last is not None and now - last < self.settings.alert_cooldown_s:
            return False
        self._last_fired[(kind, key)] = now
        return True

    @staticmethod
    def _alert(now: float, kind: str, severity: str, message: str, key: str = "") -> dict:
        return {"ts": now, "kind": kind, "severity": severity, "message": message, "key": key}

    def evaluate(self, snap: dict, now: Optional[float] = None) -> list[dict]:
        now = now if now is not None else snap.get("ts", time.time())
        th = self.settings.thresholds
        alerts: list[dict] = []

        # RAM
        pct = snap["ram"]["percent"]
        if pct >= th["ram_percent"] and self._allowed("ram_high", "ram", now):
            sev = "critical" if pct >= 95 else "warning"
            alerts.append(self._alert(now, "ram_high", sev,
                                      f"Mémoire RAM utilisée à {pct:.0f} % (seuil : {th['ram_percent']:.0f} %).", "ram"))

        # CPU soutenu (l'état est mis à jour même si l'alerte est désactivée)
        cpu = snap["cpu"]["percent"]
        if cpu >= th["cpu_percent"]:
            if self._cpu_over_since is None:
                self._cpu_over_since = now
            if now - self._cpu_over_since >= th["cpu_sustained_s"] and self._allowed("cpu_high", "cpu", now):
                alerts.append(self._alert(now, "cpu_high", "warning",
                                          f"Processeur sollicité à plus de {th['cpu_percent']:.0f} % depuis "
                                          f"{now - self._cpu_over_since:.0f} s.", "cpu"))
        else:
            self._cpu_over_since = None

        # Disques
        for v in snap["disks"]["volumes"]:
            if v.get("readonly"):
                continue   # image/ISO/VHD en lecture seule : toujours « plein », pas une anomalie
            free_pct = 100.0 - v["percent"]
            if free_pct <= th["disk_free_percent"] and self._allowed("disk_low", v["mountpoint"], now):
                sev = "critical" if free_pct <= th["disk_free_percent"] / 2 else "warning"
                alerts.append(self._alert(
                    now, "disk_low", sev,
                    f"Espace disque faible sur {v['mountpoint']} : {free_pct:.0f} % libre "
                    f"({format_bytes(v['free'])}).", v["mountpoint"]))

        # Températures (uniquement des valeurs réellement mesurées)
        for s in snap.get("sensors", []):
            key = TEMP_THRESHOLD_KEYS.get(s["category"])
            if s["kind"] != "temperature" or key is None or s["value"] is None:
                continue
            if s["value"] >= th[key] and self._allowed("temp_high", s["id"], now):
                sev = "critical" if s["value"] >= th[key] + 10 else "warning"
                alerts.append(self._alert(now, "temp_high", sev,
                                          f"Température élevée : {s['label']} à {s['value']:.0f} °C "
                                          f"(seuil : {th[key]:.0f} °C).", s["id"]))

        # Réseau : alerte sur la transition « connecté » -> « interrompu »
        connected = snap["network"]["connected"]
        if self._net_was_connected is True and not connected and self._allowed("network_down", "net", now):
            alerts.append(self._alert(now, "network_down", "warning", "Connexion réseau interrompue.", "net"))
        self._net_was_connected = connected
        return alerts
