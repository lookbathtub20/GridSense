"""Runs when champion artifacts are present in /models/forecast/champion or ARTIFACT_DIR."""
import os
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
from app.ml.bundle import load_bundle  # noqa: E402


def _artifact_dir() -> Path:
    if "ARTIFACT_DIR" in os.environ and Path(os.environ["ARTIFACT_DIR"]).exists():
        return Path(os.environ["ARTIFACT_DIR"])
    repo_dir = Path(__file__).resolve().parents[3] / "models" / "forecast" / "champion"
    if repo_dir.exists():
        return repo_dir
    return Path("/models/forecast/champion")


DIR = _artifact_dir()
pytestmark = pytest.mark.skipif(not (DIR / "gru_forecaster.pt").exists(), reason="no exported model artifacts")


def test_weights_load_and_config_is_consistent():
    b = load_bundle(DIR)
    assert b.cfg["n_in"] == 9 and b.cfg["n_fut"] == 7 and b.cfg["H"] == 24
    assert len(b.cfg["mu"]) == len(b.cfg["sd"]) == len(b.cfg["feeders"])


def test_reproduces_colab_output():
    g = DIR / "golden_sample.npz"
    if not g.exists():
        pytest.skip("golden_sample.npz not exported")
    b, s = load_bundle(DIR), np.load(g)
    with torch.no_grad():
        got = b.model(
            torch.from_numpy(s["x"]),
            torch.from_numpy(s["fut"]),
            torch.from_numpy(s["fid"].astype(np.int64)),
        ).numpy()
    assert np.abs(got - s["out"]).max() < 1e-4
