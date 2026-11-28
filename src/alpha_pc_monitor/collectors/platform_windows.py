"""Accès aux interfaces natives Windows (WMI, registre, netsh).

Toutes les fonctions retournent une valeur vide/None hors Windows ou en cas d'échec : aucune donnée n'est inventée.
STATUT : analyseurs purs testés sous Linux ; appels WMI/registre/netsh À VALIDER sur un vrai Windows
(voir `python -m alpha_pc_monitor --selfcheck`).
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from typing import Any, Optional

log = logging.getLogger("alpha_pc_monitor.windows")
IS_WINDOWS = sys.platform == "win32"

SMBIOS_MEMORY_TYPES = {18: "DDR", 19: "DDR2", 24: "DDR3", 26: "DDR4", 27: "LPDDR", 28: "LPDDR2",
                       29: "LPDDR3", 30: "LPDDR4", 34: "DDR5", 35: "LPDDR5"}
LEGACY_MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3"}
STORAGE_BUS_TYPES = {3: "ATA", 7: "USB", 8: "RAID", 11: "SATA", 17: "NVMe"}
STORAGE_MEDIA_TYPES = {3: "HDD", 4: "SSD", 5: "SCM"}


# ---- WMI -------------------------------------------------------------------
def wmi_query(cls: str, namespace: str = "root\\cimv2", **where: Any) -> list[dict]:
    """Interroge WMI. CoInitialize est requis dans chaque thread qui utilise WMI."""
    if not IS_WINDOWS:
        return []
    try:
        import pythoncom  # type: ignore
        import wmi  # type: ignore
        pythoncom.CoInitialize()
        conn = wmi.WMI(namespace=namespace)
        items = getattr(conn, cls)(**where)
        return [{p: getattr(i, p, None) for p in i.properties.keys()} for i in items]
    except Exception as exc:  # noqa: BLE001 - WMI peut échouer de multiples façons
        log.warning("WMI %s\\%s indisponible : %s", namespace, cls, exc)
        return []


def parse_wmi_datetime(value: Any) -> Optional[str]:
    """'20240131120000.000000+060' -> '2024-01-31T12:00:00'."""
    if not value or len(str(value)) < 14:
        return None
    try:
        return datetime.strptime(str(value)[:14], "%Y%m%d%H%M%S").isoformat()
    except ValueError:
        return None


# ---- Mémoire ----------------------------------------------------------------
def summarize_memory_modules(rows: list[dict]) -> dict:
    modules = []
    for r in rows:
        mtype = SMBIOS_MEMORY_TYPES.get(r.get("SMBIOSMemoryType")) or LEGACY_MEMORY_TYPES.get(r.get("MemoryType"))
        speed = r.get("ConfiguredClockSpeed") or r.get("Speed")
        modules.append({
            "slot": r.get("DeviceLocator"),
            "capacity_bytes": int(r["Capacity"]) if r.get("Capacity") else None,
            "type": mtype,
            "speed_mhz": int(speed) if speed else None,
            "manufacturer": (r.get("Manufacturer") or "").strip() or None,
        })
    types = [m["type"] for m in modules if m["type"]]
    speeds = [m["speed_mhz"] for m in modules if m["speed_mhz"]]
    return {
        "count": len(modules) or None,
        "type": Counter(types).most_common(1)[0][0] if types else None,
        "speed_mhz": max(speeds) if speeds else None,
        "modules": modules,
    }


def memory_modules() -> dict:
    return summarize_memory_modules(wmi_query("Win32_PhysicalMemory"))


# ---- Disques ----------------------------------------------------------------
def physical_disks() -> list[dict]:
    rows = wmi_query("MSFT_PhysicalDisk", namespace="root\\Microsoft\\Windows\\Storage")
    out = []
    for r in rows:
        out.append({
            "name": r.get("FriendlyName"),
            "size": int(r["Size"]) if r.get("Size") else None,
            "media": STORAGE_MEDIA_TYPES.get(r.get("MediaType")),
            "bus": STORAGE_BUS_TYPES.get(r.get("BusType")),
            "health": r.get("HealthStatus"),
        })
    return out


def smart_status() -> Optional[list[dict]]:
    """Prédiction de panne SMART (nécessite en général des droits administrateur). None si inaccessible."""
    rows = wmi_query("MSStorageDriver_FailurePredictStatus", namespace="root\\wmi")
    if not rows:
        return None
    return [{"instance": r.get("InstanceName"),
             "status": "ALERTE" if r.get("PredictFailure") else "OK"} for r in rows]


# ---- Wi-Fi -------------------------------------------------------------------
def parse_netsh_wlan(text: str) -> Optional[dict]:
    """Extrait SSID, signal (%) et état de `netsh wlan show interfaces` (FR/EN)."""
    if not text:
        return None
    ssid = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", text, re.MULTILINE)
    signal = re.search(r"^\s*Signal\s*:\s*(\d+)\s*%", text, re.MULTILINE)
    state = re.search(r"^\s*(?:State|[ÉE]tat)\s*:\s*(.+?)\s*$", text, re.MULTILINE)
    if not (ssid or signal):
        return None
    return {
        "ssid": ssid.group(1) if ssid else None,
        "signal_percent": int(signal.group(1)) if signal else None,
        "state": state.group(1) if state else None,
    }


def wifi_info() -> Optional[dict]:
    if not IS_WINDOWS:
        return None
    try:
        res = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = res.stdout.decode("cp850", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_netsh_wlan(text)


# ---- Applications au démarrage (lecture seule) --------------------------------
def parse_startup_approved(data: Optional[bytes]) -> Optional[bool]:
    """StartupApproved : premier octet pair (02/06) = activé, impair (03/07) = désactivé."""
    if not data:
        return None
    return data[0] % 2 == 0


def startup_entries() -> list[dict]:
    if not IS_WINDOWS:
        return []
    entries: list[dict] = []
    try:
        import winreg
    except ImportError:
        return entries
    base = r"Software\Microsoft\Windows\CurrentVersion"
    sources = [
        (winreg.HKEY_CURRENT_USER, base + r"\Run", base + r"\Explorer\StartupApproved\Run", "HKCU\\Run"),
        (winreg.HKEY_LOCAL_MACHINE, base + r"\Run", base + r"\Explorer\StartupApproved\Run", "HKLM\\Run"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
         base + r"\Explorer\StartupApproved\Run32", "HKLM\\Run (32 bits)"),
    ]
    for hive, run_path, approved_path, label in sources:
        try:
            with winreg.OpenKey(hive, run_path, 0, winreg.KEY_READ) as run_key:
                i = 0
                while True:
                    try:
                        name, command, _ = winreg.EnumValue(run_key, i)
                    except OSError:
                        break
                    i += 1
                    enabled = None
                    try:
                        with winreg.OpenKey(hive, approved_path, 0, winreg.KEY_READ) as ap:
                            enabled = parse_startup_approved(winreg.QueryValueEx(ap, name)[0])
                    except OSError:
                        enabled = True  # pas d'entrée StartupApproved = activé par défaut
                    entries.append({"name": name, "command": str(command), "location": label,
                                    "type": "Registre", "enabled": enabled, "publisher": None, "impact": None})
        except OSError:
            continue
    appdata = os.environ.get("APPDATA")
    if appdata:
        folder = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
        try:
            for fname in os.listdir(folder):
                if fname.lower() != "desktop.ini":
                    entries.append({"name": os.path.splitext(fname)[0], "command": os.path.join(folder, fname),
                                    "location": "Dossier Démarrage", "type": "Dossier", "enabled": None,
                                    "publisher": None, "impact": None})
        except OSError:
            pass
    return entries


# ---- Démarrage automatique de l'application elle-même (HKCU, sur demande explicite) ----------
AUTOSTART_VALUE = "ALPHA PC MONITOR"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command(frozen: Optional[bool] = None, executable: Optional[str] = None) -> str:
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    exe = executable or sys.executable
    if frozen:
        return f'"{exe}" --minimized'
    pythonw = re.sub(r"python(\.exe)?$", lambda m: "pythonw" + (m.group(1) or ""), exe, flags=re.IGNORECASE)
    return f'"{pythonw}" -m alpha_pc_monitor --minimized'


def is_autostart_enabled() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, AUTOSTART_VALUE)
        return True
    except OSError:
        return False


def set_autostart(enabled: bool, command: Optional[str] = None) -> bool:
    """Active/désactive le démarrage avec Windows pour l'utilisateur courant. False si impossible (hors Windows…)."""
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_VALUE, 0, winreg.REG_SZ, command or autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        log.warning("Démarrage automatique : %s", exc)
        return False
