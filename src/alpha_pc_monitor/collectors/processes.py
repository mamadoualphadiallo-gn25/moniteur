"""Liste, recherche, tri et terminaison (protégée) des processus."""
from __future__ import annotations

import os
import sys
import time
from typing import Optional

import psutil

CRITICAL_WINDOWS = {
    "system", "system idle process", "registry", "memory compression", "secure system",
    "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe",
    "svchost.exe", "fontdrvhost.exe", "dwm.exe", "lsm.exe",
}
CRITICAL_POSIX = {"systemd", "init", "kthreadd", "launchd"}


class ProtectedProcessError(Exception):
    """Processus critique du système ou de l'application : terminaison refusée."""


class ProcessActionError(Exception):
    """Impossible d'agir sur le processus (droits, déjà terminé…)."""


def _safe(fn, default=None):
    try:
        return fn()
    except (psutil.Error, OSError):
        return default


def protected_reason(pid: int, name: Optional[str] = None) -> Optional[str]:
    if pid in (0, 4) and sys.platform == "win32":
        return "processus système Windows"
    if pid <= 2 and sys.platform != "win32":
        return "processus système critique"
    if pid == os.getpid():
        return "ALPHA PC MONITOR lui-même"
    if name is None:
        name = _safe(lambda: psutil.Process(pid).name())
    low = (name or "").lower()
    if low in CRITICAL_WINDOWS or low in CRITICAL_POSIX:
        return f"processus système critique ({name})"
    return None


class ProcessManager:
    def __init__(self) -> None:
        self._ncpu = psutil.cpu_count(logical=True) or 1

    def list(self) -> list[dict]:
        """Processus actifs. GPU/réseau par processus : non fournis par psutil -> None."""
        rows = []
        for p in psutil.process_iter():   # process_iter réutilise les objets -> cpu_percent cohérent entre appels
            try:
                with p.oneshot():
                    name = _safe(p.name)
                    cpu = _safe(lambda: p.cpu_percent(None))
                    mem = _safe(lambda: p.memory_info().rss)
                    created = _safe(p.create_time)
                    exe = _safe(p.exe)
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            rows.append({
                "pid": p.pid,
                "name": name,
                "cpu_percent": (cpu / self._ncpu) if cpu is not None else None,
                "ram_bytes": mem,
                "path": exe or None,
                "runtime_s": max(0.0, time.time() - created) if created else None,
                "gpu_percent": None,
                "net_bps": None,
                "protected": protected_reason(p.pid, name) is not None,
            })
        return rows

    @staticmethod
    def search(rows: list[dict], query: str) -> list[dict]:
        q = (query or "").strip().lower()
        if not q:
            return list(rows)
        return [r for r in rows
                if q in (r.get("name") or "").lower() or q in str(r.get("pid")) or q in (r.get("path") or "").lower()]

    @staticmethod
    def sort(rows: list[dict], key: str = "cpu_percent", reverse: bool = True) -> list[dict]:
        present = [r for r in rows if r.get(key) is not None]
        absent = [r for r in rows if r.get(key) is None]
        present.sort(key=lambda r: (r[key].lower() if isinstance(r[key], str) else r[key]), reverse=reverse)
        return present + absent

    @staticmethod
    def terminate(pid: int, confirmed: bool = False, force: bool = False, timeout: float = 3.0) -> str:
        """Termine un processus. `confirmed` doit être True (la confirmation est demandée par l'interface)."""
        if not confirmed:
            raise ProcessActionError("Confirmation requise avant de terminer un processus.")
        try:
            proc = psutil.Process(pid)
            reason = protected_reason(pid, _safe(proc.name))
            if reason:
                raise ProtectedProcessError(f"Terminaison refusée : {reason}.")
            proc.kill() if force else proc.terminate()
            try:
                proc.wait(timeout)
            except psutil.TimeoutExpired:
                return "toujours_actif"
            return "termine"
        except psutil.NoSuchProcess:
            raise ProcessActionError("Le processus n'existe plus.")
        except psutil.AccessDenied:
            raise ProcessActionError("Accès refusé (droits administrateur requis).")
