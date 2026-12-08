import json
from pathlib import Path
from prometheus_client import Counter, Gauge
from sqlalchemy import text

from app.core.config import settings

ERROR_COUNT = Counter(
    "gridsense_http_errors_total",
    "Total HTTP error responses",
    ["service", "status_class", "code"],
)

DEPENDENCY_UP = Gauge(
    "gridsense_dependency_up",
    "Dependency reachability (1=up, 0=down)",
    ["dependency"],
)

ANOMALY_PR_AUC = Gauge(
    "gridsense_anomaly_pr_auc",
    "Anomaly detection CV PR-AUC by model version",
    ["model_version"],
)


def load_model_metadata() -> dict:
    meta_path = Path(settings.anomaly_model_dir) / "model_metadata.json"
    if meta_path.exists():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def refresh_anomaly_gauges(db_engine) -> None:
    pg_ok = False
    try:
        with db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            pg_ok = True
    except Exception:
        pg_ok = False
    DEPENDENCY_UP.labels(dependency="postgres").set(1 if pg_ok else 0)

    meta = load_model_metadata()
    mv = meta.get("model_version", settings.model_version)
    cv_pr_auc = meta.get("cv_pr_auc")
    if cv_pr_auc is not None:
        ANOMALY_PR_AUC.labels(model_version=mv).set(float(cv_pr_auc))
    else:
        ANOMALY_PR_AUC.labels(model_version=mv).set(0.0)
