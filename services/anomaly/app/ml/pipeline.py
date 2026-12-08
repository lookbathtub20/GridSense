"""Batch anomaly scoring & MLflow tracking entrypoint (`python -m app.ml.pipeline`)."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
import mlflow
import pandas as pd
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.core.metrics import ANOMALY_PR_AUC
from app.ml.features import FEATURES, extract_meter_features_from_db
from app.ml.models import fit_and_score_candidates


def run_anomaly_scoring(
    run_id: str | None = None,
    output_dir: str | Path | None = None,
    cutoff_ts: str = "2024-10-01T00:00:00Z",
    db_engine=None,
) -> dict:
    db_engine = db_engine or create_engine(settings.database_url)
    out_dir = Path(output_dir or settings.anomaly_model_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = run_id or f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    model_version = settings.model_version

    with db_engine.connect() as conn:
        features = extract_meter_features_from_db(conn, cutoff_ts=cutoff_ts)
        labels = pd.read_sql(
            text(
                """
                SELECT meter_id, inspected_on, outcome
                FROM public.inspection_labels
                WHERE outcome IN ('confirmed', 'false_positive', 'no_issue')
                """
            ),
            conn,
        )

    if features.empty:
        raise RuntimeError("No meters found in public.meters; run platform ingestion first.")

    scores, meta, comp_df = fit_and_score_candidates(
        features=features,
        labels=labels,
        output_dir=out_dir,
        model_version=model_version,
    )

    # Log experiment, metrics, and artifacts to MLflow (fail-soft if MLflow unreachable)
    try:
        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        exp_name = "gridsense-anomaly-v2"
        mlflow.set_experiment(exp_name)
        with mlflow.start_run(run_name=run_id):
            mlflow.log_params(
                {
                    "model_version": model_version,
                    "n_meters": meta["n_meters"],
                    "n_labels": meta["n_labels"],
                    "supervised_available": meta["supervised_available"],
                    "blend_weights": json.dumps(meta["blend_weights"]),
                    "cutoff_ts": cutoff_ts,
                    "n_features": len(FEATURES),
                }
            )
            mlflow.log_metrics(
                {
                    "cv_pr_auc": meta["cv_pr_auc"],
                    "blend_cv_pr_auc": meta["blend_cv_pr_auc"],
                    "precision_at_10": meta["precision_at_10"],
                    "precision_at_25": meta["precision_at_25"],
                }
            )
            mlflow.set_tag("primary_metric", str(meta["blend_cv_pr_auc"] or meta["cv_pr_auc"]))
            mlflow.log_artifact(str(out_dir / "model.joblib"))
            mlflow.log_artifact(str(out_dir / "model_metadata.json"))
            if (out_dir / "candidate_comparison.csv").exists():
                mlflow.log_artifact(str(out_dir / "candidate_comparison.csv"))
            mlflow.sklearn.log_model(
                sk_model=__import__("joblib").load(out_dir / "model.joblib")["isolation_forest"],
                artifact_path="anomaly_bundle",
                registered_model_name="gridsense-anomaly-detector",
            )
        client = mlflow.MlflowClient()
        versions = client.search_model_versions("name='gridsense-anomaly-detector'")
        if versions:
            latest_ver = max(versions, key=lambda v: int(v.version))
            client.set_model_version_tag(
                "gridsense-anomaly-detector",
                latest_ver.version,
                "primary_metric",
                str(meta["blend_cv_pr_auc"] or meta["cv_pr_auc"]),
            )
            client.set_registered_model_alias(
                "gridsense-anomaly-detector", "champion", latest_ver.version
            )
    except Exception as exc:
        print(f"Warning: MLflow logging skipped ({exc})")

    ANOMALY_PR_AUC.labels(model_version=model_version).set(
        float(meta["blend_cv_pr_auc"] or meta["cv_pr_auc"])
    )

    # Idempotent upsert into public.anomaly_scores (all 600 meters)
    records = [
        {
            "run_id": run_id,
            "meter_id": str(r["meter_id"]),
            "score": round(float(r["score"]), 4),
            "rank": int(r["rank"]),
            "reasons": json.dumps(r["reasons"]),
            "model_version": model_version,
        }
        for _, r in scores.iterrows()
    ]
    with db_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.anomaly_scores (run_id, meter_id, score, rank, reasons, model_version, scored_at)
                VALUES (:run_id, :meter_id, :score, :rank, CAST(:reasons AS jsonb), :model_version, now())
                ON CONFLICT (run_id, meter_id) DO UPDATE SET
                    score = EXCLUDED.score,
                    rank = EXCLUDED.rank,
                    reasons = EXCLUDED.reasons,
                    model_version = EXCLUDED.model_version,
                    scored_at = now()
                """
            ),
            records,
        )

    print(
        f"Scored {len(records)} meters | run_id={run_id} | model_version={model_version} "
        f"| cv_pr_auc={meta['cv_pr_auc']:.3f} | blend_cv_pr_auc={meta['blend_cv_pr_auc']:.3f}"
    )
    return {
        "run_id": run_id,
        "model_version": model_version,
        "scored": len(records),
        "cv_pr_auc": meta["cv_pr_auc"],
        "blend_cv_pr_auc": meta["blend_cv_pr_auc"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="GridSense Anomaly Scoring Pipeline")
    parser.add_argument("--run-id", default=None, help="Optional explicit run_id for idempotent re-runs")
    parser.add_argument("--output-dir", default=None, help="Artifact directory (defaults to ANOMALY_MODEL_DIR)")
    parser.add_argument("--cutoff-ts", default="2024-10-01T00:00:00Z", help="Anti-leakage cutoff timestamp")
    args = parser.parse_args()
    run_anomaly_scoring(run_id=args.run_id, output_dir=args.output_dir, cutoff_ts=args.cutoff_ts)


if __name__ == "__main__":
    main()
