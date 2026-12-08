"""Scheduled batch forecast job: idempotently upserts `public.forecasts` and `public.forecast_errors`.

    python -m jobs.forecast_batch                       # latest available day
    python -m jobs.forecast_batch --issue-date 2024-09-30 --backfill-days 7
"""
import argparse
from datetime import date
import json
import sys

import numpy as np
import pandas as pd

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.log import setup_logging
from app.core.observability import FORECAST_WAPE
from app.ml.bundle import resolve_and_load
from app.ml.calendar_features import load_holidays
from app.ml.inference import IST
from app.repositories.data_repo import DataRepo
from app.services.forecast_service import HOUR, ForecastService, origin_for_day


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-date", help="IST day to forecast, YYYY-MM-DD (default: day after latest data)")
    ap.add_argument("--backfill-days", type=int, default=7)
    args = ap.parse_args(argv)

    s = get_settings()
    setup_logging(s.log_level)
    bundle, repo = resolve_and_load(s), DataRepo(s.database_url)
    svc = ForecastService(repo, bundle, load_holidays(s.holidays_csv), s.max_history_gap_hours)

    written_forecasts, written_errors, failed = 0, 0, []
    for f in bundle.cfg["feeders"]:
        try:
            base = origin_for_day(date.fromisoformat(args.issue_date)) if args.issue_date else svc.default_origin(f)
            for k in range(args.backfill_days - 1, -1, -1):
                origin = base - k * 24 * HOUR
                points, _, _ = svc.compute_points(f, origin)
                written_forecasts += repo.upsert_forecasts(
                    [
                        {
                            "feeder_id": f,
                            "target_ts": ts.to_pydatetime(),
                            "predicted_kw": round(float(v), 3),
                            "model_version": bundle.version,
                        }
                        for ts, v in points.items()
                    ]
                )

                # Compute & upsert daily WAPE/RMSE if actual measured load exists for target window
                actuals = repo.load_series(f, points.index[0], points.index[-1])
                if not actuals.empty:
                    df_eval = pd.DataFrame(
                        {
                            "actual": actuals["load_kw"],
                            "pred": points,
                            "est": actuals["is_estimated"],
                        }
                    ).dropna()
                    df_eval = df_eval[~df_eval["est"].astype(bool)]
                    if not df_eval.empty and df_eval["actual"].sum() > 0:
                        err = df_eval["actual"] - df_eval["pred"]
                        wape = round(float(err.abs().sum() / df_eval["actual"].sum() * 100.0), 4)
                        rmse = round(float(np.sqrt((err**2).mean())), 4)
                        target_day = pd.Timestamp(points.index[0]).tz_convert(IST).date()
                        written_errors += repo.upsert_forecast_errors(
                            [
                                {
                                    "feeder_id": f,
                                    "day": target_day,
                                    "wape": wape,
                                    "rmse": rmse,
                                    "model_version": bundle.version,
                                }
                            ]
                        )
                        FORECAST_WAPE.labels(feeder_id=f, model_version=bundle.version).set(wape)
        except ApiError as e:
            failed.append({"feeder": f, "code": e.code, "message": e.message})

    print(
        json.dumps(
            {
                "model_version": bundle.version,
                "forecasts_written": written_forecasts,
                "errors_written": written_errors,
                "failed": failed,
            }
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
