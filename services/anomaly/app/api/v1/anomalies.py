import uuid
from datetime import date
from typing import Annotated, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text
from app.core.security import require_role
from app.schemas.anomaly import AnomalyDetailOut, AnomalyListOut, AnomalyOut, FeedbackIn, FeedbackOut
 
router = APIRouter(prefix="/anomalies", tags=["anomalies"])
 
 
@router.get("", response_model=AnomalyListOut)
def list_anomalies(
    request: Request,
    feeder_id: Optional[str] = None,
    top_k: Annotated[int, Query(ge=1, le=600)] = 25,
    user: dict = Depends(require_role("operator", "admin")),
):
    with request.app.state.db_engine.connect() as conn:
        latest_run = conn.execute(
            text("SELECT run_id, model_version FROM anomaly_scores ORDER BY scored_at DESC LIMIT 1")
        ).fetchone()
        if not latest_run:
            return AnomalyListOut(items=[], model_version="none")
 
        run_id, model_version = latest_run[0], latest_run[1]
        sql = """
            SELECT a.meter_id, a.score, a.rank, a.reasons, a.model_version, a.run_id, a.scored_at
            FROM anomaly_scores a
            JOIN meters m ON a.meter_id = m.meter_id
            WHERE a.run_id = :run_id
        """
        params = {"run_id": run_id, "top_k": top_k}
        if feeder_id:
            sql += " AND m.feeder_id = :feeder_id"
            params["feeder_id"] = feeder_id
        sql += " ORDER BY a.rank ASC LIMIT :top_k"
 
        rows = conn.execute(text(sql), params).mappings().all()
        return AnomalyListOut(
            items=[AnomalyOut(**dict(r)) for r in rows],
            model_version=model_version,
        )
 
 
@router.get("/{meter_id}", response_model=AnomalyDetailOut)
def get_anomaly_detail(
    meter_id: str,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    with request.app.state.db_engine.connect() as conn:
        m = conn.execute(
            text("SELECT meter_id, feeder_id, category, sanctioned_kw FROM meters WHERE meter_id = :m"),
            {"m": meter_id},
        ).mappings().first()
        if not m:
            raise HTTPException(status_code=404, detail=f"Unknown meter: {meter_id}")
 
        hist = [
            round(float(r[0]), 3)
            for r in conn.execute(
                text("SELECT kwh FROM meter_readings WHERE meter_id = :m ORDER BY ts_start DESC LIMIT 168"),
                {"m": meter_id},
            ).fetchall()
        ][::-1]
 
        peer = [
            round(float(r[0]), 3)
            for r in conn.execute(
                text("""
                    SELECT AVG(r.kwh) FROM meter_readings r
                    JOIN meters m ON r.meter_id = m.meter_id
                    WHERE m.category = :cat
                    GROUP BY r.ts_start ORDER BY r.ts_start DESC LIMIT 168
                """),
                {"cat": m["category"]},
            ).fetchall()
        ][::-1]
 
        return AnomalyDetailOut(
            meter_id=m["meter_id"],
            feeder_id=m["feeder_id"],
            category=m["category"],
            history_kwh=hist,
            peer_band_kwh=peer,
            features={"sanctioned_kw": m["sanctioned_kw"]},
        )
 
 
@router.post("/{meter_id}/feedback", response_model=FeedbackOut, status_code=201)
def submit_feedback(
    meter_id: str,
    body: FeedbackIn,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    insp_id = f"I-{uuid.uuid4().hex[:8].upper()}"
    with request.app.state.db_engine.begin() as conn:
        exists = conn.execute(text("SELECT 1 FROM meters WHERE meter_id = :m"), {"m": meter_id}).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Unknown meter: {meter_id}")
        conn.execute(
            text("""
                INSERT INTO inspection_labels (inspection_id, meter_id, inspected_on, outcome, inspector)
                VALUES (:id, :m, :d, :o, :ins)
            """),
            {"id": insp_id, "m": meter_id, "d": date.today(), "o": body.outcome, "ins": body.inspector},
        )
    return FeedbackOut(inspection_id=insp_id, status="recorded")
