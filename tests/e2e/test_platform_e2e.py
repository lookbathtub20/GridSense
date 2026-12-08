"""Full Docker Compose End-to-End integration test against Nginx gateway."""
from __future__ import annotations

import os
import time
import uuid

import httpx

GATEWAY_URL = os.getenv("GRIDSENSE_GATEWAY_URL", "http://localhost:8080").rstrip("/")
PROMETHEUS_URL = os.getenv("GRIDSENSE_PROMETHEUS_URL", "http://localhost:9090").rstrip("/")


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Request-ID": f"e2e-{uuid.uuid4().hex[:8]}",
    }


def test_full_platform_e2e_flow():
    with httpx.Client(base_url=GATEWAY_URL, timeout=15.0) as client:
        # 1. Login (admin + operator) and verify /auth/me + X-Request-ID propagation
        r_admin = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "admin123"},
            headers={"X-Request-ID": "e2e-login-admin"},
        )
        assert r_admin.status_code == 200, r_admin.text
        assert r_admin.headers.get("X-Request-ID") == "e2e-login-admin"
        admin_token = r_admin.json()["access_token"]

        r_op = client.post(
            "/api/v1/auth/login",
            json={"username": "operator", "password": "operator123"},
        )
        assert r_op.status_code == 200, r_op.text
        op_token = r_op.json()["access_token"]

        r_me = client.get("/api/v1/auth/me", headers=_headers(op_token))
        assert r_me.status_code == 200
        assert r_me.json()["role"] == "operator"

        # 2. Azurite Bronze upload & SHA-256 deduplication check
        unique_csv = (
            f"feeder_id,timestamp,load_kw,unit\nF01,2024-09-30 00:00,{time.time():.3f},kW\n"
        ).encode("utf-8")
        fname = f"e2e_probe_{uuid.uuid4().hex[:6]}.csv"
        ru1 = client.post(
            "/api/v1/platform/bronze/upload",
            headers=_headers(admin_token),
            files={"file": (fname, unique_csv, "text/csv")},
            data={"dataset": "e2e_smoke"},
        )
        assert ru1.status_code == 201, ru1.text
        assert ru1.json()["status"] == "landed"
        assert ru1.json()["skipped"] is False

        ru2 = client.post(
            "/api/v1/platform/bronze/upload",
            headers=_headers(admin_token),
            files={"file": (fname, unique_csv, "text/csv")},
            data={"dataset": "e2e_smoke"},
        )
        assert ru2.status_code == 200, ru2.text
        assert ru2.json()["status"] == "duplicate_skipped"
        assert ru2.json()["skipped"] is True
        assert ru2.json()["sha256_hash"] == ru1.json()["sha256_hash"]

        # 3. Platform status, drift & models
        r_plat = client.get("/api/v1/platform/pipeline-status", headers=_headers(admin_token))
        assert r_plat.status_code == 200, r_plat.text
        assert "runs" in r_plat.json()
        assert "bronze_blobs" in r_plat.json()

        r_drift = client.get("/api/v1/platform/drift", headers=_headers(admin_token))
        assert r_drift.status_code == 200
        assert "items" in r_drift.json()

        # 4. Anomaly list
        r_anom = client.get("/api/v1/anomalies?top_k=5", headers=_headers(op_token))
        assert r_anom.status_code == 200, r_anom.text
        assert "items" in r_anom.json()
        assert "model_version" in r_anom.json()

        # 5. Forecast summary
        r_fcast = client.get("/api/v1/forecast/summary", headers=_headers(op_token))
        assert r_fcast.status_code == 200, r_fcast.text
        assert "items" in r_fcast.json()
        assert "model_version" in r_fcast.json()

        # 6. Knowledge Assistant RAG ask (grounded citation + out-of-scope refusal)
        r_rag_ok = client.post(
            "/api/v1/ask",
            headers=_headers(op_token),
            json={
                "question": "What is the manual re-energisation rule after a feeder trip in urban areas?"
            },
        )
        assert r_rag_ok.status_code == 200, r_rag_ok.text
        rag_body = r_rag_ok.json()
        assert rag_body["refused"] is False
        assert len(rag_body["citations"]) >= 1
        assert "SOP-02" in rag_body["citations"][0]["document"]

        r_rag_refuse = client.post(
            "/api/v1/ask",
            headers=_headers(op_token),
            json={"question": "How do I bake sourdough bread on Mars?"},
        )
        assert r_rag_refuse.status_code == 200, r_rag_refuse.text
        assert r_rag_refuse.json()["refused"] is True
        assert "Insufficient evidence in current SOPs" in r_rag_refuse.json()["answer"]

        # 7. Complaint triage (Step 1-4: hazard escalation & mandatory approval gate)
        r_triage = client.post(
            "/api/v1/triage",
            headers=_headers(op_token),
            json={
                "text": "Fallen live wire sparking near Hospital Road!",
                "area_text": "Hospital Road",
                "channel": "call_center",
            },
        )
        assert r_triage.status_code == 202, r_triage.text
        triage_body = r_triage.json()
        run_id = triage_body["run_id"]
        assert triage_body["status"] in ("escalated", "awaiting_approval")
        assert triage_body["priority_tier"] == "P1_CRITICAL"

        # 8. Human approval dispatch (Step 5: idempotent crew dispatch)
        r_app1 = client.post(
            f"/api/v1/triage/{run_id}/approve",
            headers=_headers(op_token),
            json={"decision": "approve", "approved_by": "operator", "notes": "E2E approved"},
        )
        assert r_app1.status_code == 200, r_app1.text
        app1_body = r_app1.json()
        assert app1_body["status"] == "approved"
        assert app1_body["dispatch_action"] is not None
        action_id = app1_body["dispatch_action"]["action_id"]

        # Idempotent replay
        r_app2 = client.post(
            f"/api/v1/triage/{run_id}/approve",
            headers=_headers(op_token),
            json={"decision": "approve", "approved_by": "operator"},
        )
        assert r_app2.status_code == 200
        assert r_app2.json()["dispatch_action"]["action_id"] == action_id

        # 9. Prometheus /metrics verification via gateway + Prometheus API
        r_met = client.get("/metrics")
        assert r_met.status_code == 200
        assert "http_requests_total" in r_met.text

        # Console root served cleanly through gateway
        r_ui = client.get("/")
        assert r_ui.status_code == 200
        assert "GridSense Control Room" in r_ui.text

    # Verify Prometheus scrape config targets if Prometheus port is exposed
    try:
        r_prom = httpx.get(f"{PROMETHEUS_URL}/api/v1/targets", timeout=5.0)
        if r_prom.status_code == 200:
            active_jobs = {
                t.get("labels", {}).get("job")
                for t in r_prom.json().get("data", {}).get("activeTargets", [])
            }
            assert {
                "platform-api",
                "anomaly-api",
                "forecast-api",
                "knowledge-api",
                "agent-api",
            }.issubset(active_jobs)
    except httpx.HTTPError:
        pass
