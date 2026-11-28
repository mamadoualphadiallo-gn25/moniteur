"""Rapports HTML, PDF et exportation CSV (tout est généré localement)."""
from __future__ import annotations

import csv
import html
import time
from datetime import datetime
from typing import Optional

from . import APP_NAME, PUBLISHER, __version__
from .storage import METRIC_COLS, Database
from .utils import ND, format_bytes, format_duration, format_rate

METRICS = [
    ("cpu", "Processeur", "pct"), ("ram", "Mémoire RAM", "pct"),
    ("disk_read_bps", "Lecture disque", "rate"), ("disk_write_bps", "Écriture disque", "rate"),
    ("net_down_bps", "Réseau : réception", "rate"), ("net_up_bps", "Réseau : envoi", "rate"),
    ("gpu", "GPU", "pct"), ("temp_cpu", "Température processeur", "temp"),
    ("temp_gpu", "Température GPU", "temp"), ("temp_disk", "Température disque", "temp"),
]
CSV_HEADERS = {
    "cpu": "cpu_pct", "ram": "ram_pct", "disk_read_bps": "disque_lecture_o_s", "disk_write_bps": "disque_ecriture_o_s",
    "net_down_bps": "reseau_reception_o_s", "net_up_bps": "reseau_envoi_o_s", "gpu": "gpu_pct",
    "temp_cpu": "temp_cpu_c", "temp_gpu": "temp_gpu_c", "temp_disk": "temp_disque_c",
    "procs": "processus", "net_ok": "reseau_ok",
}
NA = "Non disponible"


def _fmt(kind: str, v: Optional[float]) -> str:
    if v is None:
        return NA
    return {"pct": f"{v:.1f} %", "rate": format_rate(v), "temp": f"{v:.0f} °C"}[kind]


def _ts(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%d/%m/%Y %H:%M")


def system_rows(info: dict) -> list[tuple[str, str]]:
    cpu = info.get("cpu") or {}
    mem = info.get("memory") or {}
    ram = format_bytes(info.get("ram_total")) if info.get("ram_total") else NA
    if mem.get("type") or mem.get("speed_mhz"):
        ram += f" ({mem.get('type') or '?'} {mem.get('speed_mhz') or '?'} MHz, {mem.get('count') or '?'} barrette(s))"
    disks = "; ".join(f"{d.get('name')} ({format_bytes(d.get('size'))})" for d in info.get("disks", [])) or NA
    return [
        ("Marque", info.get("manufacturer") or NA), ("Modèle", info.get("model") or NA),
        ("Nom de l'appareil", info.get("hostname") or NA),
        ("Système", f"{info.get('os') or NA} (version {info.get('os_version') or NA})"),
        ("Architecture", info.get("architecture") or NA),
        ("Processeur", f"{cpu.get('name') or NA} — {cpu.get('physical_cores') or '?'} cœurs / "
                       f"{cpu.get('logical_threads') or '?'} threads"),
        ("RAM", ram), ("Carte graphique", "; ".join(str(g) for g in info.get("gpus", []) if g) or NA),
        ("Carte mère", info.get("board") or NA), ("BIOS", info.get("bios") or NA), ("Disques", disks),
        ("Cartes réseau", "; ".join(str(n) for n in info.get("network_adapters", []) if n) or NA),
        ("Résolution d'écran", ", ".join(info.get("screens", [])) or NA),
        ("Installation de Windows", info.get("install_date") or NA),
    ]


def build_report(db: Database, sysinfo: dict, findings: list[dict], start: float, end: float,
                 uptime: Optional[dict] = None) -> dict:
    return {
        "generated_at": time.time(), "start": start, "end": end, "system": sysinfo,
        "stats": db.sample_stats(start, end), "findings": findings,
        "alerts": db.recent_alerts(200, since=start), "uptime": uptime or {},
        "daily": db.daily_stats(max(1, min(90, int((end - start) // 86400) + 1)), now=end),
    }


def _stats_rows(report: dict) -> list[tuple[str, str, str, str]]:
    st = report["stats"]
    return [(label, _fmt(kind, st.get(f"{col}_avg")), _fmt(kind, st.get(f"{col}_max")), _fmt(kind, st.get(f"{col}_min")))
            for col, label, kind in METRICS]


def to_html(report: dict) -> str:
    e = html.escape
    sys_rows = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in system_rows(report["system"]))
    stat_rows = "".join(f"<tr><th>{e(a)}</th><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td></tr>"
                        for a, b, c, d in _stats_rows(report))
    sev = {"info": "Info", "warning": "Attention", "critical": "Critique"}
    finds = "".join(
        f"<div class='f {e(f['severity'])}'><b>{e(sev.get(f['severity'], f['severity']))} — {e(f['title'])}</b>"
        f"<p>{e(f['detail'])}</p><p><i>Recommandation : {e(f['recommendation'])}</i></p></div>"
        for f in report["findings"])
    alerts = "".join(f"<tr><td>{e(_ts(a['ts']))}</td><td>{e(a['severity'])}</td><td>{e(a['message'])}</td></tr>"
                     for a in report["alerts"]) or f"<tr><td colspan='3'>Aucune alerte sur la période.</td></tr>"
    daily = "".join(f"<tr><td>{e(d['day'])}</td><td>{e(format_duration(d['on_s']))}</td>"
                    f"<td>{e(format_duration(d['sleep_s']))}</td><td>{e(format_duration(d['off_s']))}</td></tr>"
                    for d in report["daily"])
    up = report.get("uptime") or {}
    up_line = (f"Démarrages observés : {up.get('boot_count', ND)} — temps depuis le dernier démarrage : "
               f"{format_duration(up.get('uptime_s'))}") if up else ""
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><title>{e(APP_NAME)} — Rapport</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:2rem auto;max-width:900px;color:#1b1f23}}
h1{{color:#0077b6}} h2{{border-bottom:2px solid #0077b6;padding-bottom:.2rem;margin-top:2rem}}
table{{border-collapse:collapse;width:100%}} th,td{{border:1px solid #ccd;padding:.35rem .6rem;text-align:left}}
th{{background:#eef3f8}} .f{{border-left:4px solid #8aa;padding:.4rem .8rem;margin:.6rem 0;background:#f7f9fb}}
.f.warning{{border-color:#e69500}} .f.critical{{border-color:#c0392b}} footer{{margin-top:2rem;color:#667;font-size:.85rem}}
</style></head><body>
<h1>{e(APP_NAME)} — Rapport technique</h1>
<p>Période : {e(_ts(report['start']))} → {e(_ts(report['end']))} — généré le {e(_ts(report['generated_at']))}</p>
<h2>Caractéristiques du PC</h2><table>{sys_rows}</table>
<h2>Statistiques de la période</h2><table><tr><th></th><th>Moyenne</th><th>Maximum</th><th>Minimum</th></tr>{stat_rows}</table>
<p>{e(up_line)}</p>
<h2>Temps de fonctionnement</h2><table><tr><th>Jour</th><th>Allumé</th><th>Veille (probable)</th><th>Arrêt / non suivi</th></tr>{daily}</table>
<h2>Diagnostic</h2>{finds}
<h2>Alertes</h2><table><tr><th>Date</th><th>Niveau</th><th>Message</th></tr>{alerts}</table>
<footer>{e(APP_NAME)} {e(__version__)} — {e(PUBLISHER)} — données locales, aucune transmission.</footer>
</body></html>"""


def write_html(report: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(to_html(report))


def export_csv(db: Database, start: float, end: float, path: str, decimal: str = ",") -> int:
    rows = db.query_samples(start, end)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig : accents corrects dans Excel
        w = csv.writer(f, delimiter=";")
        w.writerow(["horodatage"] + [CSV_HEADERS[c] for c in METRIC_COLS])
        for r in rows:
            out = [datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S")]
            for c in METRIC_COLS:
                v = r[c]
                out.append("" if v is None else (str(round(v, 2)).replace(".", decimal) if isinstance(v, float) else v))
            w.writerow(out)
    return len(rows)


def write_pdf(report: dict, path: str) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    e = html.escape
    styles = getSampleStyleSheet()
    cell = styles["BodyText"]
    cell.fontSize = 8
    cell.leading = 10

    def table(rows, widths=None, header=False):
        t = Table([[Paragraph(e(str(c)), cell) for c in r] for r in rows], colWidths=widths, repeatRows=1 if header else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c4d0")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef3f8")) if header
                     else ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef3f8")))
        t.setStyle(TableStyle(style))
        return t

    story = [Paragraph(f"{e(APP_NAME)} — Rapport technique", styles["Title"]),
             Paragraph(f"Période : {e(_ts(report['start']))} → {e(_ts(report['end']))} — généré le "
                       f"{e(_ts(report['generated_at']))}", styles["Normal"]), Spacer(1, 10),
             Paragraph("Caractéristiques du PC", styles["Heading2"]),
             table([[k, v] for k, v in system_rows(report["system"])], [110, 400]),
             Paragraph("Statistiques de la période", styles["Heading2"]),
             table([["", "Moyenne", "Maximum", "Minimum"]] + [list(r) for r in _stats_rows(report)],
                   [160, 115, 115, 115], header=True),
             Paragraph("Temps de fonctionnement", styles["Heading2"]),
             table([["Jour", "Allumé", "Veille (probable)", "Arrêt / non suivi"]] +
                   [[d["day"], format_duration(d["on_s"]), format_duration(d["sleep_s"]), format_duration(d["off_s"])]
                    for d in report["daily"]], header=True),
             Paragraph("Diagnostic", styles["Heading2"]),
             table([["Niveau", "Constat", "Recommandation"]] +
                   [[f["severity"], f"{f['title']} — {f['detail']}", f["recommendation"]] for f in report["findings"]],
                   [60, 220, 230], header=True),
             Paragraph("Alertes", styles["Heading2"]),
             table([["Date", "Niveau", "Message"]] +
                   ([[_ts(a["ts"]), a["severity"], a["message"]] for a in report["alerts"]] or [["", "", "Aucune alerte."]]),
                   [90, 60, 360], header=True),
             Spacer(1, 12), Paragraph(f"{e(APP_NAME)} {e(__version__)} — {e(PUBLISHER)} — données locales.", styles["Italic"])]
    SimpleDocTemplate(path, pagesize=A4, title=f"{APP_NAME} — Rapport", author=PUBLISHER,
                      leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40).build(story)
