"""Interface en ligne de commande : affichage temps réel, auto-vérification matérielle, rapports."""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path
from typing import Optional

from . import APP_NAME, PUBLISHER, __version__
from .collectors import platform_windows as pw
from .collectors.network import local_latency_test
from .collectors.sysinfo import system_info
from .config import load_settings
from .diagnostics import run_diagnostics
from .logging_setup import setup_logging
from .monitor import Monitor
from .reports import build_report, export_csv, write_html, write_pdf
from .storage import Database
from .utils import format_bytes, format_duration, format_rate


def render_line(s: dict) -> str:
    temps = [x["value"] for x in s["sensors"] if x["kind"] == "temperature" and x["category"] == "cpu"]
    temp = f"{max(temps):.0f} °C" if temps else "n/d"
    io, net = s["disks"]["io"], s["network"]
    ram = s["ram"]
    return (f"[{time.strftime('%H:%M:%S', time.localtime(s['ts']))}] CPU {s['cpu']['percent']:5.1f} % | "
            f"RAM {ram['percent']:4.1f} % ({format_bytes(ram['used'])}/{format_bytes(ram['total'])}) | "
            f"Disque L {format_rate(io['read_bps'])} E {format_rate(io['write_bps'])} | "
            f"Réseau ↓ {format_rate(net['down_bps'])} ↑ {format_rate(net['up_bps'])} | "
            f"Proc {s['process_count']} | Temp CPU {temp} | Allumé {format_duration(s['uptime_s'])}")


def selfcheck() -> dict:
    """Mesures réelles + état de chaque source de données. À exécuter sur Windows pour valider l'environnement."""
    mon = Monitor(settings=load_settings(), db=Database(":memory:"))
    mon.tick()
    time.sleep(1.2)
    snap = mon.tick()
    procs = mon.processes.list()
    mon.stop()
    return {
        "application": f"{APP_NAME} {__version__} ({PUBLISHER})",
        "python": sys.version.split()[0], "plateforme": platform.platform(),
        "snapshot": snap,
        "processus": {"nombre": len(procs), "exemple": mon.processes.sort(procs, "ram_bytes")[:3]},
        "systeme": system_info(),
        "sources_windows": {
            "wmi_disponible": bool(pw.wmi_query("Win32_ComputerSystem")) if pw.IS_WINDOWS else "non Windows",
            "modules_memoire": pw.memory_modules() if pw.IS_WINDOWS else "non Windows",
            "disques_physiques": pw.physical_disks() if pw.IS_WINDOWS else "non Windows",
            "smart": pw.smart_status() if pw.IS_WINDOWS else "non Windows",
            "wifi": pw.wifi_info() if pw.IS_WINDOWS else "non Windows",
            "demarrage": len(pw.startup_entries()) if pw.IS_WINDOWS else "non Windows",
            "capteurs_fournisseurs": [p.name for p in mon.sensors.providers],
            "capteurs_valeurs": len(snap["sensors"]),
        },
        "latence_locale": local_latency_test(),
    }


def _ensure_utf8_streams() -> None:
    """Hors console interactive (redirection vers un fichier, exécutable sans console), force l'UTF-8 pour
    ne jamais planter sur un accent. En console interactive, Python gère déjà l'Unicode."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure") and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_utf8_streams()
    ap = argparse.ArgumentParser(prog="alpha-pc-monitor", description=f"{APP_NAME} — {PUBLISHER}")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--cli", action="store_true", help="affichage temps réel en console (enregistre l'historique)")
    ap.add_argument("--minimized", action="store_true", help="démarre réduit dans la zone de notification (interface graphique)")
    ap.add_argument("--duration", type=float, default=0, help="durée en secondes pour --cli (0 = jusqu'à Ctrl+C)")
    ap.add_argument("--selfcheck", action="store_true", help="affiche en JSON les mesures réelles et l'état des sources")
    ap.add_argument("--report", choices=["html", "pdf", "csv"], help="génère un rapport depuis l'historique local")
    ap.add_argument("--output", help="fichier de sortie (rapport, ou résultat de --selfcheck en UTF-8)")
    ap.add_argument("--hours", type=float, default=24, help="période du rapport en heures (défaut 24)")
    args = ap.parse_args(argv)
    setup_logging()

    if args.version:
        print(f"{APP_NAME} {__version__} — {PUBLISHER}")
        return 0
    if args.selfcheck:
        text = json.dumps(selfcheck(), indent=2, ensure_ascii=False, default=str)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
            print(f"Résultat de l'auto-vérification écrit : {args.output}")
        else:
            print(text)
        return 0
    if args.report:
        if not args.output:
            ap.error("--output est requis avec --report")
        mon = Monitor()
        end = time.time()
        start = end - args.hours * 3600
        mon.tick()
        if args.report == "csv":
            n = export_csv(mon.db, start, end, args.output)
            print(f"{n} ligne(s) exportée(s) vers {args.output}")
        else:
            report = build_report(mon.db, system_info(), run_diagnostics(mon.db, mon.last_snapshot,
                                                                         mon.processes.list(), mon.settings),
                                  start, end, mon.uptime.stats())
            (write_html if args.report == "html" else write_pdf)(report, args.output)
            print(f"Rapport {args.report.upper()} écrit : {args.output}")
        mon.stop()
        return 0
    if args.cli:
        mon = Monitor()
        t_end = time.time() + args.duration if args.duration else None
        try:
            while t_end is None or time.time() < t_end:
                print(render_line(mon.tick()), flush=True)
                time.sleep(mon.settings.refresh_interval_s)
        except KeyboardInterrupt:
            pass
        finally:
            mon.stop()
        return 0
    try:
        from .ui.app import run_gui
    except ModuleNotFoundError as exc:
        if (exc.name or "").startswith("PySide6"):
            print("PySide6 n'est pas installé : exécutez « pip install PySide6 » puis relancez.\n"
                  "Sans interface graphique : --cli (temps réel), --selfcheck, --report html|pdf|csv.", file=sys.stderr)
            return 1
        raise
    return run_gui(minimized=args.minimized)
