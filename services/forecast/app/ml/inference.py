from datetime import date
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import torch

from app.ml.bundle import ModelBundle
from app.ml.calendar_features import calendar_features

IST = ZoneInfo("Asia/Kolkata")


def build_inputs(
    cfg: dict,
    feeder_id: str,
    load: pd.Series,
    estimated: pd.Series,
    wx: pd.DataFrame,
    origin: pd.Timestamp,
    holidays: set[date],
):
    """Inputs for one forecast. Feature order and scaling are identical to training:
    X = [load, temp, humidity, hsin, hcos, dsin, dcos, holiday, estimated];
    FUT = [temp, humidity, calendar x5]."""
    L, H = cfg["L"], cfg["H"]
    hist = pd.date_range(end=origin, periods=L, freq="h")
    fut = pd.date_range(start=origin + pd.Timedelta(hours=1), periods=H, freq="h")
    k = cfg["feeders"].index(feeder_id)
    ld = (load.reindex(hist).to_numpy(dtype=float) - cfg["mu"][k]) / cfg["sd"][k]
    sc_t = lambda s: (s.to_numpy(dtype=float) - cfg["t_mu"]) / cfg["t_sd"]
    sc_h = lambda s: (s.to_numpy(dtype=float) - cfg["h_mu"]) / cfg["h_sd"]
    cal_h = calendar_features(hist.tz_convert(IST), holidays)
    cal_f = calendar_features(fut.tz_convert(IST), holidays)
    x = np.column_stack(
        [
            ld,
            sc_t(wx.loc[hist, "temp_c"]),
            sc_h(wx.loc[hist, "humidity_pct"]),
            cal_h,
            estimated.reindex(hist).to_numpy(dtype=float),
        ]
    )
    f = np.column_stack([sc_t(wx.loc[fut, "temp_c"]), sc_h(wx.loc[fut, "humidity_pct"]), cal_f])
    return x[None].astype(np.float32), f[None].astype(np.float32), np.array([k], dtype=np.int64)


def predict(bundle: ModelBundle, x: np.ndarray, fut: np.ndarray, fid: np.ndarray) -> np.ndarray:
    with torch.no_grad():
        out = bundle.model(torch.from_numpy(x), torch.from_numpy(fut), torch.from_numpy(fid)).numpy()[0]
    k = int(fid[0])
    return np.clip(out * bundle.cfg["sd"][k] + bundle.cfg["mu"][k], 0, None)
