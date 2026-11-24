"""Project-wide paths, constants, and model feature contracts."""

from __future__ import annotations

from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]
_ENV_FILE = ROOT / ".env"
if _ENV_FILE.exists():
    for _line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _key, _value = _line.split("=", 1)
            os.environ.setdefault(_key.strip(), _value.strip().strip('"\' '))
POSTGRES_URL = os.getenv("POSTGRES_URL", "").strip()

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
DB_DIR = DATA_DIR / "db"
POWERBI_DIR = DATA_DIR / "powerbi"

MODELS_DIR = ROOT / "models"
SQL_DIR = ROOT / "sql"
APP_PAGES_DIR = ROOT / "app_pages"
RESULTS_DIR = ROOT / "results"

TRAFFIC_CSV = RAW_DIR / "Banglore_traffic_Dataset.csv"
ORDERS_CSV = PROCESSED_DIR / "orders.csv"
PREDICTIONS_CSV = PROCESSED_DIR / "predictions.csv"
TRAINING_ORDERS_CSV = PROCESSED_DIR / "training_orders.csv"
GPS_PINGS_CSV = PROCESSED_DIR / "rider_gps_pings.csv"
DB_PATH = DB_DIR / "kitchen_dispatch.sqlite"
POS_INBOX_DIR = DATA_DIR / "pos_inbox"
POS_ARCHIVE_DIR = DATA_DIR / "pos_archive"
SAMPLE_POS_CSV = POS_INBOX_DIR / "sample_pos_events.csv"

METRICS_JSON = RESULTS_DIR / "metrics.json"
IMPORTANCE_CSV = RESULTS_DIR / "permutation_importance.csv"
CALIBRATION_CANDIDATES_CSV = RESULTS_DIR / "packing_buffer_candidates.csv"
DRIFT_REPORT_CSV = RESULTS_DIR / "drift_report.csv"
DRIFT_HISTORY_CSV = RESULTS_DIR / "drift_history.csv"
DRIFT_BASELINE_JSON = RESULTS_DIR / "drift_baseline.json"
NIGHTLY_LOG = RESULTS_DIR / "nightly_retrain.log"

METADATA_JSON = MODELS_DIR / "model_metadata.json"
CALIBRATION_CSV = MODELS_DIR / "packing_buffer_calibration.csv"

# The real Kaggle traffic CSV is already present on this machine. The first
# candidate is the project-local copy created by scripts/build_all.py.
SOURCE_TRAFFIC_CANDIDATES = (
    TRAFFIC_CSV,
    Path(
        r"C:\Users\DEll\OneDrive\Desktop\URBAN TRAFFIC FLOW & CONGESTION FORECASTING SYSTEM"
        r"\data\raw\india\Banglore_traffic_Dataset.csv"
    ),
    Path(
        r"C:\Users\DEll\AppData\Local\Temp\opencode\kaggle_cache\datasets"
        r"\preethamgouda\banglore-city-traffic-dataset\versions\1\Banglore_traffic_Dataset.csv"
    ),
)

RANDOM_SEED = 42

# One dark-store kitchen per real Bangalore area. Coordinates were geocoded
# with OpenStreetMap Nominatim (ODbL 1.0) during the source traffic study.
STORE_COORDS = {
    "Electronic City": (12.8487599, 77.6482530),
    "Hebbal": (13.0382184, 77.5919000),
    "Indiranagar": (12.9732913, 77.6404672),
    "Jayanagar": (12.9292731, 77.5824229),
    "Koramangala": (12.9357366, 77.6240810),
    "M.G. Road": (12.9727426, 77.6183958),
    "Whitefield": (12.9957428, 77.7579489),
    "Yeshwanthpur": (13.0176937, 77.5555009),
}
STORE_ID_TO_AREA = {
    f"BLR-{i:02d}": area for i, area in enumerate(sorted(STORE_COORDS), start=1)
}

WEATHER_CODE = {"Clear": 0, "Windy": 1, "Overcast": 2, "Fog": 3, "Rain": 4}
WEATHER_PREP_PENALTY = {"Clear": 0.0, "Windy": 1.2, "Overcast": 1.8, "Fog": 3.0, "Rain": 4.5}
WEATHER_RIDER_PENALTY = {"Clear": 0.0, "Windy": 1.0, "Overcast": 1.5, "Fog": 2.5, "Rain": 3.5}

# Minutes of packing/hand-off buffer reserved between "food ready" and the
# moment the rider should walk in.
PACKING_BUFFER_MIN = 1.5
# SQL live-queue window: 30 minutes, expressed in seconds for SQLite RANGE.
ACTIVE_WINDOW_SEC = 1800

BASE_FEATURES = [
    "store_code",
    "item_count",
    "queue_depth_at_arrival",
    "hour",
    "day_of_week",
    "is_peak",
    "congestion_level",
    "average_speed_kmh",
    "travel_time_index",
    "traffic_volume",
    "incident_reports",
    "road_capacity_utilization",
    "parking_usage",
    "weather_code",
    "roadwork_flag",
]

PREP_FEATURES = BASE_FEATURES + ["item_count_x_queue"]
RIDER_FEATURES = PREP_FEATURES + ["rider_distance_km"]
DISPATCH_FEATURES = RIDER_FEATURES

# Optional courier-telemetry features. They are derived only from rider GPS
# pings available at dispatch time, so the GPS ETA model can replace the
# area-level traffic columns used by the fallback rider model.
GPS_FEATURES = [
    "gps_recent_speed_kmh",
    "gps_eta_from_speed_min",
    "gps_speed_std_kmh",
    "gps_distance_to_store_km",
    "gps_pings_last_5m",
    "gps_heading_change_deg",
    "gps_dwell_ratio",
]
RIDER_GPS_FEATURES = [
    "store_code",
    "item_count",
    "queue_depth_at_arrival",
    "hour",
    "day_of_week",
    "is_peak",
    "weather_code",
    "roadwork_flag",
    "rider_distance_km",
] + GPS_FEATURES

MODEL_FILES = {
    "prep_p50": "prep_p50.joblib",
    "prep_p90": "prep_p90.joblib",
    "rider_eta_p50": "rider_eta_p50.joblib",
    "rider_eta_gps_p50": "rider_eta_gps_p50.joblib",
    "dispatch_p50": "dispatch_p50.joblib",
}

# Candidate range used by scripts/calibration.py when validating the hand-off
# buffer independently for each kitchen.
PACKING_BUFFER_CANDIDATES = [round(0.25 * i, 2) for i in range(25)]
MAX_PACKING_BUFFER_MIN = max(PACKING_BUFFER_CANDIDATES)

MODEL_PARAMS = {
    "learning_rate": 0.06,
    "max_iter": 350,
    "max_leaf_nodes": 31,
    "min_samples_leaf": 25,
    "l2_regularization": 1.0,
    "max_bins": 255,
    "early_stopping": True,
    "validation_fraction": 0.1,
    "n_iter_no_change": 25,
    "random_state": RANDOM_SEED,
}
