"""Diagnostic automatique : analyse de l'historique + état courant -> recommandations lisibles.
Ne modifie JAMAIS Windows : il ne fait que conseiller."""
from __future__ import annotations

import time
from typing import Optional

from .config import Settings
from .storage import Database
from .utils import format_bytes

MIN_SAMPLES = 6
DISK_ACTIVITY_HIGH_BPS = 50 * 1024 * 1024   # moyenne soutenue
HEAVY_PROCESS_RAM_SHARE = 0.25
HEAVY_PROCESS_CPU = 50.0


def _finding(fid: str, severity: str, title: str, detail: str, recommendation: str) -> dict:
    return {"id": fid, "severity": severity, "title": title, "detail": detail, "recommendation": recommendation}


def _avg(values: list) -> Optional[float]:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _top(processes: list[dict], key: str, n: int = 3) -> str:
    rows = [p for p in processes if p.get(key) is not None]
    rows.sort(key=lambda p: p[key], reverse=True)
    names = [p["name"] or f"PID {p['pid']}" for p in rows[:n]]
    return ", ".join(names) if names else "indéterminé"


def run_diagnostics(db: Database, snapshot: Optional[dict], processes: Optional[list[dict]],
                    settings: Settings, now: Optional[float] = None, window_s: int = 3600) -> list[dict]:
    now = now or time.time()
    processes = processes or []
    th = settings.thresholds
    rows = db.query_samples(now - window_s, now)
    findings: list[dict] = []
    enough = len(rows) >= MIN_SAMPLES

    if not enough:
        findings.append(_finding(
            "history", "info", "Historique encore insuffisant",
            f"{len(rows)} mesure(s) enregistrée(s) sur la période analysée.",
            "Laissez ALPHA PC MONITOR tourner quelques minutes pour obtenir un diagnostic de tendance fiable."))

    if enough:
        ram_avg = _avg([r["ram"] for r in rows])
        if ram_avg is not None and ram_avg >= 85:
            findings.append(_finding(
                "ram", "warning", "RAM fortement utilisée",
                f"Utilisation moyenne de {ram_avg:.0f} % sur la dernière heure.",
                f"Fermez les applications inutiles (les plus gourmandes : {_top(processes, 'ram_bytes')}) "
                "ou envisagez d'ajouter de la mémoire."))

        cpu_vals = [r["cpu"] for r in rows if r["cpu"] is not None]
        if cpu_vals and sum(1 for v in cpu_vals if v >= th["cpu_percent"]) / len(cpu_vals) >= 0.5:
            findings.append(_finding(
                "cpu", "warning", "Processeur constamment surchargé",
                f"Plus de la moitié des mesures dépassent {th['cpu_percent']:.0f} % d'utilisation.",
                f"Identifiez les programmes concernés (actuellement : {_top(processes, 'cpu_percent')}) "
                "et vérifiez qu'aucune analyse ou mise à jour ne tourne en arrière-plan."))

        io = _avg([(r["disk_read_bps"] or 0) + (r["disk_write_bps"] or 0) for r in rows
                   if r["disk_read_bps"] is not None or r["disk_write_bps"] is not None])
        if io is not None and io >= DISK_ACTIVITY_HIGH_BPS:
            findings.append(_finding(
                "disk_activity", "warning", "Activité disque soutenue",
                f"Débit moyen de {format_bytes(io)}/s sur la dernière heure.",
                "Vérifiez les sauvegardes, indexations, téléchargements ou mises à jour en cours."))

        for col, key, label in (("temp_cpu", "temp_cpu_c", "processeur"), ("temp_gpu", "temp_gpu_c", "carte graphique"),
                                ("temp_disk", "temp_disk_c", "disque")):
            peak = max((r[col] for r in rows if r[col] is not None), default=None)
            if peak is not None and peak >= th[key]:
                findings.append(_finding(
                    f"temp_{col}", "critical" if peak >= th[key] + 10 else "warning",
                    f"Température élevée ({label})",
                    f"Pic de {peak:.0f} °C sur la dernière heure (seuil : {th[key]:.0f} °C).",
                    "Nettoyez les ventilateurs et grilles d'aération, vérifiez la circulation d'air "
                    "et évitez d'utiliser le PC sur une surface molle."))

        net = [r["net_ok"] for r in rows if r["net_ok"] is not None]
        if net and sum(1 for v in net if v < 0.5) / len(net) >= 0.1:
            findings.append(_finding(
                "network", "warning", "Problèmes de connectivité",
                "La connexion réseau était interrompue pendant plus de 10 % de la période analysée.",
                "Redémarrez la box/le routeur, rapprochez-vous du point d'accès Wi-Fi ou vérifiez le câble Ethernet."))

    if snapshot:
        for v in snapshot["disks"]["volumes"]:
            if v.get("readonly"):
                continue
            free_pct = 100.0 - v["percent"]
            if free_pct <= th["disk_free_percent"]:
                findings.append(_finding(
                    f"disk_full:{v['mountpoint']}", "critical" if free_pct <= th["disk_free_percent"] / 2 else "warning",
                    f"Disque presque plein ({v['mountpoint']})",
                    f"{free_pct:.0f} % d'espace libre, soit {format_bytes(v['free'])}.",
                    "Libérez de l'espace : vider la corbeille, désinstaller des programmes inutilisés, "
                    "déplacer des fichiers volumineux vers un autre support."))
        total = snapshot["ram"]["total"]
        for p in processes:
            heavy_ram = p.get("ram_bytes") is not None and total and p["ram_bytes"] / total >= HEAVY_PROCESS_RAM_SHARE
            heavy_cpu = p.get("cpu_percent") is not None and p["cpu_percent"] >= HEAVY_PROCESS_CPU
            if (heavy_ram or heavy_cpu) and not p.get("protected"):
                what = []
                if heavy_ram:
                    what.append(f"{format_bytes(p['ram_bytes'])} de RAM")
                if heavy_cpu:
                    what.append(f"{p['cpu_percent']:.0f} % du processeur")
                findings.append(_finding(
                    f"heavy:{p['pid']}", "info", f"Application gourmande : {p['name']}",
                    f"Utilise actuellement {' et '.join(what)}.",
                    "Si ce n'est pas voulu, fermez cette application normalement (enregistrez votre travail avant)."))

    if not any(f["severity"] in ("warning", "critical") for f in findings):
        findings.append(_finding("ok", "info", "Aucune anomalie détectée",
                                 "Aucun seuil d'alerte n'a été dépassé sur la période analysée.",
                                 "Aucune action nécessaire."))
    return findings
