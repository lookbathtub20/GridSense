from datetime import datetime, timezone
from pathlib import Path
import httpx
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy import text

from app.core.config import settings
from app.core.metrics import (
    BRONZE_BLOBS_TOTAL,
    FEATURE_DRIFT_PSI,
    QUARANTINE_ROWS_TOTAL,
)
from app.core.security import require_role
from app.pipelines.bronze_storage import BronzeStorageClient
from app.schemas.platform import (
    BronzeUploadOut,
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
    breakpoints = np.unique(np.quantile(expected, np.linspace(0, 1, bins + 1)))
    if len(breakpoints) < 2:
        return 0.0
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
    runs: list[PipelineRun] = []
    bronze_blobs: dict[str, int] = {"landed": 0, "duplicate_skipped": 0, "processed": 0}

    with request.app.state.db_engine.connect() as conn:
        clean_rows = int(
            (conn.execute(text("SELECT COUNT(*) FROM public.meter_readings")).scalar() or 0)
            + (conn.execute(text("SELECT COUNT(*) FROM public.clean_load")).scalar() or 0)
            + (conn.execute(text("SELECT COUNT(*) FROM public.weather")).scalar() or 0)
        )
        quarantined = int(conn.execute(text("SELECT COUNT(*) FROM public.quarantine_rows")).scalar() or 0)
        last_ts = conn.execute(text("SELECT MAX(ingested_at) FROM public.quarantine_rows")).scalar()

        # Export quarantine breakdown to Prometheus
        q_breakdown = conn.execute(
            text(
                "SELECT COALESCE(source_file, 'unknown'), reason, COUNT(*) "
                "FROM public.quarantine_rows GROUP BY source_file, reason"
            )
        ).fetchall()
        for src, reason, cnt in q_breakdown:
            QUARANTINE_ROWS_TOTAL.labels(source_file=str(src), reason=str(reason)).set(int(cnt))

        # Read Bronze manifest counts & export to Prometheus
        try:
            b_rows = conn.execute(
                text("SELECT status, COUNT(*) FROM bronze.blob_manifest GROUP BY status")
            ).fetchall()
            for status_name, cnt in b_rows:
                bronze_blobs[str(status_name)] = int(cnt)
        except Exception:
            pass
        for status_label, cnt in bronze_blobs.items():
            BRONZE_BLOBS_TOTAL.labels(status=status_label).set(cnt)

        # Read recorded pipeline runs if present
        try:
            run_rows = conn.execute(
                text(
                    "SELECT run_id, status, started_at, rows_in, rows_quarantined "
                    "FROM bronze.pipeline_runs ORDER BY started_at DESC LIMIT 10"
                )
            ).fetchall()
            for r_id, r_status, r_started, r_in, r_q in run_rows:
                runs.append(
                    PipelineRun(
                        run_id=str(r_id),
                        status=str(r_status),
                        started=r_started or datetime.now(timezone.utc),
                        rows_in=int(r_in or 0),
                        rows_quarantined=int(r_q or 0),
                    )
                )
        except Exception:
            pass

    if not runs:
        runs.append(
            PipelineRun(
                run_id="ingest-latest",
                status="succeeded" if clean_rows > 0 else "pending",
                started=last_ts or datetime.now(timezone.utc),
                rows_in=int(clean_rows + quarantined),
                rows_quarantined=int(quarantined),
            )
        )

    return PipelineStatusOut(runs=runs, bronze_blobs=bronze_blobs)


@router.get("/drift", response_model=DriftReportOut)
def drift_report(request: Request, user: dict = Depends(require_role("admin"))):
    items: list[DriftItem] = []
    with request.app.state.db_engine.connect() as conn:
        # Compare reference load (< 2024-06-01) vs recent load (>= 2024-09-01)
        ref_load = np.array(
            [
                r[0]
                for r in conn.execute(
                    text("SELECT load_kw FROM public.clean_load WHERE ts_start < '2024-06-01' AND load_kw IS NOT NULL")
                ).fetchall()
            ],
            dtype=float,
        )
        cur_load = np.array(
            [
                r[0]
                for r in conn.execute(
                    text("SELECT load_kw FROM public.clean_load WHERE ts_start >= '2024-09-01' AND load_kw IS NOT NULL")
                ).fetchall()
            ],
            dtype=float,
        )
        load_psi = round(compute_psi(ref_load, cur_load), 4)
        FEATURE_DRIFT_PSI.labels(model="forecast", feature="load_kw").set(load_psi)
        items.append(DriftItem(model="forecast", feature="load_kw", psi=load_psi, status=psi_status(load_psi)))

        # Compare reference temperature (< 2024-06-01) vs recent temperature (>= 2024-09-01)
        ref_temp = np.array(
            [
                r[0]
                for r in conn.execute(
                    text("SELECT temp_c FROM public.weather WHERE ts_start < '2024-06-01' AND temp_c IS NOT NULL")
                ).fetchall()
            ],
            dtype=float,
        )
        cur_temp = np.array(
            [
                r[0]
                for r in conn.execute(
                    text("SELECT temp_c FROM public.weather WHERE ts_start >= '2024-09-01' AND temp_c IS NOT NULL")
                ).fetchall()
            ],
            dtype=float,
        )
        temp_psi = round(compute_psi(ref_temp, cur_temp), 4)
        FEATURE_DRIFT_PSI.labels(model="forecast", feature="temp_c").set(temp_psi)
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
                aliases = m.get("aliases", []) or []
                champ = next((a.get("version") for a in aliases if a.get("alias") == "champion"), None)
                chall = next((a.get("version") for a in aliases if a.get("alias") == "challenger"), None)
                metric = None
                if champ:
                    for mv in m.get("latest_versions", []) or []:
                        if str(mv.get("version")) == str(champ):
                            tags = {t.get("key"): t.get("value") for t in (mv.get("tags") or [])}
                            if "primary_metric" in tags:
                                try:
                                    metric = float(tags["primary_metric"])
                                except ValueError:
                                    metric = None
                models.append(ModelItem(name=m["name"], champion=champ, challenger=chall, metric=metric))
    except httpx.HTTPError:
        pass  # Fail soft if MLflow is temporarily unreachable
    return ModelListOut(models=models)


@router.post("/bronze/upload", response_model=BronzeUploadOut)
async def upload_bronze_blob(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    dataset: str = Form("manual"),
    user: dict = Depends(require_role("admin")),
):
    safe_name = Path(file.filename or "").name
    if not safe_name or not (safe_name.endswith(".csv") or safe_name.endswith(".csv.gz") or safe_name.endswith(".gz")):
        raise HTTPException(status_code=422, detail="Only .csv or .csv.gz raw files are allowed")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")

    clean_dataset = "".join(ch for ch in dataset.strip().lower() if ch.isalnum() or ch in ("_", "-")) or "manual"
    blob_path = f"raw/{clean_dataset}/{safe_name}"

    bronze_client = getattr(request.app.state, "bronze_client", None) or BronzeStorageClient()
    res = bronze_client.upload_bytes(
        data=data,
        blob_path=blob_path,
        dataset=clean_dataset,
        db_engine=request.app.state.db_engine,
    )
    BRONZE_BLOBS_TOTAL.labels(status=res.status).inc()
    response.status_code = 200 if res.skipped else 201
    return BronzeUploadOut(
        blob_path=res.blob_path,
        sha256_hash=res.sha256_hash,
        file_size_bytes=res.file_size_bytes,
        status=res.status,
        skipped=res.skipped,
    )
