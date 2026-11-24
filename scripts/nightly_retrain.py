"""Nightly retraining + coverage drift monitor for the dispatch models.

By default this always rebuilds the models once per run and records a drift
check before and after. Use ``--skip-if-stable`` to make retraining conditional
on p50/p90 coverage or feature drift, and ``--dry-run`` to only monitor.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import monitoring  # noqa: E402
from src.config import NIGHTLY_LOG  # noqa: E402
from scripts.build_all import run_pipeline  # noqa: E402


def _log(message: str) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    line = f"{stamp}  {message}"
    NIGHTLY_LOG.parent.mkdir(parents=True, exist_ok=True)
    with NIGHTLY_LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    print(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-if-stable", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true", help="retrain even with --skip-if-stable")
    args = parser.parse_args()

    before = monitoring.compute_drift(run_reason="nightly_pre_check")
    _log(
        f"pre-check: source={before['source']}, rows={before['rows']}, "
        f"retrain_flag={before['retrain_recommended']}"
    )

    if args.dry_run:
        _log("dry run: monitoring only, models unchanged")
        return

    if args.skip_if_stable and not args.force and not before["retrain_recommended"]:
        _log("skipped rebuild: no coverage or feature drift")
        return

    result = run_pipeline()
    after = monitoring.compute_drift(run_reason="nightly_post_check")
    calibration = result["calibration"]
    _log(
        "retrained: models=5, "
        f"calibrated_stores={len(calibration)}, "
        f"mean_buffer={calibration['recommended_buffer_min'].mean():.2f}, "
        f"post_check_retrain_flag={after['retrain_recommended']}"
    )


if __name__ == "__main__":
    main()
