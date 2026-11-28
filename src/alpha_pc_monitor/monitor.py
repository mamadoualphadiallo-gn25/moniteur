"""Orchestrateur : collecte -> instantané -> alertes -> historique -> suivi de fonctionnement.

Structure d'un instantané (dict) :
  ts, boot_time, uptime_s, process_count,
  cpu{percent, per_core[], freq_mhz, max_freq_seen_mhz}, ram{...}, disks{volumes[], io{read_bps, write_bps, per_disk}},
  network{down_bps, up_bps, total_recv, total_sent, interface, connected}, gpus[], sensors[]
Toute valeur non mesurable est None (jamais inventée).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

import psutil

from .alerts import AlertEngine
from .collectors import ram as ram_mod
from .collectors.cpu import CpuCollector, cpu_info
from .collectors.disk import DiskIoCollector, volumes
from .collectors.gpu import GpuCollector
from .collectors.network import NetworkCollector
from .collectors.processes import ProcessManager
from .collectors.sensors import SensorHub
from .config import Settings, load_settings
from .paths import db_path
from .storage import Database
from .uptime import UptimeTracker

log = logging.getLogger("alpha_pc_monitor.monitor")
VOLUME_REFRESH_S = 5.0
PURGE_EVERY_S = 6 * 3600


def _avg(values: list) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _max(values: list) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return max(vals) if vals else None


class HistoryRecorder:
    """Agrège les instantanés (1/s) en une ligne moyenne par fenêtre `interval_s` écrite dans SQLite."""

    def __init__(self, db: Database, interval_s: int):
        self.db, self.interval_s = db, interval_s
        self._buf: list[dict] = []
        self._t0: Optional[float] = None

    def add(self, snap: dict) -> bool:
        if self._t0 is None:
            self._t0 = snap["ts"]
        self._buf.append(snap)
        if snap["ts"] - self._t0 >= self.interval_s:
            self.flush(snap["ts"])
            return True
        return False

    def flush(self, now: Optional[float] = None) -> None:
        if not self._buf:
            return
        buf = self._buf
        temps = {c: [s["value"] for x in buf for s in x["sensors"]
                     if s["kind"] == "temperature" and s["category"] == c] for c in ("cpu", "gpu", "disk")}
        temps["gpu"] += [g["temp_c"] for x in buf for g in x["gpus"]]
        gpu_pct = [g["percent"] for x in buf for g in x["gpus"][:1]]
        self.db.insert_sample(
            now or buf[-1]["ts"],
            cpu=_avg([x["cpu"]["percent"] for x in buf]),
            ram=_avg([x["ram"]["percent"] for x in buf]),
            disk_read_bps=_avg([x["disks"]["io"]["read_bps"] for x in buf]),
            disk_write_bps=_avg([x["disks"]["io"]["write_bps"] for x in buf]),
            net_down_bps=_avg([x["network"]["down_bps"] for x in buf]),
            net_up_bps=_avg([x["network"]["up_bps"] for x in buf]),
            gpu=_avg(gpu_pct),
            temp_cpu=_max(temps["cpu"]), temp_gpu=_max(temps["gpu"]), temp_disk=_max(temps["disk"]),
            procs=buf[-1]["process_count"],
            net_ok=min(1 if x["network"]["connected"] else 0 for x in buf),
        )
        self._buf, self._t0 = [], None


class Monitor:
    def __init__(self, settings: Optional[Settings] = None, db: Optional[Database] = None,
                 sensor_hub: Optional[SensorHub] = None):
        self.settings = settings or load_settings()
        self.db = db or Database(db_path())
        self.cpu = CpuCollector()
        self.disk_io = DiskIoCollector()
        self.net = NetworkCollector()
        self.gpu = GpuCollector()
        self.sensors = sensor_hub or SensorHub()
        self.processes = ProcessManager()
        self.alerts = AlertEngine(self.settings)
        self.uptime = UptimeTracker(self.db, self.settings.refresh_interval_s)
        self.recorder = HistoryRecorder(self.db, self.settings.history_interval_s)
        self.listeners: list[Callable[[dict, list[dict]], None]] = []
        self.last_snapshot: Optional[dict] = None
        self._volumes: Optional[list[dict]] = None
        self._volumes_t = 0.0
        self._last_purge = 0.0
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.boot_info = self.uptime.register_start()

    # ---- une mesure complète ---------------------------------------------
    def tick(self, now: Optional[float] = None) -> dict:
        now = now if now is not None else time.time()
        if self._volumes is None or now - self._volumes_t >= VOLUME_REFRESH_S:
            self._volumes, self._volumes_t = volumes(), now
        snap = {
            "ts": now,
            "boot_time": self.uptime.boot_time,
            "uptime_s": max(0.0, now - self.uptime.boot_time),
            "process_count": len(psutil.pids()),
            "cpu": self.cpu.sample(),
            "ram": ram_mod.sample(),
            "disks": {"volumes": self._volumes, "io": self.disk_io.sample()},
            "network": self.net.sample(),
            "gpus": self.gpu.sample(),
            "sensors": self.sensors.read(),
        }
        alerts = self.alerts.evaluate(snap, now)
        for a in alerts:
            self.db.log_alert(a["ts"], a["kind"], a["severity"], a["message"])
        self.uptime.on_tick(now)
        if self.recorder.add(snap):
            self.uptime.flush(now)
        if now - self._last_purge >= PURGE_EVERY_S:
            self.db.purge(self.settings.retention_days, now)
            self._last_purge = now
        self.last_snapshot = snap
        for cb in list(self.listeners):
            try:
                cb(snap, alerts)
            except Exception:  # noqa: BLE001 - un écouteur défaillant ne doit pas arrêter la surveillance
                log.exception("Écouteur en échec")
        return snap

    # ---- boucle en arrière-plan ------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="alpha-monitor", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        next_t = time.monotonic()
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Erreur pendant la mesure")
            next_t += self.settings.refresh_interval_s
            delay = next_t - time.monotonic()
            if delay < 0:
                next_t, delay = time.monotonic(), 0.0
            self._stop.wait(delay)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.recorder.flush()
        self.uptime.flush()
        self.gpu.close()

    def set_refresh_interval(self, seconds: float) -> None:
        self.settings.refresh_interval_s = max(0.5, min(60.0, float(seconds)))
        self.uptime.interval_s = self.settings.refresh_interval_s

    def static_info(self) -> dict:
        return {"cpu": cpu_info()}
