from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import numpy as np
from fastapi.testclient import TestClient

from app.api.v1 import platform as platform_api
from app.core.metrics import FEATURE_DRIFT_PSI, QUARANTINE_ROWS_TOTAL
from app.main import app
from app.pipelines.bronze_storage import BronzeStorageClient


class _FakeBlobClient:
    def __init__(self, store: dict[str, dict], name: str):
        self.store = store
        self.name = name

    def upload_blob(self, data, overwrite=True, metadata=None):
        raw = data.read() if hasattr(data, "read") else bytes(data)
        self.store[self.name] = {"data": raw, "metadata": dict(metadata or {})}

    def get_blob_properties(self):
        if self.name not in self.store:
            raise KeyError(self.name)
        return SimpleNamespace(metadata=self.store[self.name]["metadata"])

    def download_blob(self):
        data = self.store[self.name]["data"]
        return SimpleNamespace(readall=lambda: data)


class _FakeContainerClient:
    def __init__(self, store: dict[str, dict]):
        self.store = store
        self.created = False

    def create_container(self):
        from azure.core.exceptions import ResourceExistsError

        if self.created:
            raise ResourceExistsError("exists")
        self.created = True

    def get_blob_client(self, blob_path: str):
        return _FakeBlobClient(self.store, blob_path)


class _FakeBlobServiceClient:
    def __init__(self):
        self.store: dict[str, dict] = {}
        self.container = _FakeContainerClient(self.store)

    def get_container_client(self, name: str):
        return self.container


class _FakeResult:
    def __init__(self, scalar_val=None, rows=None):
        self._scalar = scalar_val
        self._rows = rows or []

    def scalar(self):
        return self._scalar

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


def _build_fake_db_engine(manifest_hashes: dict[str, str] | None = None):
    manifest_hashes = manifest_hashes if manifest_hashes is not None else {}

    def _execute(stmt, params=None):
        sql = str(stmt)
        params = params or {}
        if "SELECT COUNT(*) FROM public.meter_readings" in sql:
            return _FakeResult(scalar_val=3858534)
        if "SELECT COUNT(*) FROM public.clean_load" in sql:
            return _FakeResult(scalar_val=181952)
        if "SELECT COUNT(*) FROM public.weather" in sql:
            return _FakeResult(scalar_val=60091)
        if "SELECT COUNT(*) FROM public.quarantine_rows" in sql:
            return _FakeResult(scalar_val=6447)
        if "SELECT MAX(ingested_at) FROM public.quarantine_rows" in sql:
            return _FakeResult(scalar_val=datetime(2024, 10, 1, 0, 0, tzinfo=timezone.utc))
        if "GROUP BY source_file, reason" in sql:
            return _FakeResult(
                rows=[
                    ("feeder_load_raw.csv.gz", "impossible_load_kw", 121),
                    ("weather_raw.csv.gz", "impossible_weather_value", 26),
                ]
            )
        if "SELECT status, COUNT(*) FROM bronze.blob_manifest" in sql:
            return _FakeResult(rows=[("processed", 17)])
        if "FROM bronze.pipeline_runs" in sql:
            return _FakeResult(
                rows=[
                    (
                        "ingest-20241001T000000Z-abc12345",
                        "succeeded",
                        datetime(2024, 10, 1, 0, 0, tzinfo=timezone.utc),
                        4107024,
                        6447,
                    )
                ]
            )
        if "SELECT blob_path FROM bronze.blob_manifest WHERE sha256_hash" in sql:
            sha = params.get("sha")
            for bpath, bsha in manifest_hashes.items():
                if bsha == sha:
                    return _FakeResult(rows=[(bpath,)])
            return _FakeResult(rows=[])
        if "INSERT INTO bronze.blob_manifest" in sql:
            manifest_hashes[params["blob_path"]] = params["sha256_hash"]
            return _FakeResult()
        if "SELECT load_kw FROM public.clean_load WHERE ts_start <" in sql:
            return _FakeResult(rows=[(float(v),) for v in np.linspace(100, 500, 100)])
        if "SELECT load_kw FROM public.clean_load WHERE ts_start >=" in sql:
            return _FakeResult(rows=[(float(v),) for v in np.linspace(105, 505, 100)])
        if "SELECT temp_c FROM public.weather WHERE ts_start <" in sql:
            return _FakeResult(rows=[(float(v),) for v in np.linspace(15, 38, 100)])
        if "SELECT temp_c FROM public.weather WHERE ts_start >=" in sql:
            return _FakeResult(rows=[(float(v),) for v in np.linspace(28, 42, 100)])
        return _FakeResult()

    conn = MagicMock()
    conn.execute.side_effect = _execute
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = conn
    engine.begin.return_value.__enter__.return_value = conn
    return engine


def _get_token(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return r.json()["access_token"]


def test_platform_routes_forbid_non_admin_roles():
    with TestClient(app) as client:
        for role_user, role_pw in [
            ("operator", "operator123"),
            ("engineer", "engineer123"),
            ("planner", "planner123"),
        ]:
            token = _get_token(client, role_user, role_pw)
            headers = {"Authorization": f"Bearer {token}"}
            for path in [
                "/api/v1/platform/pipeline-status",
                "/api/v1/platform/drift",
                "/api/v1/platform/models",
            ]:
                r = client.get(path, headers=headers)
                assert r.status_code == 403
                body = r.json()
                assert body["code"] == "FORBIDDEN"
                assert {"code", "message", "request_id"} <= body.keys()

            ru = client.post(
                "/api/v1/platform/bronze/upload",
                headers=headers,
                files={"file": ("sample.csv", b"a,b\n1,2\n", "text/csv")},
                data={"dataset": "manual"},
            )
            assert ru.status_code == 403
            assert {"code", "message", "request_id"} <= ru.json().keys()


def test_platform_ops_endpoints_schema_and_prometheus(monkeypatch):
    def _mock_mlflow_get(url, timeout=3.0):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "registered_models": [
                {
                    "name": "gridsense-forecast-gru",
                    "aliases": [
                        {"alias": "champion", "version": "2"},
                        {"alias": "challenger", "version": "3"},
                    ],
                    "latest_versions": [
                        {"version": "2", "tags": [{"key": "primary_metric", "value": "0.064"}]},
                    ],
                }
            ]
        }
        return resp

    monkeypatch.setattr(platform_api.httpx, "get", _mock_mlflow_get)

    with TestClient(app) as client:
        orig_engine = app.state.db_engine
        orig_bronze = getattr(app.state, "bronze_client", None)
        try:
            app.state.db_engine = _build_fake_db_engine()
            app.state.bronze_client = BronzeStorageClient(
                container_name="gridsense-bronze",
                blob_service_client=_FakeBlobServiceClient(),
            )

            token = _get_token(client, "admin", "admin123")
            headers = {"Authorization": f"Bearer {token}"}

            # 1. GET /api/v1/platform/pipeline-status
            r1 = client.get("/api/v1/platform/pipeline-status", headers=headers)
            assert r1.status_code == 200
            p_data = r1.json()
            assert len(p_data["runs"]) == 1
            assert {"run_id", "status", "started", "rows_in", "rows_quarantined"} <= p_data["runs"][0].keys()
            assert p_data["runs"][0]["rows_quarantined"] == 6447
            assert p_data["bronze_blobs"]["processed"] == 17
            assert QUARANTINE_ROWS_TOTAL.labels(
                source_file="feeder_load_raw.csv.gz", reason="impossible_load_kw"
            )._value.get() == 121

            # 2. GET /api/v1/platform/drift
            r2 = client.get("/api/v1/platform/drift", headers=headers)
            assert r2.status_code == 200
            d_items = r2.json()["items"]
            assert len(d_items) == 2
            for item in d_items:
                assert {"model", "feature", "psi", "status"} <= item.keys()
                assert item["status"] in {"stable", "moderate_drift", "major_drift"}
            assert FEATURE_DRIFT_PSI.labels(model="forecast", feature="load_kw")._value.get() >= 0.0

            # 3. GET /api/v1/platform/models
            r3 = client.get("/api/v1/platform/models", headers=headers)
            assert r3.status_code == 200
            models = r3.json()["models"]
            assert len(models) == 1
            assert models[0]["name"] == "gridsense-forecast-gru"
            assert models[0]["champion"] == "2"
            assert models[0]["challenger"] == "3"
            assert models[0]["metric"] == 0.064

            # 4. Fail-soft when MLflow is unreachable
            def _failing_get(url, timeout=3.0):
                raise httpx.ConnectError("mlflow down")

            monkeypatch.setattr(platform_api.httpx, "get", _failing_get)
            r3_soft = client.get("/api/v1/platform/models", headers=headers)
            assert r3_soft.status_code == 200
            assert r3_soft.json() == {"models": []}

            # 5. POST /api/v1/platform/bronze/upload (first upload -> 201 landed, duplicate -> 200 skipped)
            csv_bytes = b"feeder_id,timestamp,load_kw,unit\nF01,2024-09-30 00:00,450.2,kW\n"
            ru1 = client.post(
                "/api/v1/platform/bronze/upload",
                headers=headers,
                files={"file": ("extra_load.csv", csv_bytes, "text/csv")},
                data={"dataset": "feeder_load"},
            )
            assert ru1.status_code == 201
            assert ru1.json()["status"] == "landed"
            assert ru1.json()["skipped"] is False
            assert ru1.json()["blob_path"] == "raw/feeder_load/extra_load.csv"

            ru2 = client.post(
                "/api/v1/platform/bronze/upload",
                headers=headers,
                files={"file": ("extra_load.csv", csv_bytes, "text/csv")},
                data={"dataset": "feeder_load"},
            )
            assert ru2.status_code == 200
            assert ru2.json()["status"] == "duplicate_skipped"
            assert ru2.json()["skipped"] is True
            assert ru2.json()["sha256_hash"] == ru1.json()["sha256_hash"]
        finally:
            app.state.db_engine = orig_engine
            app.state.bronze_client = orig_bronze


def test_psi_classification_thresholds():
    rng = np.random.default_rng(42)
    ref = rng.normal(100, 10, 500)
    same = rng.normal(100, 10, 500)
    shifted = rng.normal(130, 15, 500)

    psi_low = platform_api.compute_psi(ref, same)
    psi_high = platform_api.compute_psi(ref, shifted)
    assert platform_api.psi_status(psi_low) == "stable"
    assert platform_api.psi_status(psi_high) == "major_drift"
    assert platform_api.psi_status(0.15) == "moderate_drift"
