from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import jwt
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app, create_app
from app.ml.features import FEATURES, build_meter_features
from app.ml.models import fit_and_score_candidates


def _make_token(role: str = "operator", username: str = "testuser") -> str:
    payload = {
        "sub": username,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class _FakeResult:
    def __init__(self, scalar_val=None, rows=None, mappings_rows=None):
        self._scalar = scalar_val
        self._rows = rows or []
        self._mappings_rows = mappings_rows or []

    def scalar(self):
        return self._scalar

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def mappings(self):
        return self

    def first(self):
        return self._mappings_rows[0] if self._mappings_rows else None

    def all(self):
        return self._mappings_rows


def _build_fake_db_engine():
    now_ts = datetime(2024, 9, 30, 12, 0, tzinfo=timezone.utc)
    inserted_labels = []
    inserted_audit = []

    def _execute(stmt, params=None):
        sql = str(stmt)
        params = params or {}
        if "SELECT 1 FROM public.meters WHERE meter_id" in sql:
            return _FakeResult(scalar_val=1 if params.get("m") == "M000001" else None)
        if "SELECT run_id, model_version FROM public.anomaly_scores" in sql:
            return _FakeResult(rows=[("run-test-001", "anomaly-blend-v2")])
        if "FROM public.anomaly_scores a" in sql:
            return _FakeResult(
                mappings_rows=[
                    {
                        "meter_id": "M000001",
                        "score": 0.9123,
                        "rank": 1,
                        "reasons": ["Extended zero-consumption pattern (24h max streak, 35.0% near-zero)"],
                        "model_version": "anomaly-blend-v2",
                        "run_id": "run-test-001",
                        "scored_at": now_ts,
                    }
                ]
            )
        if "SELECT meter_id, feeder_id, category, sanctioned_kw FROM public.meters" in sql:
            if params.get("m") != "M000001":
                return _FakeResult(mappings_rows=[])
            return _FakeResult(
                mappings_rows=[
                    {"meter_id": "M000001", "feeder_id": "F01", "category": "commercial", "sanctioned_kw": 12.0}
                ]
            )
        if "SELECT kwh FROM public.meter_readings" in sql:
            return _FakeResult(rows=[(1.2,), (1.5,), (0.0,)])
        if "SELECT AVG(r.kwh)" in sql:
            return _FakeResult(rows=[(1.8,), (1.9,), (2.0,)])
        if "FROM gold.meter_features" in sql:
            return _FakeResult(
                mappings_rows=[
                    {"mean_kwh": 1.4, "max_kwh": 4.2, "load_factor": 0.33, "night_day_ratio": 0.75, "zero_pct": 10.0, "peer_z": -0.4}
                ]
            )
        if "SELECT score, rank, reasons, model_version, run_id" in sql:
            return _FakeResult(
                mappings_rows=[
                    {"score": 0.9123, "rank": 1, "reasons": ["Low load factor (0.21)"], "model_version": "anomaly-blend-v2", "run_id": "run-test-001"}
                ]
            )
        if "INSERT INTO public.inspection_labels" in sql:
            inserted_labels.append(params)
            return _FakeResult()
        if "INSERT INTO public.audit_log" in sql:
            inserted_audit.append(params)
            return _FakeResult()
        return _FakeResult()

    conn = MagicMock()
    conn.execute.side_effect = _execute
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = conn
    engine.begin.return_value.__enter__.return_value = conn
    engine._inserted_labels = inserted_labels
    engine._inserted_audit = inserted_audit
    return engine


def test_anomalies_auth_and_rbac():
    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        try:
            app.state.db_engine = _build_fake_db_engine()

            # 401 without token
            r401 = client.get("/api/v1/anomalies", headers={"X-Request-ID": "anom-401"})
            assert r401.status_code == 401
            assert r401.json()["code"] == "UNAUTHORIZED"
            assert r401.json()["request_id"] == "anom-401"

            # 403 for engineer and planner
            for forbidden_role in ("engineer", "planner"):
                hdr = {"Authorization": f"Bearer {_make_token(forbidden_role)}"}
                r403 = client.get("/api/v1/anomalies", headers=hdr)
                assert r403.status_code == 403
                assert r403.json()["code"] == "FORBIDDEN"
                assert {"code", "message", "request_id"} <= r403.json().keys()

            # 200 for operator and admin
            for allowed_role in ("operator", "admin"):
                hdr = {"Authorization": f"Bearer {_make_token(allowed_role)}"}
                r200 = client.get("/api/v1/anomalies?top_k=5", headers=hdr)
                assert r200.status_code == 200
                body = r200.json()
                assert body["model_version"] == "anomaly-blend-v2"
                assert len(body["items"]) == 1
                assert isinstance(body["items"][0]["reasons"], list)
        finally:
            app.state.db_engine = orig_engine


def test_anomaly_detail_feedback_and_errors():
    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        try:
            fake_engine = _build_fake_db_engine()
            app.state.db_engine = fake_engine
            hdr = {"Authorization": f"Bearer {_make_token('operator', 'op1')}"}

            # Detail 200
            rd = client.get("/api/v1/anomalies/M000001", headers=hdr)
            assert rd.status_code == 200
            d = rd.json()
            assert d["meter_id"] == "M000001"
            assert len(d["history_kwh"]) == 3
            assert len(d["peer_band_kwh"]) == 3
            assert "sanctioned_kw" in d["features"]

            # Detail 404
            r404 = client.get("/api/v1/anomalies/M999999", headers=hdr)
            assert r404.status_code == 404
            assert r404.json()["code"] == "NOT_FOUND"
            assert {"code", "message", "request_id"} <= r404.json().keys()

            # Validation 422 on invalid since
            r422 = client.get("/api/v1/anomalies?since=not-a-date", headers=hdr)
            assert r422.status_code == 422
            assert r422.json()["code"] == "VALIDATION_ERROR"

            # Feedback 201 writes inspection_labels + audit_log
            rf = client.post(
                "/api/v1/anomalies/M000001/feedback",
                headers=hdr,
                json={"outcome": "confirmed", "inspector": "eng_a", "notes": "meter bypass"},
            )
            assert rf.status_code == 201
            assert rf.json()["status"] == "recorded"
            assert len(fake_engine._inserted_labels) == 1
            assert len(fake_engine._inserted_audit) == 1

            # Feedback 404 for unknown meter
            rf404 = client.post(
                "/api/v1/anomalies/M999999/feedback",
                headers=hdr,
                json={"outcome": "no_issue", "inspector": "eng_a"},
            )
            assert rf404.status_code == 404
            assert rf404.json()["code"] == "NOT_FOUND"
        finally:
            app.state.db_engine = orig_engine


def test_health_ready_model_info_metrics_and_500():
    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        try:
            fake_engine = _build_fake_db_engine()
            app.state.db_engine = fake_engine

            assert client.get("/health").status_code == 200
            assert client.get("/ready").status_code == 200
            assert client.get("/model-info").json()["service"] == "anomaly"

            rm = client.get("/metrics")
            assert rm.status_code == 200
            assert "http_requests_total" in rm.text
            assert "gridsense_anomaly_pr_auc" in rm.text

            failing_engine = MagicMock()
            failing_engine.connect.side_effect = RuntimeError("db down")
            app.state.db_engine = failing_engine
            r503 = client.get("/ready")
            assert r503.status_code == 503
            assert r503.json()["code"] == "SERVICE_UNAVAILABLE"
        finally:
            app.state.db_engine = orig_engine

    test_app = create_app()

    @test_app.get("/_test/boom")
    def boom():
        raise RuntimeError("simulated anomaly error")

    with TestClient(test_app, raise_server_exceptions=False) as err_client:
        r500 = err_client.get("/_test/boom", headers={"X-Request-ID": "anom-500"})
        assert r500.status_code == 500
        assert r500.json()["code"] == "INTERNAL_SERVER_ERROR"
        assert r500.json()["request_id"] == "anom-500"


def test_feature_builder_and_parallel_rank_blend(tmp_path: Path):
    ts = pd.date_range("2024-01-01", periods=24 * 45, freq="h", tz="Asia/Kolkata")
    rng = np.random.default_rng(7)
    meter_rows = []
    reading_rows = []
    for i in range(1, 25):
        mid = f"M{i:06d}"
        meter_rows.append(
            {
                "meter_id": mid,
                "feeder_id": "F01" if i <= 12 else "F02",
                "category": "residential" if i <= 12 else "commercial",
                "sanctioned_kw": 5.0,
            }
        )
        vals = rng.uniform(0.5, 2.0, size=len(ts))
        if i in (1, 13):
            vals[-72:] = 0.0  # Inject 72h zero-consumption streak
        reading_rows.append(
            pd.DataFrame({"meter_id": mid, "reading_ts": ts.astype(str), "value": vals})
        )

    readings_df = pd.concat(reading_rows, ignore_index=True)
    meters_df = pd.DataFrame(meter_rows)
    features = build_meter_features(readings_df, meters_df)
    assert len(features) == 24
    assert set(FEATURES).issubset(features.columns)
    assert features.loc[features["meter_id"] == "M000001", "zero_streak_max"].iloc[0] >= 72

    labels_df = pd.DataFrame(
        [
            {"meter_id": "M000001", "outcome": "confirmed"},
            {"meter_id": "M000013", "outcome": "confirmed"},
            {"meter_id": "M000002", "outcome": "confirmed"},
            {"meter_id": "M000014", "outcome": "confirmed"},
            {"meter_id": "M000003", "outcome": "confirmed"},
            {"meter_id": "M000004", "outcome": "no_issue"},
            {"meter_id": "M000005", "outcome": "no_issue"},
            {"meter_id": "M000006", "outcome": "false_positive"},
            {"meter_id": "M000015", "outcome": "no_issue"},
            {"meter_id": "M000016", "outcome": "false_positive"},
            # access_denied must be excluded from supervised training negatives
            {"meter_id": "M000007", "outcome": "access_denied"},
        ]
    )
    scores, meta, comp_df = fit_and_score_candidates(features, labels_df, output_dir=tmp_path)
    assert len(scores) == 24
    assert meta["n_labels"] == 10  # 11th label was access_denied -> excluded
    assert meta["supervised_available"] is True
    assert all(isinstance(r, list) and len(r) >= 1 for r in scores["reasons"])
    assert (tmp_path / "model.joblib").exists()
    assert (tmp_path / "model_metadata.json").exists()
    assert not comp_df.empty


def test_anomalies_queue_metadata_and_category_filter():
    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        fake_engine = _build_fake_db_engine()
        app.state.db_engine = fake_engine
        try:
            tok = _make_token("operator")
            res = client.get(
                "/api/v1/anomalies?top_k=20&category=commercial",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["data_stale"] is True
            assert body["items"][0]["inspection_status"] == "pending"
            assert body["categories"] == []
        finally:
            app.state.db_engine = orig_engine
