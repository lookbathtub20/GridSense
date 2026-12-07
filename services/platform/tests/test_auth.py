from fastapi.testclient import TestClient
from app.main import app

def test_login_and_me_success():
    with TestClient(app) as client:
        r = client.post("/api/v1/auth/login", json={"username": "operator", "password": "operator123"})
        assert r.status_code == 200
        token = r.json()["access_token"]

        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json() == {"username": "operator", "role": "operator"}

def test_me_requires_token():
    with TestClient(app) as client:
        r = client.get("/api/v1/auth/me")
        assert r.status_code == 401
        body = r.json()
        assert {"code", "message", "request_id"} <= body.keys()