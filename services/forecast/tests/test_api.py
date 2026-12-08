from datetime import date

from app.services.forecast_service import origin_for_day
from tests.conftest import token


def test_health_is_public(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").json()["model_version"] == "test-v1"
    assert client.get("/model-info").json()["H"] == 24


def test_forecast_requires_token(client):
    r = client.get("/api/v1/forecast/F01")
    assert r.status_code == 401 and {"code", "message", "request_id"} <= r.json().keys()


def test_wrong_role_is_forbidden(client):
    r = client.get("/api/v1/forecast/F01", headers={"Authorization": f"Bearer {token('engineer')}"})
    assert r.status_code == 403


def test_horizon_is_validated(client, auth):
    for h in (0, 25):
        assert client.get(f"/api/v1/forecast/F01?horizon={h}", headers=auth).status_code == 422


def test_unknown_feeder(client, auth):
    r = client.get("/api/v1/forecast/F99", headers=auth)
    assert r.status_code == 404 and r.json()["code"] == "unknown_feeder"


def test_forecast_ok(client, auth):
    r = client.get("/api/v1/forecast/F01?horizon=12", headers=auth)
    body = r.json()
    assert r.status_code == 200 and len(body["points"]) == 12
    assert len(body["history"]) == 168
    assert body["history"][-1]["ts_start"] <= body["points"][0]["target_ts"]
    assert body["model_version"] == "test-v1" and all(p["predicted_kw"] >= 0 for p in body["points"])
    assert r.headers["X-Request-ID"]


def test_summary_route_not_shadowed(client, auth):
    r = client.get("/api/v1/forecast/summary", headers=auth)
    assert r.status_code == 200 and len(r.json()["items"]) == 2


def test_accuracy_after_batch(client, auth, repo):
    svc = client.app.state.service
    points, _, _ = svc.compute_points("F01", origin_for_day(date(2024, 9, 21)))
    repo.upsert_forecasts([{"feeder_id": "F01", "target_ts": ts.to_pydatetime(), "predicted_kw": float(v),
                            "model_version": "test-v1"} for ts, v in points.items()])
    r = client.get("/api/v1/forecast/F01/accuracy?window=30d", headers=auth)
    assert r.status_code == 200 and r.json()["n_hours"] == 24 and "naive168" in r.json()["baselines"]
    assert client.get("/api/v1/forecast/F01/accuracy?window=abc", headers=auth).status_code == 422


def test_second_call_reads_from_database(client, auth, repo):
    svc = client.app.state.service
    origin = svc.default_origin("F01")
    points, _, _ = svc.compute_points("F01", origin)
    repo.upsert_forecasts([{"feeder_id": "F01", "target_ts": ts.to_pydatetime(), "predicted_kw": float(v),
                            "model_version": "test-v1"} for ts, v in points.items()])
    assert client.get("/api/v1/forecast/F01", headers=auth).json()["source"] == "database"
