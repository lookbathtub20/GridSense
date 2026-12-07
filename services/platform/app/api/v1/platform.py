from datetime import datetime, timezone
import numpy as np
import httpx
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from app.core.config import settings
from app.core.security import require_role
from app.schemas.platform import (
    DriftItem,
    DriftReportOut,
    ModelItem,
    ModelListOut,
    PipelineRun,
    PipelineStatusOut,
)
 
router = APIRouter(prefix="/platform", tags=["platform"])
 
 
def compute_psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index: <0.1 stable, 0.1-0.25 moderate, >0.25 major shift."""
    if len(expected) < bins or len(actual) < bins:
        return 0.0
    breakpoints = np.quantile(expected, np.linspace(0, 1, bins + 1))
    breakpoints[0] -= 1e-6
    breakpoints[-1] += 1e-6
    e_counts, _ = np.histogram(expected, bins=breakpoints)
    a_counts, _ = np.histogram(actual, bins=breakpoints)
    e_pct = np.clip(e_counts / len(expected), 1e-6, None)
    a_pct = np.clip(a_counts / len(actual), 1e-6, None)
    return float(np.sum((a_pct - e_pct) * np.log(a_pct / e_pct)))
 
 
def psi_status(psi: float) -> str:
    if psi < 0.10:
        return "stable"
    if psi < 0.25:
        return "moderate_drift"
    return "major_drift"
 
 
@router.get("/pipeline-status", response_model=PipelineStatusOut)
def pipeline_status(request: Request, user: dict = Depends(require_role("admin"))):
    with request.app.state.db_engine.connect() as conn:
        clean_rows = (
            conn.execute(text("SELECT COUNT(*) FROM meter_readings")).scalar()
            + conn.execute(text("SELECT COUNT(*) FROM clean_load")).scalar()
            + conn.execute(text("SELECT COUNT(*) FROM weather")).scalar()
        )
        quarantined = conn.execute(text("SELECT COUNT(*) FROM quarantine_rows")).scalar()
        last_ts = conn.execute(text("SELECT MAX(ingested_at) FROM quarantine_rows")).scalar()
 
    return PipelineStatusOut(
        runs=[
            PipelineRun(
                run_id="ingest-latest",
                status="succeeded" if clean_rows > 0 else "pending",
                started=last_ts or datetime.now(timezone.utc),
                rows_in=int(clean_rows + quarantined),
                rows_quarantined=int(quarantined),
            )
        ]
    )
 
 
@router.get("/drift", response_model=DriftReportOut)
def drift_report(request: Request, user: dict = Depends(require_role("admin"))):
    items: list[DriftItem] = []
    with request.app.state.db_engine.connect() as conn:
        # Compare 2023 reference load vs last 30 days of 2024 load
        ref_load = np.array([
            r[0] for r in conn.execute(
                text("SELECT load_kw FROM clean_load WHERE ts_start < '2024-06-01' AND load_kw IS NOT NULL")
            ).fetchall()
        ])
        cur_load = np.array([
            r[0] for r in conn.execute(
                text("SELECT load_kw FROM clean_load WHERE ts_start >= '2024-09-01' AND load_kw IS NOT NULL")
            ).fetchall()
        ])
        load_psi = round(compute_psi(ref_load, cur_load), 4)
        items.append(DriftItem(model="forecast", feature="load_kw", psi=load_psi, status=psi_status(load_psi)))
 
        # Compare reference temperature vs recent temperature
        ref_temp = np.array([
            r[0] for r in conn.execute(
                text("SELECT temp_c FROM weather WHERE ts_start < '2024-06-01' AND temp_c IS NOT NULL")
            ).fetchall()
        ])
        cur_temp = np.array([
            r[0] for r in conn.execute(
                text("SELECT temp_c FROM weather WHERE ts_start >= '2024-09-01' AND temp_c IS NOT NULL")
            ).fetchall()
        ])
        temp_psi = round(compute_psi(ref_temp, cur_temp), 4)
        items.append(DriftItem(model="forecast", feature="temp_c", psi=temp_psi, status=psi_status(temp_psi)))
 
    return DriftReportOut(items=items)
 
 
@router.get("/models", response_model=ModelListOut)
def list_models(user: dict = Depends(require_role("admin"))):
    models: list[ModelItem] = []
    try:
        r = httpx.get(
            f"{settings.mlflow_tracking_uri}/api/2.0/mlflow/registered-models/search",
            timeout=3.0,
        )
        if r.status_code == 200:
            for m in r.json().get("registered_models", []):
                aliases = m.get("aliases", [])
                champ = next((a["version"] for a in aliases if a["alias"] == "champion"), None)
                chall = next((a["version"] for a in aliases if a["alias"] == "challenger"), None)
                models.append(ModelItem(name=m["name"], champion=champ, challenger=chall, metric=None))
    except httpx.HTTPError:
        pass  # Fail soft if MLflow is temporarily unreachable
    return ModelListOut(models=models)