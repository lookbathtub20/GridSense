import re
from datetime import date

import numpy as np
import pandas as pd

from app.core.errors import ApiError
from app.ml.bundle import ModelBundle
from app.ml.inference import IST, build_inputs, predict
from app.schemas.forecast import (Accuracy, AccuracyMetrics, Forecast, ForecastSummary, HistoryPoint, Point, SummaryItem)

HOUR = pd.Timedelta(hours=1)


def origin_for_day(day: date) -> pd.Timestamp:
    """Forecast for IST calendar day D is issued at 23:00 IST on D-1."""
    return (pd.Timestamp(day, tz=IST) - HOUR).tz_convert("UTC")


class ForecastService:
    def __init__(self, repo, bundle: ModelBundle, holidays: set[date], max_gap_hours: int = 3):
        self.repo, self.bundle, self.holidays, self.max_gap = repo, bundle, holidays, max_gap_hours
        self.L, self.H = bundle.cfg["L"], bundle.cfg["H"]

    # ---- helpers
    def _zone(self, feeder_id: str) -> str:
        zone = self.repo.feeder_zone(feeder_id) if feeder_id in self.bundle.cfg["feeders"] else None
        if zone is None:
            raise ApiError(404, "unknown_feeder", f"Unknown feeder '{feeder_id}'")
        return zone

    def _align_to_repo(self, ts: pd.Timestamp, ref: pd.Timestamp | None) -> pd.Timestamp:
        utc = pd.Timestamp(ts).tz_convert("UTC")
        if ref is not None and pd.Timestamp(ref).tz_convert("UTC").minute == 0 and utc.minute != 0:
            # DB stores UTC hour-starts (:00 UTC = :30 IST); snap 23:00 IST (17:30 UTC) -> 22:30 IST (17:00 UTC).
            return utc.floor("h")
        return utc

    def default_origin(self, feeder_id: str) -> pd.Timestamp:
        zone = self._zone(feeder_id)
        last = self.repo.latest_load_ts(feeder_id)
        if last is None:
            raise ApiError(409, "no_data", f"No load data for {feeder_id}")
        latest_wx = self.repo.latest_weather_ts(zone) if hasattr(self.repo, "latest_weather_ts") else None
        if latest_wx is not None and latest_wx < last:
            last = latest_wx
        last_ist = pd.Timestamp(last).tz_convert(IST)
        cand = self._align_to_repo(last_ist.normalize() + pd.Timedelta(hours=23), last)
        if cand > last:
            cand -= pd.Timedelta(days=1)
        return cand.tz_convert("UTC")

    def _load_history_window(self, feeder_id: str, origin: pd.Timestamp, strict: bool = True):
        hist = pd.date_range(end=origin, periods=self.L, freq="h")
        raw = self.repo.load_series(feeder_id, hist[0], origin)
        load = raw["load_kw"].reindex(hist)
        est_raw = raw["is_estimated"].reindex(hist)
        est = est_raw.where(est_raw.notna(), False).astype(bool)
        filled = load.interpolate(limit=self.max_gap, limit_direction="both")
        missing = int(filled.isna().sum())
        if strict and missing:
            raise ApiError(409, "insufficient_history",
                           f"{missing} of {self.L} history hours are missing or in gaps longer than {self.max_gap}h")
        est = est | load.isna()
        return hist, filled, est

    # ---- inference (no HTTP types)
    def compute_points(self, feeder_id: str, origin: pd.Timestamp):
        zone = self._zone(feeder_id)
        L, H = self.L, self.H
        hist, filled, est = self._load_history_window(feeder_id, origin, strict=True)
        fut = pd.date_range(start=origin + HOUR, periods=H, freq="h")

        notes, degraded = [], False
        all_idx = hist.append(fut)
        wx = self.repo.weather(zone, all_idx[0], all_idx[-1]).reindex(all_idx)
        # same weather hygiene as training: implausible values -> NaN, humidity clipped
        wx.loc[~wx["temp_c"].between(5, 48), "temp_c"] = np.nan
        wx["humidity_pct"] = wx["humidity_pct"].clip(0, 100)
        miss_fut = wx.loc[fut].isna().any(axis=1)
        if miss_fut.any():
            degraded = True
            notes.append(f"weather missing for {int(miss_fut.sum())} of {H} target hours; "
                         "used same-hour-yesterday persistence")
            for ts in fut[miss_fut.to_numpy()]:
                wx.loc[ts] = wx.loc[ts - 24 * HOUR]
        wx = wx.interpolate(limit_direction="both")
        if wx.isna().any().any():
            raise ApiError(409, "no_weather", f"No weather data available for zone {zone}")

        x, f, fid = build_inputs(self.bundle.cfg, feeder_id, filled, est, wx, origin, self.holidays)
        return pd.Series(predict(self.bundle, x, f, fid), index=fut), notes, degraded

    # ---- use cases
    def get_forecast(self, feeder_id: str, horizon: int = 24, origin: pd.Timestamp | None = None) -> Forecast:
        self._zone(feeder_id)
        origin = origin if origin is not None else self.default_origin(feeder_id)
        stored = self.repo.read_forecast(feeder_id, origin + HOUR, origin + self.H * HOUR, self.bundle.version)
        if len(stored) >= self.H:
            series, notes, degraded, source = stored["predicted_kw"].iloc[: self.H], [], False, "database"
        else:   # batch has not run yet: fail soft with an on-demand forecast
            series, notes, degraded = self.compute_points(feeder_id, origin)
            source = "on_demand"
        series = series.iloc[:horizon]
        _, filled_hist, est_hist = self._load_history_window(feeder_id, origin, strict=False)
        history = [
            HistoryPoint(
                ts_start=ts.to_pydatetime(),
                load_kw=round(max(float(v), 0.0), 2),
                is_estimated=bool(est_hist.loc[ts]),
            )
            for ts, v in filled_hist.dropna().items()
        ]
        return Forecast(feeder_id=feeder_id, model_version=self.bundle.version, issued_at=origin.to_pydatetime(),
                        source=source, degraded=degraded, notes=notes, history=history,
                        points=[Point(target_ts=ts.to_pydatetime(), predicted_kw=round(float(v), 2))
                                for ts, v in series.items()])

    def summary(self, day: date | None = None) -> ForecastSummary:
        items, unavailable, days = [], [], []
        for f in self.bundle.cfg["feeders"]:
            try:
                origin = (
                    self._align_to_repo(origin_for_day(day), self.repo.latest_load_ts(f))
                    if day
                    else None
                )
                fc = self.get_forecast(f, self.H, origin)
            except ApiError:
                unavailable.append(f)
                continue
            peak = max(fc.points, key=lambda p: p.predicted_kw)
            items.append(SummaryItem(feeder_id=f, peak_kw=peak.predicted_kw, peak_ts=peak.target_ts,
                                     energy_kwh=round(sum(p.predicted_kw for p in fc.points), 1)))
            days.append(pd.Timestamp(fc.points[0].target_ts).tz_convert(IST).date())
        return ForecastSummary(day=days[0] if days else None, model_version=self.bundle.version,
                               items=items, unavailable=unavailable)

    def accuracy(self, feeder_id: str, window: str) -> Accuracy:
        self._zone(feeder_id)
        mt = re.fullmatch(r"(\d{1,3})([dh])", window)
        if mt is None:
            raise ApiError(422, "validation_error", "window must look like 7d or 48h")
        hours = int(mt[1]) * (24 if mt[2] == "d" else 1)
        end = self.repo.latest_load_ts(feeder_id)
        if end is None:
            raise ApiError(409, "no_data", f"No load data for {feeder_id}")
        latest_fc = (
            self.repo.latest_forecast_ts(feeder_id, self.bundle.version)
            if hasattr(self.repo, "latest_forecast_ts")
            else None
        )
        if latest_fc is not None and latest_fc < end:
            end = latest_fc
        start = end - (hours - 1) * HOUR
        preds = self.repo.read_forecast(feeder_id, start, end, self.bundle.version)["predicted_kw"]
        if preds.empty:
            raise ApiError(404, "no_scored_hours", "No stored forecasts overlap the requested window yet")
        raw = self.repo.load_series(feeder_id, start - 168 * HOUR, end)
        act_all, est = raw["load_kw"], raw["is_estimated"]
        df = pd.DataFrame({"actual": act_all.reindex(preds.index), "model": preds,
                           "naive24": act_all.reindex(preds.index - 24 * HOUR).to_numpy(),
                           "naive168": act_all.reindex(preds.index - 168 * HOUR).to_numpy()}, index=preds.index)
        df = df[~est.reindex(df.index).fillna(False).astype(bool)].dropna()   # score only measured hours
        if df.empty:
            raise ApiError(404, "no_scored_hours", "No measured hours to score in this window")

        def metrics(col: str) -> AccuracyMetrics:
            err = df["actual"] - df[col]
            return AccuracyMetrics(wape=round(float(err.abs().sum() / df["actual"].sum() * 100), 3),
                                   rmse=round(float(np.sqrt((err ** 2).mean())), 3),
                                   mae=round(float(err.abs().mean()), 3))

        m = metrics("model")
        return Accuracy(feeder_id=feeder_id, window=window, n_hours=len(df), wape=m.wape, rmse=m.rmse, mae=m.mae,
                        baselines={"naive24": metrics("naive24"), "naive168": metrics("naive168")},
                        model_version=self.bundle.version)
