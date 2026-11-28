"""Caractéristiques complètes du PC (Windows via WMI ; repli générique ailleurs)."""
from __future__ import annotations

import platform
import socket
from typing import Optional

import psutil

from . import platform_windows as pw
from .cpu import cpu_info

_DMI = "/sys/class/dmi/id/"


def _dmi(name: str) -> Optional[str]:
    try:
        with open(_DMI + name, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def architecture_label(machine: str) -> str:
    m = (machine or "").lower()
    if m in ("amd64", "x86_64", "arm64", "aarch64"):
        return "64 bits"
    if m in ("x86", "i386", "i686"):
        return "32 bits"
    return machine or "inconnue"


def system_info() -> dict:
    info: dict = {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "os_version": platform.version(),
        "architecture": architecture_label(platform.machine()),
        "manufacturer": _dmi("sys_vendor"),
        "model": _dmi("product_name"),
        "board": " ".join(x for x in (_dmi("board_vendor"), _dmi("board_name")) if x) or None,
        "bios": " ".join(x for x in (_dmi("bios_vendor"), _dmi("bios_version")) if x) or None,
        "install_date": None,
        "screens": [],
        "gpus": [],
        "disks": [],
        "network_adapters": [],
        "cpu": cpu_info(),
        "ram_total": psutil.virtual_memory().total,
    }
    if pw.IS_WINDOWS:
        cs = next(iter(pw.wmi_query("Win32_ComputerSystem")), {})
        osr = next(iter(pw.wmi_query("Win32_OperatingSystem")), {})
        bios = next(iter(pw.wmi_query("Win32_BIOS")), {})
        board = next(iter(pw.wmi_query("Win32_BaseBoard")), {})
        info.update({
            "manufacturer": cs.get("Manufacturer") or info["manufacturer"],
            "model": cs.get("Model") or info["model"],
            "hostname": cs.get("Name") or info["hostname"],
            "os": osr.get("Caption") or info["os"],
            "os_version": osr.get("Version") or info["os_version"],
            "architecture": osr.get("OSArchitecture") or info["architecture"],
            "install_date": pw.parse_wmi_datetime(osr.get("InstallDate")),
            "bios": " ".join(str(x) for x in (bios.get("Manufacturer"), bios.get("SMBIOSBIOSVersion")) if x) or None,
            "board": " ".join(str(x) for x in (board.get("Manufacturer"), board.get("Product")) if x) or None,
        })
        for v in pw.wmi_query("Win32_VideoController"):
            if v.get("CurrentHorizontalResolution"):
                info["screens"].append(f"{v['CurrentHorizontalResolution']}x{v['CurrentVerticalResolution']}")
            info["gpus"].append(v.get("Name"))
        info["disks"] = pw.physical_disks() or [
            {"name": d.get("Model"), "size": int(d["Size"]) if d.get("Size") else None}
            for d in pw.wmi_query("Win32_DiskDrive")]
        info["network_adapters"] = [n.get("Name") for n in pw.wmi_query("Win32_NetworkAdapter", PhysicalAdapter=True)]
        info["memory"] = pw.memory_modules()
    return info
