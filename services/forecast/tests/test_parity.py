"""Train/serve parity: the serving feature code must rebuild the exact inputs the model saw in Colab, and the
loaded weights must reproduce Colab's kW forecasts. Needs torch, models/forecast/champion and dev_data."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("torch")
from app.ml.bundle import load_bundle                      # noqa: E402
from app.ml.calendar_features import load_holidays         # noqa: E402
from app.ml.inference import build_inputs, predict         # noqa: E402

SVC = Path(__file__).resolve().parents[1]
MODEL = SVC.parents[1] / "models/forecast/champion"
DEV = SVC / "dev_data"
pytestmark = pytest.mark.skipif(not ((MODEL / "golden_meta.json").exists() and (DEV / "feeders.csv").exists()),
                                reason="model artifacts or dev_data missing")


def test_golden_windows_reproduce_colab_forecasts():
    bundle, cfg = load_bundle(MODEL), json.loads((MODEL / "config.json").read_text())
    meta, g = json.loads((MODEL / "golden_meta.json").read_text()), np.load(MODEL / "golden_sample.npz")
    toutc = lambda ix: ix.tz_localize("Asia/Kolkata").tz_convert("UTC")
    load = pd.read_csv(DEV / "clean_load_wide_IST.csv.gz", index_col=0, parse_dates=True); load.index = toutc(load.index)
    wx = pd.read_csv(DEV / "weather_wide_IST.csv.gz", index_col=0, parse_dates=True); wx.index = toutc(wx.index)
    zone = pd.read_csv(DEV / "feeders.csv").set_index("feeder_id")["zone"]
    hol = load_holidays(SVC / "app/resources/holidays.csv")
    for j, m in enumerate(meta):
        f = m["feeder"]
        origin = pd.Timestamp(m["origin_ts_IST"]).tz_localize("Asia/Kolkata").tz_convert("UTC")
        est = pd.Series(g["x"][j, :, 8] > 0.5, index=pd.date_range(end=origin, periods=168, freq="h"))
        w = pd.DataFrame({"temp_c": wx[zone[f]], "humidity_pct": wx["hum_" + zone[f]]})
        x, fut, fid = build_inputs(cfg, f, load[f], est, w, origin, hol)
        np.testing.assert_allclose(x, g["x"][j:j + 1], atol=1e-5)          # inputs identical to training
        np.testing.assert_allclose(fut, g["fut"][j:j + 1], atol=1e-5)
        np.testing.assert_allclose(predict(bundle, x, fut, fid), np.array(m["kw_pred"]), atol=0.01)
