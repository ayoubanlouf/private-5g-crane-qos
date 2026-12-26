# Private 5G Standalone QoS Testbed for Port Crane Teleoperation

![5G SA](https://img.shields.io/badge/5G-Standalone%20(SA)-0f172a?style=flat-square)
![Open5GS](https://img.shields.io/badge/Core-Open5GS%202.8.0-2563eb?style=flat-square)
![UERANSIM](https://img.shields.io/badge/RAN-UERANSIM-059669?style=flat-square)
![QoS](https://img.shields.io/badge/QoS-Linux%20tc%20HTB-334155?style=flat-square)
![License](https://img.shields.io/badge/Academic-ENSA%20Marrakech-475569?style=flat-square)

An end-to-end **5G Standalone (SA)** software testbed evaluating **Network Slicing** and **Linux `tc` HTB IP prioritization** under uplink congestion for remote-controlled port cranes, developed for the **5G AND BEYOND** module at **ENSA Marrakech** (RSSP).

> **Headline Finding:** On a software 5G testbed (Open5GS + UERANSIM), logical Network Slicing alone (**Scenario B**) still fails under 25 Mbit/s uplink congestion (**402.82 ms** mean RTT, **24.25%** command loss) because both slices contend in the same Linux interface queue. Adding Linux `tc` HTB prioritization on `vh2` (**Scenario C**) cuts mean RTT by **99.5%** to **2.18 ms** (`p95: 6.38 ms`) with **0.00% packet loss**, meeting all three industrial benchmarks (Ericsson, Analysys Mason, and PSA Singapore) while preserving **23.95 Mbit/s** of video throughput.

---

## Architecture & Network Slicing

```
┌───────────────────────────┐      ┌───────────────┐      ┌──────────────────────┐      ┌──────────────────────────┐      ┌───────────────────────┐
│   Port Crane (nr-ue)      │      │ gNB (UERANSIM)│      │ 5G Core (Open5GS)    │      │ Bottleneck (vh2)         │      │ Control Room (netns)  │
│                           │      │               │      │                      │      │                          │      │                       │
│ • eMBB Video (10.45.x.x)  ├─────►│  SST 1/000001 ├─────►│ UPF (ogstun)         ├─────►│ tc HTB (25/50/100 Mbps)  ├─────►│ iperf3 -s (5201..12)  │
│ • URLLC Cmd  (10.46.x.x)  ├─────►│  SST 2/000002 ├─────►│ UPF (ogstun2)        ├─────►│  ├─ 1:10 URLLC (prio 1)  ├─────►│ cmd_client.py (10 ms) │
└───────────────────────────┘      └───────────────┘      └──────────────────────┘      │  └─ 1:20 eMBB  (prio 2)  │      └───────────────────────┘
                                                                                         └──────────────────────────┘
```

| Slice | S-NSSAI | DNN | Subnet | 5QI / ARP | Traffic Profile |
|---|---|---|---|---|---|
| **eMBB** (Video) | `SST 1`, `SD 000001` | `embb` | `10.45.0.0/16` | `5QI 9` / `ARP 8` | `iperf3` UDP camera streams (5–10 Mbit/s per camera) |
| **URLLC** (Control) | `SST 2`, `SD 000002` | `urllc` | `10.46.0.0/16` | `5QI 5` / `ARP 1` | 100-byte UDP commands every 10 ms (`time.monotonic_ns()`) |

### Evaluated Scenarios
- **Scenario A (Shared Baseline):** Single PDU session for video and commands, capped uplink without priority.
- **Scenario B (Logical Slicing Only):** Separate `embb` and `urllc` PDU sessions, capped uplink without `tc` priority.
- **Scenario C (Slicing + Linux `tc` QoS):** Separate PDU sessions + HTB `1:10` (`prio 1`, URLLC `10.46.0.0/16`) over `1:20` (`prio 2`, eMBB `10.45.0.0/16`) on `vh2`.

---

## Key Experimental Results (Campaign T2 — 3 Cranes, 30 Mbit/s Video Demand)

| Uplink Cap | Scenario | Video RX (Mbit/s) | URLLC RTT Mean (ms) | URLLC RTT p95 (ms) | URLLC Loss (%) | Industrial Benchmarks |
|---|---|---:|---:|---:|---:|---|
| **25 Mbit/s** | **A** (Shared) | 24.03 | 401.89 | 413.90 | 22.72 % | Fails all 3 thresholds |
| **25 Mbit/s** | **B** (Slicing only) | 24.03 | 402.82 | 414.55 | 24.25 % | Fails all 3 thresholds |
| **25 Mbit/s** | **C** (Slicing + `tc`) | 23.95 | **2.18** | **6.38** | **0.00 %** | **Passes Ericsson / Analysys / PSA** |
| **50 Mbit/s** | A / B / C | 30.00 | 3.25 / 3.37 / **2.68** | 7.97 / 8.29 / **6.91** | 0.00 % | Passes all 3 |
| **100 Mbit/s** | A / B / C | 30.00 | 3.01 / 3.28 / **2.84** | 7.28 / 8.11 / **7.11** | 0.00 % | Passes all 3 |

<p align="center">
  <img src="figures/p547/T2/T2_urllc_rtt_mean_ms.png" width="48%" alt="T2 Mean RTT" />
  <img src="figures/p547/T2/T2_urllc_loss_percent.png" width="48%" alt="T2 URLLC Loss" />
</p>

*(Across all three campaigns **T1** [1–5 cranes], **T2** [25/50/100 Mbit/s], and **T3** [2×5, 4×5, 2×10 Mbit/s], 90 matrix entries / 81 unique runs were automated and audited.)*

---

## Interactive Visual Demonstrator (`demo_app.py`)

Run the self-contained Python visual simulator locally (zero external dependencies) to steer the virtual crane, toggle **Scenarios A / B / C** at **25 / 50 / 100 Mbit/s**, and watch the `vh2` bottleneck queue and RTT oscilloscope react in real time using the measured `T2_summary.csv` data:

```bash
python demo_app.py
```

Open `http://127.0.0.1:8080` in your browser. *(When executed on the AWS VM with Open5GS/UERANSIM running, the UI also enables live experiment execution via `/api/run`.)*

---

## Project Report & Documentation

- **Full Technical Report (43 pages, FR):** [`docs/Rapport_Projet_5G_Grues_Portuaires.pdf`](docs/Rapport_Projet_5G_Grues_Portuaires.pdf)

---

## Repository Structure

```text
private-5g-crane-qos/
├── demo_app.py          # Interactive visual crane & 5G QoS web simulator (standalone Python)
├── infra/               # AWS EC2 provisioning, Open5GS 2.8.0 config, salle_controle netns
├── ran/                 # UERANSIM gNB/UE configs, start_cranes.sh, healthcheck.sh
├── embb/                # eMBB iperf3 video traffic generators & Campaign T3
├── urllc/               # URLLC UDP generator (cmd_client/server.py), tc_apply.sh & Campaign T2
├── orchestration/       # Automated A/B/C experiment runner & Campaign T1
├── analysis/            # KPI parsers, unit tests, P5-46 audit & P5-47 plotting pipeline
├── figures/             # Generated KPI plots (T1, T2, T3)
├── results/             # Consolidated CSVs and statistical summaries
└── docs/                # Final 43-page project report & slice documentation
```

---

## Team & Attribution

- **Module:** 5G AND BEYOND — **ENSA Marrakech** (Filière RSSP, 2026–2027)
- **Supervisor:** Pr. ELASSALI Raja

| Role | Member | Scope |
|---|---|---|
| **M1** | Soufiane Laghzaoui | AWS EC2 infrastructure, Open5GS 2.8.0 core, `salle_controle` netns |
| **M2** | Maroua Ettouri | UERANSIM gNB/UE, multi-PDU slicing, NGAP/GTP-U validation |
| **M3** | Khaoula Driouich | eMBB video traffic (`iperf3`) & Campaign T3 |
| **M4** | **Ayoub Anlouf** | URLLC command generator (`cmd_client`/`server.py`), Linux `tc` HTB QoS (`tc_apply.sh`), Campaign T2 & `demo_app.py` |
| **M5** | Amine Laghaout | End-to-end orchestration, KPI parsing, Campaign T1 & P5-46/P5-47 pipeline |
