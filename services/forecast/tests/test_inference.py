from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.core.errors import ApiError
from app.ml.calendar_features import calendar_features
from app.ml.inference import IST, build_inputs
from app.services.forecast_service import HOUR, ForecastService, origin_for_day


def make_service(bundle, repo):
    return ForecastService(repo, bundle, {date(2024, 8, 15)}, 3)


def test_input_shapes(bundle, repo):
    origin = origin_for_day(date(2024, 9, 20))
    hist = pd.date_range(end=origin, periods=168, freq="h")
    all_idx = hist.append(pd.date_range(origin + HOUR, periods=24, freq="h"))
    f = repo.frames["F01"]
    x, fut, fid = build_inputs(bundle.cfg, "F01", f["load_kw"], f["is_estimated"], repo.wx.reindex(all_idx),
                               origin, set())
    assert x.shape == (1, 168, 9) and fut.shape == (1, 24, 7) and fid.tolist() == [0]


def test_holiday_flag():
    idx = pd.date_range("2024-08-15", periods=24, freq="h", tz=IST)
    assert calendar_features(idx, {date(2024, 8, 15)})[:, 4].all()
    assert not calendar_features(idx + pd.Timedelta(days=1), {date(2024, 8, 15)})[:, 4].any()


def test_no_future_leakage(bundle, repo):
    svc, origin = make_service(bundle, repo), origin_for_day(date(2024, 9, 20))
    before, _, _ = svc.compute_points("F01", origin)
    repo.frames["F01"].loc[origin + HOUR:, "load_kw"] = 999.0       # tamper with everything after the origin
    after, _, _ = svc.compute_points("F01", origin)
    np.testing.assert_allclose(before.to_numpy(), after.to_numpy())


def test_insufficient_history_is_reported(bundle, repo):
    svc = make_service(bundle, repo)
    f = repo.frames["F01"]
    repo.frames["F01"] = f.drop(f.index[-50:-40])                    # 10-hour hole inside the history window
    with pytest.raises(ApiError) as e:
        svc.compute_points("F01", svc.default_origin("F01"))
    assert e.value.status_code == 409 and e.value.code == "insufficient_history"


def test_missing_future_weather_degrades(bundle, repo):
    svc = make_service(bundle, repo)
    origin = origin_for_day(date(2024, 9, 20))
    repo.wx = repo.wx.loc[:origin]                                    # no weather for the target day
    _, notes, degraded = svc.compute_points("F01", origin)
    assert degraded and "persistence" in notes[0]
