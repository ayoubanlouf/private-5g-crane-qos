#!/usr/bin/env python3
"""
Démonstrateur visuel interactif — Projet 5G Privé Portuaire (ENSA Marrakech)
Serveur Python autonome (aucune dépendance externe) illustrant en temps réel :
  - La télé-opération d'une grue portuaire (latence / perte ressentie)
  - Le goulot d'étranglement sur vh2 (FIFO A/B vs HTB tc prio 1:10 en C)
  - Les KPI mesurés sur la VM AWS (T2_summary.csv) + mode VM Live optionnel
Usage : python demo_app.py [--port 8080]
"""

import argparse
import csv
import json
import math
import statistics
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "results" / "t2" / "T2_summary.csv"
VM_RUN_EXP = Path.home() / "workspaces/m5-integration/orchestration/run_experiment.py"
VM_T2_CFG = Path.home() / "workspaces/m4-urllc/orchestration/configs/t2"
VM_RAW_T2 = Path.home() / "workspaces/m4-urllc/results/raw/T2"
VM_LIVE_RAW = Path("/tmp/demo_live_raw")
VM_P5_DIR = Path.home() / "p5"

FALLBACK_T2 = [
    {"capacity_ul_mbps": 25, "scenario": "A", "repetitions": 3, "video_rx_mbps_mean": 24.031, "video_loss_pct_mean": 19.403, "urllc_loss_pct_mean": 22.723, "urllc_rtt_mean_ms": 401.887, "urllc_rtt_p95_ms": 413.900, "urllc_jitter_ms": 1.967, "cpu_mean_pct": 99.44},
    {"capacity_ul_mbps": 25, "scenario": "B", "repetitions": 3, "video_rx_mbps_mean": 24.030, "video_loss_pct_mean": 19.392, "urllc_loss_pct_mean": 24.252, "urllc_rtt_mean_ms": 402.819, "urllc_rtt_p95_ms": 414.549, "urllc_jitter_ms": 1.965, "cpu_mean_pct": 99.45},
    {"capacity_ul_mbps": 25, "scenario": "C", "repetitions": 3, "video_rx_mbps_mean": 23.953, "video_loss_pct_mean": 19.605, "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 2.179,   "urllc_rtt_p95_ms": 6.378,   "urllc_jitter_ms": 1.501, "cpu_mean_pct": 99.45},
    {"capacity_ul_mbps": 50, "scenario": "A", "repetitions": 3, "video_rx_mbps_mean": 29.998, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 3.248,   "urllc_rtt_p95_ms": 7.971,   "urllc_jitter_ms": 1.921, "cpu_mean_pct": 99.46},
    {"capacity_ul_mbps": 50, "scenario": "B", "repetitions": 3, "video_rx_mbps_mean": 29.997, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 3.373,   "urllc_rtt_p95_ms": 8.294,   "urllc_jitter_ms": 1.970, "cpu_mean_pct": 99.46},
    {"capacity_ul_mbps": 50, "scenario": "C", "repetitions": 3, "video_rx_mbps_mean": 29.997, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 2.681,   "urllc_rtt_p95_ms": 6.909,   "urllc_jitter_ms": 1.782, "cpu_mean_pct": 99.43},
    {"capacity_ul_mbps": 100,"scenario": "A", "repetitions": 3, "video_rx_mbps_mean": 29.998, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 3.011,   "urllc_rtt_p95_ms": 7.274,   "urllc_jitter_ms": 1.806, "cpu_mean_pct": 99.44},
    {"capacity_ul_mbps": 100,"scenario": "B", "repetitions": 3, "video_rx_mbps_mean": 29.997, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 3.279,   "urllc_rtt_p95_ms": 8.105,   "urllc_jitter_ms": 2.045, "cpu_mean_pct": 99.45},
    {"capacity_ul_mbps": 100,"scenario": "C", "repetitions": 3, "video_rx_mbps_mean": 29.997, "video_loss_pct_mean": 0.000,  "urllc_loss_pct_mean": 0.000,  "urllc_rtt_mean_ms": 2.835,   "urllc_rtt_p95_ms": 7.114,   "urllc_jitter_ms": 1.815, "cpu_mean_pct": 99.44},
]

LIVE_LOCK = threading.Lock()
LIVE_STATE = {
    "running": False,
    "phase": "idle",
    "started_at": 0.0,
    "elapsed_s": 0,
    "scenario": "C",
    "capacity": 25,
    "ok": None,
    "message": "",
    "metrics": None,
}


def parse_latest_run_metrics(scenario: str, capacity: int, min_mtime: float):
    """Parse KPIs from the latest run directory created after min_mtime."""
    raw_root = VM_LIVE_RAW if VM_LIVE_RAW.exists() else VM_RAW_T2
    if not raw_root.exists():
        return None
    dirs = [d for d in raw_root.iterdir() if d.is_dir() and d.stat().st_mtime >= min_mtime - 2]
    if not dirs:
        return None
    run_dir = max(dirs, key=lambda d: d.stat().st_mtime)

    # eMBB video KPIs
    cam_files = sorted((run_dir / "kpi").glob("crane*_camera*_kpi.json"))
    video_rx = 0.0
    cam_losses = []
    for cf in cam_files:
        d = json.loads(cf.read_text(encoding="utf-8"))
        video_rx += float(d.get("throughput_mbps", 0.0))
        cam_losses.append(float(d.get("loss_percent", 0.0)))

    # URLLC RTT / loss from raw/crane*_urllc.csv or kpi/*_urllc_kpi.json
    rtts = []
    total_sent = 0
    total_recv = 0
    for uf in sorted((run_dir / "raw").glob("crane*_urllc.csv")):
        with uf.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                total_sent += 1
                lost = str(row.get("lost", "0")).strip().lower() in ("1", "true", "yes")
                rtt_val = row.get("rtt_ms")
                if not lost and rtt_val not in (None, "", "None", "nan"):
                    rtts.append(float(rtt_val))
                    total_recv += 1

    if not total_sent:
        return None

    rtts_sorted = sorted(rtts)
    rtt_mean = statistics.mean(rtts_sorted) if rtts_sorted else 0.0
    p95_idx = max(0, min(len(rtts_sorted) - 1, math.ceil(0.95 * len(rtts_sorted)) - 1)) if rtts_sorted else 0
    rtt_p95 = rtts_sorted[p95_idx] if rtts_sorted else 0.0
    jitter = statistics.pstdev(rtts_sorted) if len(rtts_sorted) > 1 else 0.0
    urllc_loss = ((total_sent - total_recv) / total_sent) * 100.0

    cpu_pct = 99.4
    res_file = run_dir / "monitoring" / "resource_summary.json"
    if res_file.exists():
        rs = json.loads(res_file.read_text(encoding="utf-8"))
        cpu_pct = float(rs.get("cpu_mean_percent", rs.get("cpu_mean_pct", cpu_pct)))

    return {
        "capacity_ul_mbps": capacity,
        "scenario": scenario.upper(),
        "repetitions": 1,
        "video_rx_mbps_mean": round(video_rx, 3),
        "video_loss_pct_mean": round(statistics.mean(cam_losses) if cam_losses else 0.0, 3),
        "urllc_loss_pct_mean": round(urllc_loss, 3),
        "urllc_rtt_mean_ms": round(rtt_mean, 3),
        "urllc_rtt_p95_ms": round(rtt_p95, 3),
        "urllc_jitter_ms": round(jitter, 3),
        "cpu_mean_pct": round(cpu_pct, 2),
        "run_id": run_dir.name,
    }


def run_vm_worker(sc: str, cap: int, cfg: Path):
    t0 = time.time()
    try:
        mode = "A" if sc.upper() == "A" else "BC"
        hc = subprocess.run(["bash", str(VM_P5_DIR / "healthcheck.sh"), "3", mode], capture_output=True, text=True, timeout=30)
        if hc.returncode != 0:
            with LIVE_LOCK:
                LIVE_STATE["phase"] = f"Démarrage des 3 grues (mode {mode})..."
            subprocess.run(["bash", str(VM_P5_DIR / "stop_cranes.sh")], capture_output=True, text=True, timeout=30)
            sc_start = subprocess.run(["bash", str(VM_P5_DIR / "start_cranes.sh"), "3", mode], capture_output=True, text=True, timeout=60)
            if sc_start.returncode != 0:
                with LIVE_LOCK:
                    LIVE_STATE.update({"running": False, "ok": False, "phase": "error", "message": "Échec start_cranes.sh : " + sc_start.stderr[-250:]})
                return

        with LIVE_LOCK:
            LIVE_STATE["phase"] = f"Exécution live Scénario {sc.upper()} à {cap} Mbit/s (~25 s)..."

        # Build a fast 1-repetition, 20s demo config so live demo finishes in ~25s
        import yaml
        cfg_data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        cfg_data["experiment"]["repetitions"] = 1
        cfg_data["experiment"]["duration_s"] = 20
        VM_LIVE_RAW.mkdir(parents=True, exist_ok=True)
        cfg_data["output"]["directory"] = str(VM_LIVE_RAW)
        live_cfg = Path("/tmp/demo_live_cfg.yaml")
        live_cfg.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")

        subprocess.run(["sudo", str(Path.home() / "workspaces/m4-urllc/urllc/tc_apply.sh"), "clear", "vh2"], capture_output=True, text=True, timeout=15)
        proc = subprocess.run(
            ["python3", str(VM_RUN_EXP), "--config", str(live_cfg), "--execute"],
            capture_output=True, text=True, timeout=120
        )
        metrics = parse_latest_run_metrics(sc.upper(), cap, t0) if proc.returncode == 0 else None
        msg = f"Essai live terminé ({metrics['run_id']}) !" if metrics else f"Essai terminé (exit={proc.returncode})."
        if proc.returncode != 0:
            msg += " " + (proc.stderr or proc.stdout)[-220:].strip()
        with LIVE_LOCK:
            LIVE_STATE.update({
                "running": False,
                "ok": proc.returncode == 0,
                "phase": "done" if proc.returncode == 0 else "error",
                "elapsed_s": int(time.time() - t0),
                "message": msg,
                "metrics": metrics,
            })
    except Exception as exc:
        with LIVE_LOCK:
            LIVE_STATE.update({"running": False, "ok": False, "phase": "error", "message": f"Erreur : {exc}"})


def load_t2_data():
    if CSV_PATH.exists():
        rows = []
        with CSV_PATH.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append({
                    "capacity_ul_mbps": int(r["capacity_ul_mbps"]),
                    "scenario": r["scenario"].strip(),
                    "repetitions": int(r["repetitions"]),
                    "video_rx_mbps_mean": float(r["video_rx_mbps_mean"]),
                    "video_loss_pct_mean": float(r["video_loss_pct_mean"]),
                    "urllc_loss_pct_mean": float(r["urllc_loss_pct_mean"]),
                    "urllc_rtt_mean_ms": float(r["urllc_rtt_mean_ms"]),
                    "urllc_rtt_p95_ms": float(r["urllc_rtt_p95_ms"]),
                    "urllc_jitter_ms": float(r["urllc_jitter_ms"]),
                    "cpu_mean_pct": float(r["cpu_mean_pct"]),
                })
        if rows:
            return rows
    return FALLBACK_T2


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Démonstrateur 5G Privée — Télé-opération de Grues Portuaires</title>
<style>
  :root {
    --bg: #f1f5f9;
    --card: #ffffff;
    --border: #cbd5e1;
    --ink: #0f172a;
    --muted: #475569;
    --embb: #2563eb;
    --urllc: #059669;
    --warn: #d97706;
    --danger: #dc2626;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--ink);
    font-size: 14px;
  }
  header {
    background: #0f172a;
    color: #f8fafc;
    padding: 12px 22px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
  }
  header h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 0.2px;
  }
  header .sub {
    font-size: 12px;
    color: #94a3b8;
    margin-top: 2px;
  }
  .pill {
    font-size: 11.5px;
    padding: 4px 10px;
    border-radius: 999px;
    background: #1e293b;
    border: 1px solid #334155;
    color: #e2e8f0;
    font-weight: 600;
  }
  .pill.live { border-color: #10b981; color: #6ee7b7; }
  main {
    max-width: 1360px;
    margin: 16px auto;
    padding: 0 16px;
    display: grid;
    grid-template-columns: 1.45fr 1fr;
    gap: 16px;
  }
  @media (max-width: 1020px) {
    main { grid-template-columns: 1fr; }
  }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px 16px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .card-title {
    font-size: 13px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    margin: 0 0 10px 0;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .controls-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: center;
    margin-bottom: 12px;
    padding-bottom: 12px;
    border-bottom: 1px solid #e2e8f0;
  }
  .btn-group {
    display: inline-flex;
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
  }
  .btn-group button {
    border: none;
    background: #f8fafc;
    color: var(--ink);
    padding: 7px 12px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    border-right: 1px solid var(--border);
    transition: background 0.15s;
  }
  .btn-group button:last-child { border-right: none; }
  .btn-group button:hover { background: #e2e8f0; }
  .btn-group button.active {
    background: #0f172a;
    color: #ffffff;
  }
  .btn-group button.active-c {
    background: var(--urllc);
    color: #ffffff;
  }
  .btn-group button.active-danger {
    background: var(--danger);
    color: #ffffff;
  }
  .label-sm {
    font-size: 11.5px;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    margin-right: 4px;
  }
  canvas {
    width: 100%;
    display: block;
    border-radius: 6px;
    border: 1px solid #e2e8f0;
    background: #f8fafc;
  }
  .crane-controls {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 10px;
  }
  .joy-btn {
    background: #ffffff;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 12.5px;
    cursor: pointer;
  }
  .joy-btn:hover { background: #f1f5f9; }
  .joy-btn.active { background: #0f172a; color: #fff; border-color: #0f172a; }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 10px;
    margin-bottom: 12px;
  }
  .kpi-box {
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    padding: 10px 12px;
    background: #f8fafc;
  }
  .kpi-lbl {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--muted);
  }
  .kpi-val {
    font-size: 24px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
    margin-top: 2px;
  }
  .kpi-sub { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
  .ok { color: var(--urllc); }
  .bad { color: var(--danger); }
  .warn { color: var(--warn); }
  .thresh-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin-bottom: 12px;
  }
  .thresh-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 7px 10px;
    border-radius: 6px;
    border: 1px solid #e2e8f0;
    font-size: 12.5px;
  }
  .badge {
    font-size: 11px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
  }
  .badge.pass { background: #dcfce7; color: #166534; }
  .badge.fail { background: #fee2e2; color: #991b1b; }
  .explain-box {
    background: #f8fafc;
    border-left: 3px solid #0f172a;
    padding: 9px 11px;
    font-size: 12.5px;
    line-height: 1.45;
    border-radius: 0 6px 6px 0;
    margin-bottom: 12px;
  }
  .legend {
    display: flex;
    gap: 14px;
    font-size: 12px;
    color: var(--muted);
    margin-top: 8px;
    flex-wrap: wrap;
  }
  .dot {
    display: inline-block;
    width: 10px;
    height: 10px;
    border-radius: 2px;
    margin-right: 5px;
    vertical-align: middle;
  }
  .vm-bar {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px dashed var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    font-size: 12px;
  }
  .vm-btn {
    background: #0f172a;
    color: #fff;
    border: none;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .vm-btn:disabled { opacity: 0.45; cursor: not-allowed; }
</style>
</head>
<body>

<header>
  <div>
    <h1>Simulateur Visuel 5G Privée — Télé-opération de Grues Portuaires</h1>
    <div class="sub">ENSA Marrakech (5G AND BEYOND) &bull; Open5GS + UERANSIM + QoS Linux <code>tc</code> HTB sur <code>vh2</code> &bull; Données réelles Campagne T2</div>
  </div>
  <div id="modePill" class="pill">Données mesurées AWS EC2 (T2)</div>
</header>

<main>
  <!-- LEFT: VISUAL ANIMATION -->
  <section class="card">
    <div class="card-title">
      <span>1. Illustration temps réel : Grue &harr; Réseau 5G &harr; Goulot <code>vh2</code></span>
      <span id="craneStatusText" style="font-size:12px; font-weight:700;"></span>
    </div>

    <div class="controls-bar">
      <div>
        <span class="label-sm">Scénario :</span>
        <div class="btn-group" id="scBtns">
          <button data-sc="A">A — Session partagée</button>
          <button data-sc="B">B — Slicing seul</button>
          <button data-sc="C">C — Slicing + tc QoS</button>
        </div>
      </div>
      <div>
        <span class="label-sm">Capacité UL :</span>
        <div class="btn-group" id="capBtns">
          <button data-cap="25">25 Mbit/s</button>
          <button data-cap="50">50 Mbit/s</button>
          <button data-cap="100">100 Mbit/s</button>
        </div>
      </div>
    </div>

    <canvas id="sceneCanvas" width="760" height="430"></canvas>

    <div class="crane-controls">
      <div>
        <span class="label-sm">Piloter le chariot :</span>
        <button class="joy-btn" id="btnLeft">&larr; Gauche (Q/A)</button>
        <button class="joy-btn" id="btnStop">Stop</button>
        <button class="joy-btn" id="btnRight">Droite (D) &rarr;</button>
        <button class="joy-btn active" id="btnAuto">Auto-Patrouille</button>
      </div>
      <div class="legend">
        <span><span class="dot" style="background:#2563eb;"></span>Vidéo eMBB (<code>10.45.x.x</code>, 30 Mbit/s)</span>
        <span><span class="dot" style="background:#059669;"></span>Commandes URLLC (<code>10.46.x.x</code>, 100 o / 10 ms)</span>
        <span><span class="dot" style="background:#dc2626;"></span>Paquet retardé / perdu</span>
      </div>
    </div>
  </section>

  <!-- RIGHT: TELEMETRY & THRESHOLDS -->
  <section class="card">
    <div class="card-title">
      <span>2. Télémétrie KPI mesurée (3 grues &times; 2 caméras = 30 Mbit/s)</span>
    </div>

    <div class="kpi-grid">
      <div class="kpi-box">
        <div class="kpi-lbl">RTT Moyen URLLC</div>
        <div class="kpi-val" id="kpiRtt">--</div>
        <div class="kpi-sub" id="kpiRttSub">p95 : -- ms</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-lbl">Perte Commandes URLLC</div>
        <div class="kpi-val" id="kpiLoss">--</div>
        <div class="kpi-sub">Timeout 1000 ms (6000 paquets)</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-lbl">Débit Vidéo eMBB Reçu</div>
        <div class="kpi-val" id="kpiVideo" style="color:#2563eb;">--</div>
        <div class="kpi-sub" id="kpiVideoSub">Perte vidéo : -- %</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-lbl">Gigue / Charge CPU VM</div>
        <div class="kpi-val" id="kpiJitter" style="color:#0f172a;">--</div>
        <div class="kpi-sub" id="kpiCpuSub">CPU 2 vCPU : -- %</div>
      </div>
    </div>

    <div class="explain-box" id="explainBox"></div>

    <div class="card-title" style="margin-top:4px;"><span>3. Conformité aux seuils industriels</span></div>
    <div class="thresh-list">
      <div class="thresh-item">
        <span><strong>Ericsson</strong> (Aller simple &approx; RTT/2 &le; 15–25 ms)</span>
        <span class="badge" id="thEricsson">--</span>
      </div>
      <div class="thresh-item">
        <span><strong>Analysys Mason</strong> (Bout en bout &lt; 30 ms)</span>
        <span class="badge" id="thAnalysys">--</span>
      </div>
      <div class="thresh-item">
        <span><strong>PSA Singapour</strong> (Latence portuaire &le; 50 ms)</span>
        <span class="badge" id="thPsa">--</span>
      </div>
    </div>

    <div class="card-title" style="margin-top:6px;"><span>4. Oscilloscope RTT temps réel (ms)</span></div>
    <canvas id="chartCanvas" width="520" height="145"></canvas>

    <div class="vm-bar" id="vmBar">
      <span id="vmStatusText">Mode interactif local (données réelles <code>T2_summary.csv</code>).</span>
      <button class="vm-btn" id="vmRunBtn" disabled>Exécuter sur VM AWS</button>
    </div>
  </section>
</main>

<script>
let t2Rows = [];
let state = { scenario: "B", capacity: 25, vmAvailable: false };

// Crane physics (operator target vs delayed crane response)
let operatorTarget = 0.5;   // 0..1 along boom
let cranePos = 0.5;
let manualDir = 0;          // -1, 0, +1
let autoMode = true;
let cmdQueue = [];          // delayed commands in transit
let packets = [];           // animated network packets
let rttHistory = new Array(80).fill(3);
let lastPacketSpawn = 0;
let lastCmdTime = 0;

function getMetrics() {
  const row = t2Rows.find(r => r.scenario === state.scenario && r.capacity_ul_mbps === state.capacity);
  return row || t2Rows[0];
}

function updateUI() {
  const m = getMetrics();
  if (!m) return;

  // Buttons
  document.querySelectorAll("#scBtns button").forEach(b => {
    b.className = "";
    if (b.dataset.sc === state.scenario) {
      if (state.scenario === "C") b.className = "active-c";
      else if (m.urllc_loss_pct_mean > 1) b.className = "active-danger";
      else b.className = "active";
    }
  });
  document.querySelectorAll("#capBtns button").forEach(b => {
    b.className = Number(b.dataset.cap) === state.capacity ? "active" : "";
  });

  // KPI values
  const rttEl = document.getElementById("kpiRtt");
  rttEl.textContent = m.urllc_rtt_mean_ms.toFixed(2) + " ms";
  rttEl.className = "kpi-val " + (m.urllc_rtt_mean_ms > 30 ? "bad" : "ok");
  document.getElementById("kpiRttSub").textContent = "p95 : " + m.urllc_rtt_p95_ms.toFixed(2) + " ms";

  const lossEl = document.getElementById("kpiLoss");
  lossEl.textContent = m.urllc_loss_pct_mean.toFixed(2) + " %";
  lossEl.className = "kpi-val " + (m.urllc_loss_pct_mean > 0.5 ? "bad" : "ok");

  document.getElementById("kpiVideo").textContent = m.video_rx_mbps_mean.toFixed(2) + " Mbit/s";
  document.getElementById("kpiVideoSub").textContent = "Perte vidéo : " + m.video_loss_pct_mean.toFixed(2) + " %";

  document.getElementById("kpiJitter").textContent = m.urllc_jitter_ms.toFixed(2) + " ms";
  document.getElementById("kpiCpuSub").textContent = "CPU 2 vCPU : " + m.cpu_mean_pct.toFixed(1) + " %";

  // Thresholds
  const oneWay = m.urllc_rtt_mean_ms / 2;
  const okE = oneWay <= 25 && m.urllc_loss_pct_mean < 1;
  const okA = m.urllc_rtt_mean_ms < 30 && m.urllc_loss_pct_mean < 1;
  const okP = m.urllc_rtt_mean_ms <= 50 && m.urllc_loss_pct_mean < 1;
  setBadge("thEricsson", okE);
  setBadge("thAnalysys", okA);
  setBadge("thPsa", okP);

  // Crane status & explanation
  const statusEl = document.getElementById("craneStatusText");
  const expEl = document.getElementById("explainBox");
  if (state.capacity === 25 && (state.scenario === "A" || state.scenario === "B")) {
    statusEl.textContent = "CONGESTION CRITIQUE — Saccades & perte de commandes";
    statusEl.style.color = "#dc2626";
    expEl.innerHTML = state.scenario === "A"
      ? "<strong>Scénario A (25 Mbit/s) :</strong> Vidéo (30 Mbit/s demandés) et commandes partagent une seule session FIFO. La file sature : <strong>" + m.urllc_rtt_mean_ms.toFixed(1) + " ms</strong> de retard et <strong>" + m.urllc_loss_pct_mean.toFixed(1) + " %</strong> de commandes perdues."
      : "<strong>Scénario B (25 Mbit/s) :</strong> Deux <em>Network Slices</em> (<code>SST 1</code> / <code>SST 2</code>) sont déclarés, mais sans <code>tc</code>, les paquets se mélangent en FIFO sur <code>vh2</code>. Résultat identique à A : <strong>" + m.urllc_rtt_mean_ms.toFixed(1) + " ms</strong> de RTT et <strong>" + m.urllc_loss_pct_mean.toFixed(1) + " %</strong> de perte.";
  } else if (state.scenario === "C" && state.capacity === 25) {
    statusEl.textContent = "PRIORITÉ URLLC ACTIVE — Pilotage fluide en temps réel";
    statusEl.style.color = "#059669";
    expEl.innerHTML = "<strong>Scénario C (25 Mbit/s + <code>tc</code> HTB sur <code>vh2</code>) :</strong> La classe <code>1:10 (prio 1)</code> fait passer les commandes URLLC devant la vidéo (<code>1:20 prio 2</code>). Le RTT chute de <strong>99,5 %</strong> à <strong>" + m.urllc_rtt_mean_ms.toFixed(2) + " ms</strong> avec <strong>0,00 %</strong> de perte, tout en gardant <strong>" + m.video_rx_mbps_mean.toFixed(2) + " Mbit/s</strong> de vidéo.";
  } else {
    statusEl.textContent = "HORS CONGESTION (Capacité " + state.capacity + " Mbit/s > 30 Mbit/s vidéo)";
    statusEl.style.color = "#059669";
    expEl.innerHTML = "<strong>Capacité " + state.capacity + " Mbit/s :</strong> Le lien montant est supérieur à la demande vidéo (30 Mbit/s). Aucune file d'attente ne se forme : les trois scénarios restent sous <strong>3,5 ms</strong> avec <strong>0 %</strong> de perte.";
  }
}

function setBadge(id, ok) {
  const el = document.getElementById(id);
  el.textContent = ok ? "CONFORME" : "HORS SEUIL";
  el.className = "badge " + (ok ? "pass" : "fail");
}

function stepSimulation(ts) {
  const m = getMetrics();
  if (!m) { requestAnimationFrame(stepSimulation); return; }

  // 1. Update operator target
  if (autoMode) {
    operatorTarget = 0.5 + 0.38 * Math.sin(ts * 0.0012);
  } else {
    operatorTarget = Math.max(0.08, Math.min(0.92, operatorTarget + manualDir * 0.007));
  }

  // 2. Send delayed command every 30ms for visual fidelity
  if (ts - lastCmdTime > 35) {
    lastCmdTime = ts;
    const lost = Math.random() * 100 < m.urllc_loss_pct_mean;
    if (!lost) {
      const visualDelay = Math.min(850, m.urllc_rtt_mean_ms * 1.4);
      cmdQueue.push({ deliverAt: ts + visualDelay, target: operatorTarget });
    }
    // Oscilloscope sample
    const sample = Math.max(0.5, m.urllc_rtt_mean_ms + (Math.random() - 0.5) * m.urllc_jitter_ms * 3.5);
    rttHistory.push(sample);
    if (rttHistory.length > 80) rttHistory.shift();
  }

  // Apply delivered commands to physical crane
  while (cmdQueue.length && cmdQueue[0].deliverAt <= ts) {
    const cmd = cmdQueue.shift();
    cranePos += (cmd.target - cranePos) * 0.55;
  }

  // 3. Spawn network packets
  if (ts - lastPacketSpawn > 75) {
    lastPacketSpawn = ts;
    const congested = m.urllc_loss_pct_mean > 1;
    // Video eMBB packet
    packets.push({
      type: "embb",
      x: 130,
      speed: congested ? 2.1 : 3.6,
      dropped: state.capacity === 25 && Math.random() < 0.19,
      delayed: false,
    });
    // URLLC command packet
    const uLost = Math.random() * 100 < m.urllc_loss_pct_mean;
    packets.push({
      type: "urllc",
      x: 130,
      speed: (state.scenario !== "C" && congested) ? 1.5 : 4.6,
      dropped: uLost,
      delayed: state.scenario !== "C" && congested,
    });
  }

  packets.forEach(p => {
    // Slow down at vh2 bottleneck (x ~ 465..565) if congested and not prioritized
    if (p.x > 430 && p.x < 540 && p.delayed) p.x += p.speed * 0.55;
    else p.x += p.speed;
  });
  packets = packets.filter(p => p.x < 680 && !(p.dropped && p.x > 490));

  drawScene(m, ts);
  drawChart(m);
  requestAnimationFrame(stepSimulation);
}

function drawScene(m, ts) {
  const c = document.getElementById("sceneCanvas");
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);

  const congested = m.urllc_loss_pct_mean > 1;

  // TOP: PORT CRANE ILLUSTRATION
  ctx.fillStyle = "#e2e8f0";
  ctx.fillRect(16, 14, 728, 175);
  ctx.strokeStyle = "#cbd5e1";
  ctx.strokeRect(16, 14, 728, 175);

  ctx.fillStyle = "#334155";
  ctx.font = "bold 12px Segoe UI";
  ctx.fillText("QUAI PORTUAIRE — GRUE STS TÉLÉ-OPÉRÉE", 28, 34);

  // Crane tower & boom
  ctx.strokeStyle = "#1e293b";
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(90, 175);
  ctx.lineTo(105, 55);
  ctx.lineTo(130, 55);
  ctx.lineTo(145, 175);
  ctx.moveTo(65, 65);
  ctx.lineTo(540, 65);
  ctx.stroke();
  ctx.lineWidth = 1;

  // Ghost target (where operator wants the crane)
  const minX = 160, maxX = 505;
  const opX = minX + operatorTarget * (maxX - minX);
  const crX = minX + cranePos * (maxX - minX);

  ctx.strokeStyle = "#94a3b8";
  ctx.setLineDash([4, 3]);
  ctx.strokeRect(opX - 16, 68, 32, 16);
  ctx.setLineDash([]);
  ctx.fillStyle = "#64748b";
  ctx.font = "10.5px Segoe UI";
  ctx.fillText("Consigne opérateur", opX - 42, 56);

  // Actual crane trolley & container
  ctx.fillStyle = congested ? "#dc2626" : "#059669";
  ctx.fillRect(crX - 18, 67, 36, 18);
  ctx.strokeStyle = "#0f172a";
  ctx.beginPath();
  ctx.moveTo(crX, 85);
  ctx.lineTo(crX, 130);
  ctx.stroke();
  // Container
  ctx.fillStyle = "#1d4ed8";
  ctx.fillRect(crX - 24, 130, 48, 24);
  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 9.5px Segoe UI";
  ctx.fillText("CONTENEUR", crX - 22, 145);

  // Control room box on top-right
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(575, 42, 155, 132);
  ctx.strokeStyle = "#475569";
  ctx.strokeRect(575, 42, 155, 132);
  ctx.fillStyle = "#0f172a";
  ctx.font = "bold 11.5px Segoe UI";
  ctx.fillText("Salle de contrôle", 590, 62);
  ctx.font = "11px Consolas";
  ctx.fillStyle = "#475569";
  ctx.fillText("netns salle_controle", 588, 78);
  ctx.fillText("IP: 10.200.0.12", 588, 94);
  ctx.fillStyle = congested ? "#dc2626" : "#059669";
  ctx.font = "bold 11.5px Segoe UI";
  ctx.fillText(congested ? "RTT: " + m.urllc_rtt_mean_ms.toFixed(0) + " ms (LAG!)" : "RTT: " + m.urllc_rtt_mean_ms.toFixed(2) + " ms (OK)", 588, 122);
  ctx.fillStyle = "#2563eb";
  ctx.fillText("Vidéo: " + m.video_rx_mbps_mean.toFixed(1) + " Mbit/s", 588, 142);

  // BOTTOM: 5G PIPELINE & VH2 BOTTLENECK
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(16, 204, 728, 212);
  ctx.strokeStyle = "#cbd5e1";
  ctx.strokeRect(16, 204, 728, 212);

  ctx.fillStyle = "#334155";
  ctx.font = "bold 12px Segoe UI";
  ctx.fillText("CHAÎNE 5G SA & GOULOT D'ÉTRANGLEMENT LINUX tc (INTERFACE vh2)", 28, 224);

  // Network nodes
  const nodes = [
    { x: 32,  w: 105, title: "Grue (UE)", sub: state.scenario === "A" ? "1 PDU partagée" : "eMBB + URLLC" },
    { x: 168, w: 105, title: "gNB (RAN)", sub: "UERANSIM NR" },
    { x: 304, w: 105, title: "Cœur UPF", sub: "Open5GS GTP-U" },
    { x: 440, w: 145, title: "vh2 (" + state.capacity + " Mbit/s)", sub: state.scenario === "C" ? "HTB prio 1:10 / 1:20" : "FIFO sans priorité" },
    { x: 616, w: 112, title: "Récepteurs", sub: "iperf3 + cmd_client" }
  ];

  // Connecting lanes
  ctx.strokeStyle = "#cbd5e1";
  ctx.lineWidth = 14;
  ctx.beginPath();
  ctx.moveTo(135, 290);
  ctx.lineTo(620, 290);
  ctx.moveTo(135, 345);
  ctx.lineTo(620, 345);
  ctx.stroke();
  ctx.lineWidth = 1;

  // Lane labels
  ctx.fillStyle = "#2563eb";
  ctx.font = "bold 10.5px Segoe UI";
  ctx.fillText("Voie eMBB (10.45.x.x)", 150, 276);
  ctx.fillStyle = "#059669";
  ctx.fillText(state.scenario === "A" ? "Commandes (même tunnel)" : "Voie URLLC (10.46.x.x)", 150, 331);

  // Animated packets
  packets.forEach(p => {
    const y = (p.type === "embb" || state.scenario === "A") ? 290 : 345;
    if (p.type === "embb") {
      ctx.fillStyle = p.dropped ? "#f87171" : "#2563eb";
      ctx.fillRect(p.x - 6, y - 5, 12, 10);
    } else {
      ctx.fillStyle = (p.dropped || p.delayed) ? "#dc2626" : "#059669";
      ctx.beginPath();
      ctx.arc(p.x, y + (state.scenario === "A" ? 4 : 0), 5.5, 0, Math.PI * 2);
      ctx.fill();
    }
  });

  // Draw nodes on top
  nodes.forEach((n, idx) => {
    const isVh2 = idx === 3;
    ctx.fillStyle = isVh2 ? (state.scenario === "C" ? "#ecfdf5" : (congested ? "#fef2f2" : "#f8fafc")) : "#f8fafc";
    ctx.fillRect(n.x, 245, n.w, 145);
    ctx.strokeStyle = isVh2 ? (state.scenario === "C" ? "#059669" : (congested ? "#dc2626" : "#475569")) : "#94a3b8";
    ctx.lineWidth = isVh2 ? 2 : 1;
    ctx.strokeRect(n.x, 245, n.w, 145);
    ctx.lineWidth = 1;

    ctx.fillStyle = "#0f172a";
    ctx.font = "bold 11.5px Segoe UI";
    ctx.fillText(n.title, n.x + 8, 265);
    ctx.fillStyle = "#475569";
    ctx.font = "10.5px Segoe UI";
    ctx.fillText(n.sub, n.x + 8, 281);

    if (isVh2) {
      // Draw HTB / FIFO queue bars inside vh2
      if (state.scenario === "C") {
        ctx.fillStyle = "#059669";
        ctx.fillRect(n.x + 10, 305, 125, 22);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 10px Segoe UI";
        ctx.fillText("1:10 URLLC (prio 1) OK", n.x + 16, 320);

        ctx.fillStyle = "#2563eb";
        ctx.fillRect(n.x + 10, 336, 125, 22);
        ctx.fillStyle = "#ffffff";
        ctx.fillText("1:20 eMBB (prio 2)", n.x + 16, 351);
      } else {
        const fillW = congested ? 125 : 42;
        ctx.fillStyle = "#e2e8f0";
        ctx.fillRect(n.x + 10, 315, 125, 28);
        ctx.fillStyle = congested ? "#dc2626" : "#64748b";
        ctx.fillRect(n.x + 10, 315, fillW, 28);
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold 10.5px Segoe UI";
        ctx.fillText(congested ? "FILE SATURÉE (DROP!)" : "File FIFO fluide", n.x + 16, 333);
      }
    }
  });
}

function drawChart(m) {
  const c = document.getElementById("chartCanvas");
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);

  const maxY = Math.max(60, m.urllc_rtt_p95_ms * 1.15);
  const padL = 38, padR = 10, padT = 12, padB = 18;
  const w = c.width - padL - padR;
  const h = c.height - padT - padB;

  const yOf = val => padT + h - Math.min(1, val / maxY) * h;

  // Threshold lines (30ms Analysys, 50ms PSA)
  [30, 50].forEach((th, i) => {
    const y = yOf(th);
    ctx.strokeStyle = i === 0 ? "#d97706" : "#dc2626";
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(c.width - padR, y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.font = "10px Segoe UI";
    ctx.fillText(th + " ms", 4, y + 3);
  });

  // RTT trace
  ctx.strokeStyle = m.urllc_rtt_mean_ms > 30 ? "#dc2626" : "#059669";
  ctx.lineWidth = 2;
  ctx.beginPath();
  rttHistory.forEach((v, i) => {
    const x = padL + (i / (rttHistory.length - 1)) * w;
    const y = yOf(v);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.lineWidth = 1;
}

// Event bindings
document.querySelectorAll("#scBtns button").forEach(b => {
  b.onclick = () => { state.scenario = b.dataset.sc; updateUI(); };
});
document.querySelectorAll("#capBtns button").forEach(b => {
  b.onclick = () => { state.capacity = Number(b.dataset.cap); updateUI(); };
});

document.getElementById("btnLeft").onclick = () => { autoMode = false; manualDir = -1; setJoyActive("btnLeft"); };
document.getElementById("btnStop").onclick = () => { autoMode = false; manualDir = 0; setJoyActive("btnStop"); };
document.getElementById("btnRight").onclick = () => { autoMode = false; manualDir = 1; setJoyActive("btnRight"); };
document.getElementById("btnAuto").onclick = () => { autoMode = true; manualDir = 0; setJoyActive("btnAuto"); };

function setJoyActive(id) {
  ["btnLeft", "btnStop", "btnRight", "btnAuto"].forEach(k => {
    document.getElementById(k).classList.toggle("active", k === id);
  });
}

window.addEventListener("keydown", e => {
  if (e.key === "ArrowLeft" || e.key.toLowerCase() === "a" || e.key.toLowerCase() === "q") {
    autoMode = false; manualDir = -1; setJoyActive("btnLeft");
  } else if (e.key === "ArrowRight" || e.key.toLowerCase() === "d") {
    autoMode = false; manualDir = 1; setJoyActive("btnRight");
  } else if (e.key === " ") {
    autoMode = false; manualDir = 0; setJoyActive("btnStop");
  }
});

document.getElementById("vmRunBtn").onclick = async () => {
  const btn = document.getElementById("vmRunBtn");
  const statusEl = document.getElementById("vmStatusText");
  btn.disabled = true;
  statusEl.textContent = "Lancement sur la VM AWS...";
  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario: state.scenario, capacity: state.capacity })
    });
    const startOut = await res.json();
    if (!startOut.ok) {
      statusEl.textContent = startOut.message || "Impossible de lancer.";
      btn.disabled = false;
      return;
    }
    const timer = setInterval(async () => {
      try {
        const sres = await fetch("/api/run/status");
        const st = await sres.json();
        if (st.running) {
          statusEl.textContent = st.phase + " (" + st.elapsed_s + " s)";
          return;
        }
        clearInterval(timer);
        btn.disabled = false;
        statusEl.textContent = st.message || "Terminé.";
        if (st.metrics) {
          const idx = t2Rows.findIndex(r => r.scenario === st.metrics.scenario && r.capacity_ul_mbps === st.metrics.capacity_ul_mbps);
          if (idx >= 0) t2Rows[idx] = st.metrics;
          else t2Rows.push(st.metrics);
          document.getElementById("modePill").textContent = "Mesure VM Live (" + st.metrics.run_id + ")";
          updateUI();
        }
      } catch (e) {
        clearInterval(timer);
        btn.disabled = false;
        statusEl.textContent = "Erreur polling : " + e;
      }
    }, 1500);
  } catch (err) {
    statusEl.textContent = "Erreur VM : " + err;
    btn.disabled = false;
  }
};

async function init() {
  const res = await fetch("/api/data");
  const data = await res.json();
  t2Rows = data.t2;
  state.vmAvailable = data.vm_available;
  if (state.vmAvailable) {
    document.getElementById("modePill").textContent = "VM AWS Détectée (Mode Live prêt)";
    document.getElementById("modePill").classList.add("live");
    document.getElementById("vmRunBtn").disabled = false;
    document.getElementById("vmStatusText").textContent = "VM AWS prête : vous pouvez lancer un essai réel.";
  }
  updateUI();
  requestAnimationFrame(stepSimulation);
}
init();
</script>
</body>
</html>
"""


class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/data":
            self._send_json({
                "t2": load_t2_data(),
                "vm_available": VM_RUN_EXP.exists() and VM_T2_CFG.exists(),
            })
        elif self.path == "/api/run/status":
            with LIVE_LOCK:
                snap = dict(LIVE_STATE)
                if snap["running"]:
                    snap["elapsed_s"] = int(time.time() - snap["started_at"])
            self._send_json(snap)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/run":
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length) or "{}")
            sc = str(req.get("scenario", "C")).lower()
            cap = int(req.get("capacity", 25))
            cfg = VM_T2_CFG / f"scenario_{sc}_cap{cap}.yaml"
            if not (VM_RUN_EXP.exists() and cfg.exists()):
                self._send_json({"ok": False, "message": "Script VM non présent en local."}, 400)
                return
            with LIVE_LOCK:
                if LIVE_STATE["running"]:
                    self._send_json({"ok": False, "message": "Un essai est déjà en cours."}, 409)
                    return
                LIVE_STATE.update({
                    "running": True,
                    "phase": "Initialisation...",
                    "started_at": time.time(),
                    "elapsed_s": 0,
                    "scenario": sc.upper(),
                    "capacity": cap,
                    "ok": None,
                    "message": "",
                    "metrics": None,
                })
            threading.Thread(target=run_vm_worker, args=(sc, cap, cfg), daemon=True).start()
            self._send_json({"ok": True, "message": "Démarré."})
        else:
            self.send_error(404)


def main():
    parser = argparse.ArgumentParser(description="Démonstrateur visuel 5G Grues Portuaires")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), DemoHandler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Démonstrateur 5G prêt sur {url} (Ctrl+C pour arrêter)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
        server.server_close()


if __name__ == "__main__":
    main()
