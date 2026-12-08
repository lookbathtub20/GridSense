"""Log the exported forecast artifacts to MLflow and register the champion alias.

    python -m scripts.register_model /models/forecast/champion --alias champion
"""
import argparse
import json
import os
from pathlib import Path
import subprocess

import mlflow
from mlflow.tracking import MlflowClient


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:  # noqa: BLE001
        return os.environ.get("GIT_SHA", "unknown")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--name", default="forecast")
    ap.add_argument("--alias", default="champion", choices=["challenger", "champion"])
    a = ap.parse_args()

    d = Path(a.path)
    cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
    metrics = json.loads((d / "metrics.json").read_text(encoding="utf-8")) if (d / "metrics.json").exists() else {}
    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment("forecast")
    with mlflow.start_run(run_name=cfg["model_version"]) as run:
        mlflow.set_tags({"data_version": str(cfg.get("data_version")), "git_sha": git_sha(), "squad": "forecasting"})
        mlflow.log_params({k: cfg[k] for k in ("L", "H", "hid", "emb", "n_in", "n_fut")})
        mlflow.log_metrics({k: float(v) for k, v in metrics.items()})
        mlflow.log_artifacts(str(d), artifact_path="bundle")
        run_id = run.info.run_id
    mv = mlflow.register_model(f"runs:/{run_id}/bundle", a.name)
    client = MlflowClient()
    if "holdout_wape" in metrics:
        client.set_model_version_tag(a.name, mv.version, "primary_metric", str(round(float(metrics["holdout_wape"]), 4)))
    client.set_registered_model_alias(a.name, a.alias, mv.version)
    print(f"registered {a.name} v{mv.version} as '{a.alias}' (run {run_id})")


if __name__ == "__main__":
    main()
