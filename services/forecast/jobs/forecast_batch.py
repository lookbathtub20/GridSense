"""Scheduled job: write forecasts to the `forecasts` table. Safe to retry (upsert on the primary key).

    python -m jobs.forecast_batch                       # latest available day
    python -m jobs.forecast_batch --issue-date 2024-09-30 --backfill-days 7
"""
import argparse
import json
import sys
from datetime import date

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.log import setup_logging
from app.ml.bundle import resolve_and_load
from app.ml.calendar_features import load_holidays
from app.repositories.data_repo import DataRepo
from app.services.forecast_service import HOUR, ForecastService, origin_for_day


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-date", help="IST day to forecast, YYYY-MM-DD (default: day after latest data)")
    ap.add_argument("--backfill-days", type=int, default=1)
    args = ap.parse_args(argv)

    s = get_settings()
    setup_logging(s.log_level)
    bundle, repo = resolve_and_load(s), DataRepo(s.database_url)
    svc = ForecastService(repo, bundle, load_holidays(s.holidays_csv), s.max_history_gap_hours)

    written, failed = 0, []
    for f in bundle.cfg["feeders"]:
        try:
            base = origin_for_day(date.fromisoformat(args.issue_date)) if args.issue_date else svc.default_origin(f)
            for k in range(args.backfill_days - 1, -1, -1):
                points, _, _ = svc.compute_points(f, base - k * 24 * HOUR)
                written += repo.upsert_forecasts([
                    {"feeder_id": f, "target_ts": ts.to_pydatetime(), "predicted_kw": round(float(v), 3),
                     "model_version": bundle.version} for ts, v in points.items()])
        except ApiError as e:
            failed.append({"feeder": f, "code": e.code, "message": e.message})
    print(json.dumps({"model_version": bundle.version, "rows_written": written, "failed": failed}))
    return 1 if failed else 0     # non-zero exit lets the orchestrator retry or alert


if __name__ == "__main__":
    sys.exit(main())
