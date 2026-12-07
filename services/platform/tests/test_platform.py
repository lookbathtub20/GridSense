from fastapi.testclient import TestClient
from app.main import app
 
 
def _get_token(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return r.json()["access_token"]
 
 
def test_platform_routes_forbid_non_admin():
    with TestClient(app) as client:
        token = _get_token(client, "operator", "operator123")
        r = client.get("/api/v1/platform/pipeline-status", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 403
        assert {"code", "message", "request_id"} <= r.json().keys()
 
 
def test_platform_routes_allow_admin():
    with TestClient(app) as client:
        token = _get_token(client, "admin", "admin123")
        headers = {"Authorization": f"Bearer {token}"}
 
        r1 = client.get("/api/v1/platform/pipeline-status", headers=headers)
        assert r1.status_code == 200
        assert "runs" in r1.json()
 
        r2 = client.get("/api/v1/platform/drift", headers=headers)
        assert r2.status_code == 200
        assert len(r2.json()["items"]) == 2
 
        r3 = client.get("/api/v1/platform/models", headers=headers)
        assert r3.status_code == 200
        assert "models" in r3.json()
