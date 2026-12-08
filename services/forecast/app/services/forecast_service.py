import re
from datetime import date

import numpy as np
import pandas as pd

from app.core.errors import ApiError
from app.ml.bundle import ModelBundle
from app.ml.inference import IST, build_inputs, predict
from app.schemas.forecast import (
    Accuracy,
    AccuracyMetrics,
    Forecast,
    ForecastSummary,
    Point,
    SummaryItem,
)

HOUR = pd.Timedelta(hours=1)


def origin_for_day(day: date) -> pd.Timestamp:
    """Forecast for IST calendar day D is issued at 23:00 IST on D-1, aligned to UTC hour start."""
    return (pd.Timestamp(day, tz=IST) - HOUR).tz_convert("UTC").floor("h")


class ForecastService:
    def __init__(self, repo, bundle: ModelBundle, holidays: set[date], max_gap_hours: int = 3):
        self.repo, self.bundle, self.holidays, self.max_gap = repo, bundle, holidays, max_gap_hours
        self.L, self.H = bundle.cfg["L"], bundle.cfg["H"]

    def _zone(self, feeder_id: str) -> str:
        zone = self.repo.feeder_zone(feeder_id) if feeder_id in self.bundle.cfg["feeders"] else None
        if zone is None:
            raise ApiError(404, "NOT_FOUND", f"Unknown feeder '{feeder_id}'")
        return zone

    def default_origin(self, feeder_id: str) -> pd.Timestamp:
        last = self.repo.latest_load_ts(feeder_id)
        if last is None:
            raise ApiError(409, "no_data", f"No load data for {feeder_id}")
        last_ist = pd.Timestamp(last).tz_convert(IST)
        cand = last_ist.normalize() + pd.Timedelta(hours=23)
        if cand > last_ist:
            cand -= pd.Timedelta(days=1)
        return cand.tz_convert("UTC").floor("h")

    def _prepare_weather(self, zone: str, hist: pd.DatetimeIndex, fut: pd.DatetimeIndex) -> tuple[pd.DataFrame, list[str], bool]:
        notes, degraded = [], False
        all_idx = hist.append(fut)
        wx = self.repo.weather(zone, all_idx[0], all_idx[-1]).reindex(all_idx)
        wx.loc[~wx["temp_c"].between(5, 48), "temp_c"] = np.nan
        wx["humidity_pct"] = wx["humidity_pct"].clip(0, 100)
        miss_fut = wx.loc[fut].isna().any(axis=1)
        if miss_fut.any():
            degraded = True
            notes.append(
                f"weather missing for {int(miss_fut.sum())} of {len(fut)} target hours; "
                "used same-hour-yesterday persistence"
            )
            for ts in fut[miss_fut.to_numpy()]:
                prev = ts - 24 * HOUR
                while prev not in wx.index or wx.loc[prev].isna().any():
                    prev = prev - 24 * HOUR
                    if prev < hist[0]:
                        break
                if prev in wx.index:
                    wx.loc[ts] = wx.loc[prev]
        wx = wx.interpolate(limit_direction="both")
        if wx.isna().any().any():
            raise ApiError(409, "no_weather", f"No weather data available for zone {zone}")
        return wx, notes, degraded

    def compute_points(self, feeder_id: str, origin: pd.Timestamp) -> tuple[pd.Series, list[str], bool]:
        zone = self._zone(feeder_id)
        L, H = self.L, self.H
        hist = pd.date_range(end=origin, periods=L, freq="h")
        fut = pd.date_range(start=origin + HOUR, periods=H, freq="h")

        raw = self.repo.load_series(feeder_id, hist[0], origin)
        load = raw["load_kw"].reindex(hist)
        est_raw = raw["is_estimated"].reindex(hist)
        est = est_raw.where(est_raw.notna(), False).astype(bool)
        filled = load.interpolate(limit=self.max_gap, limit_direction="both")
        missing = int(filled.isna().sum())
        if missing:
            raise ApiError(
                409,
                "insufficient_history",
                f"{missing} of {L} history hours are missing or in gaps longer than {self.max_gap}h",
            )
        est = est | load.isna()

        wx, notes, degraded = self._prepare_weather(zone, hist, fut)
        x, f, fid = build_inputs(self.bundle.cfg, feeder_id, filled, est, wx, origin, self.holidays)
        return pd.Series(predict(self.bundle, x, f, fid), index=fut), notes, degraded

    def compute_extended_points(
        self, feeder_id: str, origin: pd.Timestamp, horizon: int
    ) -> tuple[pd.Series, list[str], bool]:
        """Compute 24h direct forecast, or autoregressively roll forward for 25..168h."""
        base_series, notes, degraded = self.compute_points(feeder_id, origin)
        if horizon <= self.H:
            return base_series, notes, degraded

        zone = self._zone(feeder_id)
        init_hist = pd.date_range(end=origin, periods=self.L, freq="h")
        raw_hist = self.repo.load_series(feeder_id, init_hist[0], origin)
        load_buf = raw_hist["load_kw"].reindex(init_hist).interpolate(limit=self.max_gap, limit_direction="both")
        est_raw = raw_hist["is_estimated"].reindex(init_hist)
        est_buf = est_raw.where(est_raw.notna(), True).astype(bool)

        preds = [base_series]
        load_buf = pd.concat([load_buf, base_series])
        est_buf = pd.concat([est_buf, pd.Series(True, index=base_series.index)])

        steps_needed = int(np.ceil(horizon / self.H))
        degraded = True
        notes.append(f"Extended horizon ({horizon}h > {self.H}h) rolled forward autoregressively")

        cur_origin = origin + self.H * HOUR
        for _ in range(1, steps_needed):
            hist = pd.date_range(end=cur_origin, periods=self.L, freq="h")
            fut = pd.date_range(start=cur_origin + HOUR, periods=self.H, freq="h")
            wx, w_notes, _ = self._prepare_weather(zone, hist, fut)
            x, f, fid = build_inputs(
                self.bundle.cfg,
                feeder_id,
                load_buf.reindex(hist),
                est_buf.reindex(hist).fillna(True),
                wx,
                cur_origin,
                self.holidays,
            )
            block = pd.Series(predict(self.bundle, x, f, fid), index=fut)
            preds.append(block)
            load_buf = pd.concat([load_buf, block])
            est_buf = pd.concat([est_buf, pd.Series(True, index=block.index)])
            cur_origin += self.H * HOUR
            for n in w_notes:
                if n not in notes:
                    notes.append(n)

        return pd.concat(preds).iloc[:horizon], notes, degraded

    def get_forecast(self, feeder_id: str, horizon: int = 24, origin: pd.Timestamp | None = None) -> Forecast:
        self._zone(feeder_id)
        origin = origin if origin is not None else self.default_origin(feeder_id)
        req_span = max(self.H, horizon)
        stored = self.repo.read_forecast(
            feeder_id, origin + HOUR, origin + req_span * HOUR, self.bundle.version
        )
        if len(stored) >= req_span:
            series, notes, degraded, source = stored["predicted_kw"].iloc[:req_span], [], False, "database"
        else:
            series, notes, degraded = self.compute_extended_points(feeder_id, origin, horizon)
            source = "on_demand"
        series = series.iloc[:horizon]
        return Forecast(
            feeder_id=feeder_id,
            model_version=self.bundle.version,
            issued_at=origin.to_pydatetime(),
            source=source,
            degraded=degraded,
            notes=notes,
            points=[
                Point(target_ts=ts.to_pydatetime(), predicted_kw=round(float(v), 2))
                for ts, v in series.items()
            ],
        )

    def summary(self, day: date | None = None) -> ForecastSummary:
        items, unavailable, days = [], [], []
        for f in self.bundle.cfg["feeders"]:
            try:
                fc = self.get_forecast(f, self.H, origin_for_day(day) if day else None)
            except ApiError:
                unavailable.append(f)
                continue
            peak = max(fc.points, key=lambda p: p.predicted_kw)
            items.append(
                SummaryItem(
                    feeder_id=f,
                    peak_kw=peak.predicted_kw,
                    peak_ts=peak.target_ts,
                    energy_kwh=round(sum(p.predicted_kw for p in fc.points), 1),
                )
            )
            days.append(pd.Timestamp(fc.points[0].target_ts).tz_convert(IST).date())
        return ForecastSummary(
            day=days[0] if days else None,
            model_version=self.bundle.version,
            items=items,
            unavailable=unavailable,
        )

    def accuracy(self, feeder_id: str, window: str) -> Accuracy:
        self._zone(feeder_id)
        mt = re.fullmatch(r"(\d{1,3})([dh])", window)
        if mt is None:
            raise ApiError(422, "VALIDATION_ERROR", "window must look like 7d or 48h")
        hours = int(mt[1]) * (24 if mt[2] == "d" else 1)
        end = self.repo.latest_load_ts(feeder_id)
        if end is None:
            raise ApiError(409, "no_data", f"No load data for {feeder_id}")
        start = end - (hours - 1) * HOUR
        preds = self.repo.read_forecast(feeder_id, start, end, self.bundle.version)["predicted_kw"]
        if preds.empty:
            raise ApiError(404, "no_scored_hours", "No stored forecasts overlap the requested window yet")
        raw = self.repo.load_series(feeder_id, start - 168 * HOUR, end)
        act_all, est = raw["load_kw"], raw["is_estimated"]
        df = pd.DataFrame(
            {
                "actual": act_all.reindex(preds.index),
                "model": preds,
                "naive24": act_all.reindex(preds.index - 24 * HOUR).to_numpy(),
                "naive168": act_all.reindex(preds.index - 168 * HOUR).to_numpy(),
            },
            index=preds.index,
        )
        est_aligned = est.reindex(df.index)
        est_mask = est_aligned.where(est_aligned.notna(), False).astype(bool)
        df = df[~est_mask].dropna()
        if df.empty:
            raise ApiError(404, "no_scored_hours", "No measured hours to score in this window")

        def metrics(col: str) -> AccuracyMetrics:
            err = df["actual"] - df[col]
            return AccuracyMetrics(
                wape=round(float(err.abs().sum() / df["actual"].sum() * 100), 3),
                rmse=round(float(np.sqrt((err**2).mean())), 3),
                mae=round(float(err.abs().mean()), 3),
            )

        m = metrics("model")
        return Accuracy(
            feeder_id=feeder_id,
            window=window,
            n_hours=len(df),
            wape=m.wape,
            rmse=m.rmse,
            mae=m.mae,
            baselines={"naive24": metrics("naive24"), "naive168": metrics("naive168")},
            model_version=self.bundle.version,
        )
