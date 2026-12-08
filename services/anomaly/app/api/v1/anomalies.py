from datetime import date, datetime, timedelta, timezone
import json
from typing import Annotated, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text

from app.core.security import require_role
from app.schemas.anomaly import (
    AnomalyDetailOut,
    AnomalyListOut,
    AnomalyOut,
    FeedbackIn,
    FeedbackOut,
)

router = APIRouter(prefix="/anomalies", tags=["anomalies"])


@router.get("", response_model=AnomalyListOut)
def list_anomalies(
    request: Request,
    feeder_id: Optional[str] = None,
    category: Optional[str] = None,
    top_k: Annotated[int, Query(ge=1, le=600)] = 25,
    since: Optional[str] = None,
    user: dict = Depends(require_role("operator", "admin")),
):
    since_dt: Optional[datetime] = None
    if since:
        try:
            normalized = since.replace("Z", "+00:00")
            since_dt = datetime.fromisoformat(normalized)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid ISO date for 'since'")

    with request.app.state.db_engine.connect() as conn:
        latest_reading_ts: Optional[datetime] = None
        try:
            ts_row = conn.execute(text("SELECT MAX(ts_start) FROM public.meter_readings")).fetchone()
            if ts_row and ts_row[0] is not None:
                latest_reading_ts = ts_row[0]
                if latest_reading_ts.tzinfo is None:
                    latest_reading_ts = latest_reading_ts.replace(tzinfo=timezone.utc)
        except Exception:
            latest_reading_ts = None

        data_stale = (
            latest_reading_ts is None
            or (datetime.now(timezone.utc) - latest_reading_ts) > timedelta(hours=48)
        )

        categories: list[str] = []
        try:
            cat_rows = conn.execute(
                text("SELECT DISTINCT category FROM public.meters WHERE category IS NOT NULL ORDER BY category")
            ).fetchall()
            categories = [str(r[0]) for r in cat_rows if r and r[0] is not None]
        except Exception:
            categories = []

        run_query = "SELECT run_id, model_version FROM public.anomaly_scores"
        run_params: dict = {}
        if since_dt is not None:
            run_query += " WHERE scored_at >= :since_dt"
            run_params["since_dt"] = since_dt
        run_query += " ORDER BY scored_at DESC LIMIT 1"

        latest_run = conn.execute(text(run_query), run_params).fetchone()
        if not latest_run:
            return AnomalyListOut(
                items=[],
                model_version="none",
                latest_reading_ts=latest_reading_ts,
                data_stale=data_stale,
                categories=categories,
            )

        run_id, model_version = latest_run[0], latest_run[1]
        sql = """
            SELECT a.meter_id, a.score, a.rank, a.reasons, a.model_version, a.run_id, a.scored_at,
                   m.feeder_id, m.category,
                   COALESCE(
                       (SELECT il.outcome
                        FROM public.inspection_labels il
                        WHERE il.meter_id = a.meter_id
                        ORDER BY il.inspected_on DESC, il.inspection_id DESC
                        LIMIT 1),
                       'pending'
                   ) AS inspection_status
            FROM public.anomaly_scores a
            JOIN public.meters m ON a.meter_id = m.meter_id
            WHERE a.run_id = :run_id
        """
        params: dict = {"run_id": run_id, "top_k": top_k}
        if feeder_id:
            sql += " AND m.feeder_id = :feeder_id"
            params["feeder_id"] = feeder_id
        if category:
            sql += " AND m.category = :category"
            params["category"] = category
        if since_dt is not None:
            sql += " AND a.scored_at >= :since_dt"
            params["since_dt"] = since_dt
        sql += " ORDER BY a.rank ASC LIMIT :top_k"

        rows = conn.execute(text(sql), params).mappings().all()
        items = []
        for r in rows:
            row_dict = dict(r)
            reasons = row_dict.get("reasons")
            if isinstance(reasons, str):
                try:
                    reasons = json.loads(reasons)
                except ValueError:
                    reasons = [reasons]
            elif reasons is None:
                reasons = []
            row_dict["reasons"] = reasons
            items.append(AnomalyOut(**row_dict))

        scored_at = items[0].scored_at if items else None
        return AnomalyListOut(
            items=items,
            model_version=model_version,
            run_id=run_id,
            scored_at=scored_at,
            latest_reading_ts=latest_reading_ts,
            data_stale=data_stale,
            categories=categories,
        )


@router.get("/{meter_id}", response_model=AnomalyDetailOut)
def get_anomaly_detail(
    meter_id: str,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    with request.app.state.db_engine.connect() as conn:
        m = conn.execute(
            text("SELECT meter_id, feeder_id, category, sanctioned_kw FROM public.meters WHERE meter_id = :m"),
            {"m": meter_id},
        ).mappings().first()
        if not m:
            raise HTTPException(status_code=404, detail=f"Unknown meter: {meter_id}")

        hist = [
            round(float(r[0]), 3)
            for r in conn.execute(
                text(
                    "SELECT kwh FROM public.meter_readings "
                    "WHERE meter_id = :m AND kwh IS NOT NULL "
                    "ORDER BY ts_start DESC LIMIT 168"
                ),
                {"m": meter_id},
            ).fetchall()
        ][::-1]

        peer = [
            round(float(r[0]), 3)
            for r in conn.execute(
                text(
                    """
                    SELECT AVG(r.kwh)
                    FROM public.meter_readings r
                    JOIN public.meters m ON r.meter_id = m.meter_id
                    WHERE m.category = :cat AND r.kwh IS NOT NULL
                    GROUP BY r.ts_start
                    ORDER BY r.ts_start DESC
                    LIMIT 168
                    """
                ),
                {"cat": m["category"]},
            ).fetchall()
        ][::-1]

        features: dict = {"sanctioned_kw": m["sanctioned_kw"]}
        try:
            gf = conn.execute(
                text(
                    "SELECT mean_kwh, max_kwh, load_factor, night_day_ratio, zero_pct, peer_z "
                    "FROM gold.meter_features WHERE meter_id = :m"
                ),
                {"m": meter_id},
            ).mappings().first()
            if gf:
                for k, v in gf.items():
                    if v is not None:
                        features[k] = round(float(v), 4)
        except Exception:
            pass

        latest_score = conn.execute(
            text(
                "SELECT score, rank, reasons, model_version, run_id "
                "FROM public.anomaly_scores WHERE meter_id = :m ORDER BY scored_at DESC LIMIT 1"
            ),
            {"m": meter_id},
        ).mappings().first()
        if latest_score:
            features["latest_score"] = round(float(latest_score["score"]), 4)
            features["latest_rank"] = int(latest_score["rank"])
            features["model_version"] = latest_score["model_version"]

        return AnomalyDetailOut(
            meter_id=m["meter_id"],
            feeder_id=m["feeder_id"],
            category=m["category"],
            history_kwh=hist,
            peer_band_kwh=peer,
            features=features,
        )


@router.post("/{meter_id}/feedback", response_model=FeedbackOut, status_code=201)
def submit_feedback(
    meter_id: str,
    body: FeedbackIn,
    request: Request,
    user: dict = Depends(require_role("operator", "admin")),
):
    insp_id = f"I-{uuid.uuid4().hex[:8].upper()}"
    req_id = getattr(request.state, "request_id", None)
    with request.app.state.db_engine.begin() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM public.meters WHERE meter_id = :m"),
            {"m": meter_id},
        ).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Unknown meter: {meter_id}")

        conn.execute(
            text(
                """
                INSERT INTO public.inspection_labels (inspection_id, meter_id, inspected_on, outcome, inspector)
                VALUES (:id, :m, :d, :o, :ins)
                """
            ),
            {
                "id": insp_id,
                "m": meter_id,
                "d": date.today(),
                "o": body.outcome,
                "ins": body.inspector,
            },
        )

        conn.execute(
            text(
                """
                INSERT INTO public.audit_log (actor, action, object, request_id, detail)
                VALUES (:actor, 'anomaly_feedback', :obj, :req_id, CAST(:detail AS jsonb))
                """
            ),
            {
                "actor": user["username"],
                "obj": meter_id,
                "req_id": req_id,
                "detail": json.dumps(
                    {
                        "inspection_id": insp_id,
                        "outcome": body.outcome,
                        "inspector": body.inspector,
                        "notes": body.notes,
                    }
                ),
            },
        )

    return FeedbackOut(inspection_id=insp_id, status="recorded")
