from datetime import date

from app.services.forecast_service import origin_for_day
from tests.conftest import token


def test_health_ready_model_info_and_metrics(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").json()["model_version"] == "test-v1"
    assert client.get("/model-info").json()["H"] == 24
    rm = client.get("/metrics")
    assert rm.status_code == 200
    assert "http_requests_total" in rm.text
    assert "gridsense_forecast_wape" in rm.text


def test_forecast_requires_token(client):
    r = client.get("/api/v1/forecast/F01", headers={"X-Request-ID": "fc-401"})
    assert r.status_code == 401
    assert {"code", "message", "request_id"} <= r.json().keys()
    assert r.json()["request_id"] == "fc-401"


def test_rbac_operator_planner_admin_allowed_engineer_forbidden(client):
    r_eng = client.get("/api/v1/forecast/F01", headers={"Authorization": f"Bearer {token('engineer')}"})
    assert r_eng.status_code == 403
    assert r_eng.json()["code"] == "FORBIDDEN"

    for allowed_role in ("operator", "planner", "admin"):
        r_ok = client.get(
            "/api/v1/forecast/summary",
            headers={"Authorization": f"Bearer {token(allowed_role)}"},
        )
        assert r_ok.status_code == 200


def test_horizon_is_validated_1_to_168(client, auth):
    for h in (0, 169):
        r422 = client.get(f"/api/v1/forecast/F01?horizon={h}", headers=auth)
        assert r422.status_code == 422
        assert r422.json()["code"] == "VALIDATION_ERROR"

    r48 = client.get("/api/v1/forecast/F01?horizon=48", headers=auth)
    assert r48.status_code == 200
    assert len(r48.json()["points"]) == 48
    assert r48.json()["degraded"] is True


def test_unknown_feeder(client, auth):
    r = client.get("/api/v1/forecast/F99", headers=auth)
    assert r.status_code == 404
    assert r.json()["code"] == "NOT_FOUND"
    assert {"code", "message", "request_id"} <= r.json().keys()


def test_forecast_ok(client, auth):
    r = client.get("/api/v1/forecast/F01?horizon=12", headers={"Authorization": auth["Authorization"], "X-Request-ID": "fc-12h"})
    body = r.json()
    assert r.status_code == 200 and len(body["points"]) == 12
    assert body["model_version"] == "test-v1" and all(p["predicted_kw"] >= 0 for p in body["points"])
    assert r.headers["X-Request-ID"] == "fc-12h"


def test_summary_route_not_shadowed(client, auth):
    r = client.get("/api/v1/forecast/summary", headers=auth)
    assert r.status_code == 200 and len(r.json()["items"]) == 2


def test_accuracy_after_batch(client, auth, repo):
    svc = client.app.state.service
    points, _, _ = svc.compute_points("F01", origin_for_day(date(2024, 9, 21)))
    repo.upsert_forecasts(
        [
            {"feeder_id": "F01", "target_ts": ts.to_pydatetime(), "predicted_kw": float(v), "model_version": "test-v1"}
            for ts, v in points.items()
        ]
    )
    r = client.get("/api/v1/forecast/F01/accuracy?window=30d", headers=auth)
    assert r.status_code == 200 and r.json()["n_hours"] == 24 and "naive168" in r.json()["baselines"]
    assert client.get("/api/v1/forecast/F01/accuracy?window=abc", headers=auth).status_code == 422


def test_second_call_reads_from_database(client, auth, repo):
    svc = client.app.state.service
    origin = svc.default_origin("F01")
    points, _, _ = svc.compute_points("F01", origin)
    repo.upsert_forecasts(
        [
            {"feeder_id": "F01", "target_ts": ts.to_pydatetime(), "predicted_kw": float(v), "model_version": "test-v1"}
            for ts, v in points.items()
        ]
    )
    assert client.get("/api/v1/forecast/F01", headers=auth).json()["source"] == "database"
