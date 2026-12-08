from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import jwt
from fastapi import Depends
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.security import require_role
from app.main import app, create_app


def _login(client: TestClient, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_login_all_roles_and_me():
    role_creds = [
        ("operator", "operator123", "operator"),
        ("engineer", "engineer123", "engineer"),
        ("planner", "planner123", "planner"),
        ("admin", "admin123", "admin"),
    ]
    with TestClient(app) as client:
        for username, password, expected_role in role_creds:
            r = _login(client, username, password)
            assert r.status_code == 200
            payload = r.json()
            assert payload["token_type"] == "bearer"
            assert payload["expires_in"] > 0
            token = payload["access_token"]

            me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 200
            assert me.json() == {"username": username, "role": expected_role}


def test_login_invalid_credentials_401_envelope():
    with TestClient(app) as client:
        r = _login(client, "operator", "wrong-password")
        assert r.status_code == 401
        body = r.json()
        assert {"code", "message", "request_id"} <= body.keys()
        assert body["code"] == "UNAUTHORIZED"
        assert "X-Request-ID" in r.headers
        assert body["request_id"] == r.headers["X-Request-ID"]


def test_me_requires_valid_non_expired_token():
    with TestClient(app) as client:
        # 1. Missing token
        r_missing = client.get("/api/v1/auth/me")
        assert r_missing.status_code == 401
        assert {"code", "message", "request_id"} <= r_missing.json().keys()

        # 2. Malformed / wrong-secret token
        bad_token = jwt.encode(
            {"sub": "operator", "role": "operator", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "wrong_secret_key_for_testing_123456",
            algorithm=settings.jwt_algorithm,
        )
        r_bad = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad_token}"})
        assert r_bad.status_code == 401
        assert {"code", "message", "request_id"} <= r_bad.json().keys()

        # 3. Expired token
        expired_token = jwt.encode(
            {"sub": "operator", "role": "operator", "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
            settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
        )
        r_exp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
        assert r_exp.status_code == 401
        assert {"code", "message", "request_id"} <= r_exp.json().keys()


def test_rbac_require_role_enforcement():
    test_app = create_app()

    @test_app.get("/_test/engineer-only")
    def engineer_only(user: dict = Depends(require_role("engineer", "admin"))):
        return {"ok": True, "user": user}

    with TestClient(test_app) as client:
        op_token = _login(client, "operator", "operator123").json()["access_token"]
        eng_token = _login(client, "engineer", "engineer123").json()["access_token"]
        plan_token = _login(client, "planner", "planner123").json()["access_token"]

        # All non-admin roles are forbidden on admin platform endpoints -> 403 error envelope
        for non_admin_token in (op_token, eng_token, plan_token):
            r_admin_route = client.get(
                "/api/v1/platform/pipeline-status",
                headers={"Authorization": f"Bearer {non_admin_token}"},
            )
            assert r_admin_route.status_code == 403
            assert r_admin_route.json()["code"] == "FORBIDDEN"
            assert {"code", "message", "request_id"} <= r_admin_route.json().keys()

        # Operator forbidden on engineer-only route -> 403
        r_op = client.get("/_test/engineer-only", headers={"Authorization": f"Bearer {op_token}"})
        assert r_op.status_code == 403
        assert {"code", "message", "request_id"} <= r_op.json().keys()

        # Engineer allowed -> 200
        r_eng = client.get("/_test/engineer-only", headers={"Authorization": f"Bearer {eng_token}"})
        assert r_eng.status_code == 200
        assert r_eng.json()["user"] == {"username": "engineer", "role": "engineer"}


def test_error_envelopes_404_422_500_and_request_id_propagation():
    test_app = create_app()

    @test_app.get("/_test/boom")
    def boom():
        raise RuntimeError("simulated internal failure")

    with TestClient(test_app, raise_server_exceptions=False) as client:
        # 404 with explicit X-Request-ID
        r404 = client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "req-404-trace"})
        assert r404.status_code == 404
        assert r404.headers["X-Request-ID"] == "req-404-trace"
        assert r404.json()["code"] == "NOT_FOUND"
        assert r404.json()["request_id"] == "req-404-trace"

        # 422 validation error with explicit X-Request-ID
        r422 = client.post(
            "/api/v1/auth/login",
            json={"username": ""},
            headers={"X-Request-ID": "req-422-trace"},
        )
        assert r422.status_code == 422
        assert r422.headers["X-Request-ID"] == "req-422-trace"
        assert r422.json()["code"] == "VALIDATION_ERROR"
        assert r422.json()["request_id"] == "req-422-trace"

        # 500 unhandled exception with explicit X-Request-ID
        r500 = client.get("/_test/boom", headers={"X-Request-ID": "req-500-trace"})
        assert r500.status_code == 500
        assert r500.headers["X-Request-ID"] == "req-500-trace"
        assert r500.json()["code"] == "INTERNAL_SERVER_ERROR"
        assert r500.json()["request_id"] == "req-500-trace"
        assert "simulated internal failure" not in r500.json()["message"]


def test_health_ready_model_info_and_metrics():
    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        orig_checker = app.state.check_azurite
        try:
            # /health
            rh = client.get("/health")
            assert rh.status_code == 200
            assert rh.json() == {"status": "alive"}
            assert "X-Request-ID" in rh.headers

            # /model-info
            rm = client.get("/model-info")
            assert rm.status_code == 200
            assert rm.json()["service"] == "platform"

            # /ready succeeds when DB and Azurite are reachable
            mock_conn = MagicMock()
            mock_engine = MagicMock()
            mock_engine.connect.return_value.__enter__.return_value = mock_conn
            app.state.db_engine = mock_engine
            app.state.check_azurite = lambda conn_str, timeout=2.0: (True, "ok")

            rr_ok = client.get("/ready")
            assert rr_ok.status_code == 200
            assert rr_ok.json()["status"] == "ready"
            assert rr_ok.json()["checks"] == {"postgres": "ok", "azurite": "ok"}

            # /ready returns 503 with uniform error envelope when Azurite is unreachable
            app.state.check_azurite = lambda conn_str, timeout=2.0: (False, "connection refused")
            rr_az_fail = client.get("/ready", headers={"X-Request-ID": "req-ready-503"})
            assert rr_az_fail.status_code == 503
            assert rr_az_fail.json()["code"] == "SERVICE_UNAVAILABLE"
            assert rr_az_fail.json()["request_id"] == "req-ready-503"
            assert "azurite" in rr_az_fail.json()["message"].lower()

            # /ready returns 503 when PostgreSQL check fails
            app.state.check_azurite = lambda conn_str, timeout=2.0: (True, "ok")
            failing_engine = MagicMock()
            failing_engine.connect.side_effect = RuntimeError("db connection refused")
            app.state.db_engine = failing_engine
            rr_pg_fail = client.get("/ready", headers={"X-Request-ID": "req-pg-503"})
            assert rr_pg_fail.status_code == 503
            assert rr_pg_fail.json()["code"] == "SERVICE_UNAVAILABLE"
            assert rr_pg_fail.json()["request_id"] == "req-pg-503"
            assert "postgres" in rr_pg_fail.json()["message"].lower()

            # Restore healthy mock engine before /metrics
            app.state.db_engine = mock_engine

            # /metrics returns Prometheus exposition format with instrumentator + custom domain metrics
            rmet = client.get("/metrics")
            assert rmet.status_code == 200
            assert "http_requests_total" in rmet.text
            assert "http_request_duration_seconds" in rmet.text
            assert "http_requests_in_progress" in rmet.text
            assert "gridsense_bronze_blobs_total" in rmet.text
            assert "gridsense_dependency_up" in rmet.text
        finally:
            app.state.db_engine = orig_engine
            app.state.check_azurite = orig_checker
