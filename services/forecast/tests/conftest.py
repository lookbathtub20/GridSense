import time

import jwt
import numpy as np
import pandas as pd
import pytest
import torch
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.ml.bundle import ModelBundle
from app.ml.model import Forecaster

SECRET = "test-secret"
FEEDERS = ["F01", "F02"]
IDX = pd.date_range("2024-07-31 18:00", periods=24 * 60, freq="h", tz="UTC")


class FakeRepo:
    def __init__(self):
        rng = np.random.default_rng(0)
        hour = IDX.tz_convert("Asia/Kolkata").hour.to_numpy()
        self.frames = {
            f: pd.DataFrame(
                {
                    "load_kw": 50 + 15 * np.sin(2 * np.pi * hour / 24) + rng.normal(0, 1, len(IDX)),
                    "is_estimated": False,
                },
                index=IDX,
            )
            for f in FEEDERS
        }
        self.wx = pd.DataFrame(
            {"temp_c": 27 + 4 * np.sin(2 * np.pi * hour / 24), "humidity_pct": 70.0},
            index=IDX,
        )
        self.forecasts = {}
        self.forecast_errors = {}

    def ping(self):
        return True

    def feeder_zone(self, f):
        return "Z1" if f in self.frames else None

    def latest_load_ts(self, f):
        return self.frames[f].index.max()

    def load_series(self, f, s, e):
        return self.frames[f].loc[s:e].copy()

    def weather(self, z, s, e):
        return self.wx.loc[s:e].copy()

    def read_forecast(self, f, s, e, v):
        rows = {
            ts: val
            for (ff, ts, vv), val in self.forecasts.items()
            if ff == f and vv == v and s <= ts <= e
        }
        return pd.DataFrame({"predicted_kw": pd.Series(rows, dtype=float)}).sort_index()

    def upsert_forecasts(self, rows):
        for r in rows:
            self.forecasts[(r["feeder_id"], pd.Timestamp(r["target_ts"]), r["model_version"])] = r["predicted_kw"]
        return len(rows)

    def upsert_forecast_errors(self, rows):
        for r in rows:
            self.forecast_errors[(r["feeder_id"], r["day"], r["model_version"])] = (r["wape"], r["rmse"])
        return len(rows)

    def read_latest_wape(self):
        if not self.forecast_errors:
            return [("F01", "test-v1", 3.66)]
        return [(f, v, w) for (f, _, v), (w, _) in self.forecast_errors.items()]


@pytest.fixture
def bundle():
    torch.manual_seed(0)
    cfg = {
        "model_version": "test-v1",
        "data_version": "abc",
        "L": 168,
        "H": 24,
        "n_in": 9,
        "n_fut": 7,
        "hid": 8,
        "emb": 4,
        "feeders": FEEDERS,
        "zones": ["Z1"],
        "mu": [50.0, 50.0],
        "sd": [10.0, 10.0],
        "t_mu": 27.0,
        "t_sd": 4.0,
        "h_mu": 70.0,
        "h_sd": 5.0,
    }
    model = Forecaster(n_in=9, n_fut=7, n_feeders=2, hid=8, emb=4, H=24).eval()
    return ModelBundle(model, cfg, "test-v1", "test", pd.Timestamp.now(tz="UTC").to_pydatetime())


@pytest.fixture
def repo():
    return FakeRepo()


@pytest.fixture
def client(tmp_path, bundle, repo):
    hol = tmp_path / "holidays.csv"
    hol.write_text("date,name,note\n2024-08-15,Independence Day,x\n", encoding="utf-8")
    s = Settings(jwt_secret=SECRET, holidays_csv=str(hol), database_url="sqlite://")
    with TestClient(create_app(settings=s, repo=repo, bundle=bundle)) as c:
        yield c


def token(role="operator"):
    return jwt.encode({"sub": "tester", "role": role, "exp": int(time.time()) + 600}, SECRET, algorithm="HS256")


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {token('operator')}"}
