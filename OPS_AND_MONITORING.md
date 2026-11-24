# Operations and monitoring runbook

## Nightly job

`scripts/nightly_retrain.py` performs a drift check, rebuilds the five models,
recalibrates the per-kitchen buffers, rebuilds SQLite/Power BI exports, then
re-checks drift. It appends every outcome to `results/nightly_retrain.log`.

| Command | Behaviour |
|---|---|
| `python scripts/nightly_retrain.py` | Default: pre-check drift, always retrain, post-check drift |
| `python scripts/nightly_retrain.py --skip-if-stable` | Retrain only if drift was detected |
| `python scripts/nightly_retrain.py --dry-run` | Monitor only; no artifacts are changed |
| `python scripts/nightly_retrain.py --force` | Force retrain even with `--skip-if-stable` |

Windows scheduling (installs but does not immediately run):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_nightly_task.ps1
```

For Linux/macOS cron, use e.g. `0 2 * * * cd /path/to/kitchen && python scripts/nightly_retrain.py`.

## Drift rules

`src/monitoring.py` writes `results/drift_report.csv` and appends a row to
`results/drift_history.csv` on every run.

| Check | Reference | Alert threshold |
|---|---|---:|
| Feature distribution PSI | training-period bins | > 0.20 |
| Prep p50 coverage | 0.50 | abs drift > 0.05 |
| Prep p90 coverage | 0.90 | abs drift > 0.05 |
| Rider ETA coverage | 0.50 | abs drift > 0.08 |

The monitor prefers `v_pos_orders` when at least 100 live POS orders exist.
Below that volume the sample is too small for a stable PSI, so it falls back to
the most recent 30 days of historical orders and records the source in the
history row.

## What happens when drift is detected

1. The nightly job rebuilds `orders.csv`, GPS pings and the training frame from
   the real traffic source.
2. All five quantile models are refit on the same chronological split.
3. The packing buffer is revalidated per kitchen from the new held-out window.
4. SQLite and the Power BI CSVs are regenerated. Existing POS rows are backed
   up before the rebuild and restored afterwards.
5. A post-retrain drift check is written to the history file.

## Files

| Path | Purpose |
|---|---|
| `results/drift_baseline.json` | reference feature bins and coverage targets |
| `results/drift_report.csv` | one row per feature/coverage check in the latest run |
| `results/drift_history.csv` | one row per monitoring run |
| `results/nightly_retrain.log` | human-readable schedule/execution log |
| `models/packing_buffer_calibration.csv` | current buffer for each store |

## Caveat

Historical outcomes and GPS trails are simulated from real traffic. Drift
alerts on that layer measure pipeline/stability behaviour. Once live POS order
volume exceeds the 100-row floor, coverage drift becomes a genuine production
quality signal.
