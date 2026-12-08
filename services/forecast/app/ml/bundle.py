import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import torch

from app.core.config import Settings
from app.ml.model import Forecaster

log = logging.getLogger("forecast.model")

REQUIRED_KEYS = (
    "model_version",
    "L",
    "H",
    "n_in",
    "n_fut",
    "hid",
    "emb",
    "feeders",
    "mu",
    "sd",
    "t_mu",
    "t_sd",
    "h_mu",
    "h_sd",
)


@dataclass
class ModelBundle:
    model: Forecaster
    cfg: dict
    version: str
    source: str
    loaded_at: datetime


def load_bundle(artifact_dir: str | Path, source: str = "local") -> ModelBundle:
    """Loads weights AND the scaling parameters they were trained with."""
    d = Path(artifact_dir)
    cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED_KEYS if k not in cfg]
    if missing:
        raise ValueError(f"config.json is missing keys: {missing}")
    model = Forecaster(
        n_in=cfg["n_in"],
        n_fut=cfg["n_fut"],
        n_feeders=len(cfg["feeders"]),
        hid=cfg["hid"],
        emb=cfg["emb"],
        H=cfg["H"],
    )
    state = torch.load(d / "gru_forecaster.pt", map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()
    return ModelBundle(model, cfg, cfg["model_version"], source, datetime.now(timezone.utc))


def resolve_and_load(s: Settings) -> ModelBundle:
    """Prefer the MLflow champion alias; fall back to local champion artifact directory."""
    if s.mlflow_tracking_uri:
        try:
            import mlflow

            mlflow.set_tracking_uri(s.mlflow_tracking_uri)
            path = mlflow.artifacts.download_artifacts(
                artifact_uri=f"models:/{s.mlflow_model_name}@{s.mlflow_model_alias}"
            )
            return load_bundle(path, source=f"mlflow:{s.mlflow_model_name}@{s.mlflow_model_alias}")
        except Exception as exc:  # noqa: BLE001
            log.warning("MLflow champion load failed (%s); using local artifacts", exc)

    local_dir = Path(s.artifact_dir)
    if not local_dir.exists():
        repo_fallback = Path(__file__).resolve().parents[4] / "models" / "forecast" / "champion"
        if repo_fallback.exists():
            local_dir = repo_fallback
    return load_bundle(local_dir, source="local")
