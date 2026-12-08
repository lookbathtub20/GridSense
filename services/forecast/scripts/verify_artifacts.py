"""Check that exported Colab artifacts load into the service's model class and reproduce the training output.

    cd services/forecast
    python -m scripts.verify_artifacts ../../models/forecast/champion
"""
import json
import sys
from pathlib import Path

import numpy as np
import torch

from app.ml.bundle import load_bundle


def main(path: str) -> int:
    d = Path(path)
    b = load_bundle(d)                                   # strict load: names and shapes must match
    cfg = b.cfg
    n_params = sum(p.numel() for p in b.model.parameters())
    print(f"model_version : {b.version}")
    print(f"feeders       : {len(cfg['feeders'])} {cfg['feeders']}")
    print(f"window L / H  : {cfg['L']} / {cfg['H']}")
    print(f"architecture  : n_in={cfg['n_in']} n_fut={cfg['n_fut']} hid={cfg['hid']} emb={cfg['emb']}")
    print(f"parameters    : {n_params:,}")
    assert cfg["n_in"] == 9 and cfg["n_fut"] == 7, "feature layout changed: update app/ml/inference.py to match"
    for k in ("mu", "sd"):
        assert len(cfg[k]) == len(cfg["feeders"]), f"{k} must have one value per feeder"
    assert all(s > 0 for s in cfg["sd"]), "scaler std must be positive"

    rng = np.random.default_rng(0)
    x = rng.standard_normal((2, cfg["L"], cfg["n_in"])).astype(np.float32)
    f = rng.standard_normal((2, cfg["H"], cfg["n_fut"])).astype(np.float32)
    fid = np.array([0, 1], dtype=np.int64)
    with torch.no_grad():
        out = b.model(torch.from_numpy(x), torch.from_numpy(f), torch.from_numpy(fid)).numpy()
    assert out.shape == (2, cfg["H"]) and np.isfinite(out).all()
    print("forward pass  : OK", out.shape)

    g = d / "golden_sample.npz"
    if g.exists():
        s = np.load(g)
        with torch.no_grad():
            got = b.model(torch.from_numpy(s["x"]), torch.from_numpy(s["fut"]),
                          torch.from_numpy(s["fid"].astype(np.int64))).numpy()
        diff = float(np.abs(got - s["out"]).max())
        print(f"golden sample : max |diff| vs Colab output = {diff:.2e}")
        assert diff < 1e-4, "weights do not reproduce the Colab output: wrong files, class mismatch or train/eval mode"
    else:
        print("golden sample : not found (export it from Colab to prove train/serve parity)")
    m = d / "metrics.json"
    if m.exists():
        print("holdout metrics:", json.dumps(json.loads(m.read_text())))
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "../../models/forecast/champion"))
