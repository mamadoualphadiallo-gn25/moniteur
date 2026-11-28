"""Mémoire RAM et mémoire virtuelle (psutil)."""
from __future__ import annotations

import psutil


def sample() -> dict:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {
        "total": vm.total,
        "used": vm.total - vm.available,   # même définition que le « utilisée » d'un gestionnaire de tâches
        "available": vm.available,
        "percent": vm.percent,
        "cached": getattr(vm, "cached", None),   # indisponible sous Windows via psutil -> None
        "swap_total": sw.total,
        "swap_used": sw.used,
        "swap_percent": sw.percent,
    }
