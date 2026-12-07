import jwt
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app.core.config import settings
from app.main import app
 
 
def _make_token(role: str = "operator") -> str:
    payload = {"sub": "testuser", "role": role, "exp": datetime.now(timezone.utc) + timedelta(hours=1)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
 
 
def test_anomalies_requires_auth():
    with TestClient(app) as client:
        r = client.get("/api/v1/anomalies")
        assert r.status_code == 401
        assert {"code", "message", "request_id"} <= r.json().keys()
 
 
def test_anomalies_list_and_404():
    headers = {"Authorization": f"Bearer {_make_token('operator')}"}
    with TestClient(app) as client:
        r = client.get("/api/v1/anomalies?top_k=5", headers=headers)
        assert r.status_code == 200
        assert "items" in r.json()
 
        r404 = client.get("/api/v1/anomalies/M999999", headers=headers)
        assert r404.status_code == 404
