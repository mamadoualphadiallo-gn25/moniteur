"""Réseau : interface active, débits, totaux, latence."""
from __future__ import annotations

import re
import socket
import subprocess
import sys
import time
from typing import Optional

import psutil

_VIRTUAL_HINTS = ("vethernet", "docker", "veth", "br-", "virbr", "vmware", "virtualbox", "vbox",
                  "loopback", "pseudo", "tailscale", "zerotier", "hyper-v", "bluetooth", "tun", "tap")
_PING_RE = re.compile(r"(?:time|temps)\s*[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE)


def _is_loopback(name: str) -> bool:
    n = name.lower()
    return n == "lo" or n.startswith("lo:") or "loopback" in n


def classify_interface(name: str) -> str:
    n = name.lower()
    if any(h in n for h in _VIRTUAL_HINTS):
        return "virtuelle"
    if n.startswith(("wl", "wi-fi", "wifi")) or "wireless" in n or "wlan" in n or "sans fil" in n:
        return "wifi"
    if n.startswith(("eth", "en")) or "ethernet" in n:
        return "ethernet"
    return "autre"


def active_interface() -> Optional[dict]:
    """Première interface physique active possédant une adresse IPv4 valide."""
    try:
        stats, addrs = psutil.net_if_stats(), psutil.net_if_addrs()
    except Exception:
        return None
    best = None
    for name, st in stats.items():
        if not st.isup or _is_loopback(name):
            continue
        ip = next((a.address for a in addrs.get(name, [])
                   if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254."))), None)
        if ip is None:
            continue
        kind = classify_interface(name)
        cand = {"name": name, "kind": kind, "ip": ip, "speed_mbps": st.speed or None}
        if kind in ("wifi", "ethernet"):
            return cand
        best = best or cand
    return best


class NetworkCollector:
    def __init__(self) -> None:
        self._prev: Optional[tuple[int, int]] = None
        self._prev_t: Optional[float] = None
        self._first: Optional[tuple[int, int]] = None

    @staticmethod
    def _totals() -> tuple[int, int]:
        recv = sent = 0
        for name, c in psutil.net_io_counters(pernic=True).items():
            if _is_loopback(name):
                continue
            recv += c.bytes_recv
            sent += c.bytes_sent
        return recv, sent

    def sample(self) -> dict:
        now = time.monotonic()
        try:
            recv, sent = self._totals()
        except Exception:
            recv = sent = None
        down = up = None
        if recv is not None:
            if self._first is None:
                self._first = (recv, sent)
            if self._prev is not None and self._prev_t is not None:
                dt = max(now - self._prev_t, 1e-6)
                down = max(0.0, (recv - self._prev[0]) / dt)
                up = max(0.0, (sent - self._prev[1]) / dt)
            self._prev, self._prev_t = (recv, sent), now
        iface = active_interface()
        return {
            "down_bps": down, "up_bps": up,
            "total_recv": recv, "total_sent": sent,                      # compteurs système depuis le démarrage
            "session_recv": (recv - self._first[0]) if recv is not None and self._first else None,
            "session_sent": (sent - self._first[1]) if sent is not None and self._first else None,
            "interface": iface,
            "connected": iface is not None,
        }


def tcp_latency(host: str, port: int, timeout: float = 1.0) -> Optional[float]:
    """Latence d'une connexion TCP en ms (None si échec)."""
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError:
        return None
    return (time.perf_counter() - t0) * 1000.0


def parse_ping_output(text: str) -> Optional[float]:
    m = _PING_RE.search(text or "")
    if not m:
        return None
    return float(m.group(1).replace(",", "."))


def ping_latency(host: str, timeout_s: int = 2) -> Optional[float]:
    """Latence ICMP via la commande système 'ping' (None si indisponible ou sans réponse)."""
    if sys.platform == "win32":
        cmd = ["ping", "-n", "1", "-w", str(timeout_s * 1000), host]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        cmd, flags = ["ping", "-c", "1", "-W", str(timeout_s), host], 0
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 2, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_ping_output(res.stdout)


def default_gateway() -> Optional[str]:
    """Passerelle par défaut (meilleure estimation)."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, timeout=5,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            m = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out, re.MULTILINE)
            return m.group(1) if m else None
        with open("/proc/net/route", encoding="utf-8") as f:
            next(f)
            for line in f:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    raw = int(parts[2], 16)
                    return socket.inet_ntoa(raw.to_bytes(4, "little"))
    except (OSError, subprocess.SubprocessError, StopIteration, ValueError):
        pass
    return None


def local_latency_test() -> dict:
    """Test local (sans Internet) : boucle locale et passerelle si trouvée."""
    gw = default_gateway()
    return {"gateway": gw, "gateway_ms": ping_latency(gw) if gw else None}


def internet_latency_test(host: str = "1.1.1.1", port: int = 443) -> dict:
    """Test Internet FACULTATIF, à lancer uniquement sur action explicite de l'utilisateur."""
    return {"host": host, "port": port, "ms": tcp_latency(host, port, timeout=2.0)}
