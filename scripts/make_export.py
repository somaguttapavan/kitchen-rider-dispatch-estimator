"""Package a clean deliverable ZIP without caches or secrets."""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZIP_PATH = ROOT.parent / "Kitchen_Dispatch_Estimator.zip"
TOP = "kitchen"

EXCLUDED_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"}
EXCLUDED_SUFFIXES = (".pyc", ".part", ".log")
EXCLUDED_FILES = {".env", ".DS_Store", "Thumbs.db", ZIP_PATH.name}


def main() -> None:
    files = [
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and not any(part in EXCLUDED_DIRS for part in path.relative_to(ROOT).parts)
        and path.name not in EXCLUDED_FILES
        and not path.name.endswith(EXCLUDED_SUFFIXES)
    ]
    started = time.perf_counter()
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path in sorted(files):
            archive.write(path, str(Path(TOP) / path.relative_to(ROOT)))
    with zipfile.ZipFile(ZIP_PATH) as archive:
        bad = archive.testzip()
        names = archive.namelist()
    print(f"ZIP: {ZIP_PATH} ({ZIP_PATH.stat().st_size / 1e6:.1f} MB, {len(names)} files)")
    print(f"Integrity: {bad or 'OK'}; seconds: {time.perf_counter() - started:.1f}")
    print(".env in zip:", any(name.endswith("/.env") for name in names))
    print("top-level consistent:", all(name.startswith(TOP + "/") for name in names))
    for required in (
        "README.md", "POS_EVENT_SCHEMA.md", "streamlit_app.py",
        "sql/02_active_orders_window.sql", "sql/04_pos_views.sql",
        "data/raw/Banglore_traffic_Dataset.csv",
        "data/processed/rider_gps_pings.csv",
        "models/prep_p50.joblib", "models/rider_eta_gps_p50.joblib",
        "models/packing_buffer_calibration.csv", "results/drift_report.csv",
        "scripts/nightly_retrain.py", "scripts/install_nightly_task.ps1",
    ):
        print(f"  {required}: {f'{TOP}/{required}' in names}")


if __name__ == "__main__":
    main()
