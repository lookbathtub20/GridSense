"""Parallel unsupervised + supervised rank-blended anomaly detection models."""
from __future__ import annotations

import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import average_precision_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.neighbors import LocalOutlierFactor
from sklearn.preprocessing import RobustScaler

from app.ml.features import FEATURES


def percentile_score(values: np.ndarray | pd.Series) -> np.ndarray:
    s = pd.Series(values).rank(pct=True, method="average")
    return s.to_numpy(dtype=float)


def build_human_reasons(row: pd.Series) -> list[str]:
    """Generate 1-3 concise human-readable explanations for operator review."""
    reasons: list[str] = []
    zero_frac = float(row.get("zero_fraction", 0.0))
    zero_streak = int(row.get("zero_streak_max", 0))
    peer_z = float(row.get("peer_z", 0.0))
    load_factor = float(row.get("load_factor", 0.0))
    night_day = float(row.get("night_day_ratio", 0.0))
    week_change = float(row.get("week_change", 0.0))
    cat = str(row.get("category", "peer"))

    if zero_frac > 0.10 or zero_streak >= 12:
        reasons.append(f"Extended zero-consumption pattern ({zero_streak}h max streak, {zero_frac * 100:.1f}% near-zero)")
    if peer_z < -1.5:
        reasons.append(f"Consumption well below {cat} peers (robust z={peer_z:.2f})")
    elif peer_z > 2.0:
        reasons.append(f"Consumption spike above {cat} peers (robust z={peer_z:.2f})")
    if abs(week_change) > 0.40:
        reasons.append(f"Abrupt week-over-week shift ({week_change * 100:+.0f}%)")
    if 0.0 < load_factor < 0.25:
        reasons.append(f"Low load factor ({load_factor:.2f})")
    if night_day > 1.5:
        reasons.append(f"Elevated night/day usage ratio ({night_day:.2f})")

    return reasons[:3] or ["Multi-feature deviation from category peer group"]


def _precision_at_k(y_true: np.ndarray, scores: np.ndarray, k: int) -> float:
    if len(y_true) == 0:
        return 0.0
    k_eff = min(k, len(y_true))
    order = np.argsort(-scores)[:k_eff]
    return float(np.mean(y_true[order]))


def fit_and_score_candidates(
    features: pd.DataFrame,
    labels: pd.DataFrame,
    output_dir: str | Path,
    model_version: str = "anomaly-blend-v2",
    contamination: float = 0.03,
    random_state: int = 42,
) -> tuple[pd.DataFrame, dict, pd.DataFrame]:
    """Fit per-category IsolationForest + LOF and supervised RandomForest (zero pseudo-labeling).

    Evaluates candidates via meter-disjoint StratifiedGroupKFold CV on labeled inspections only.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    X = features[FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    scaler = RobustScaler().fit(X)
    Xs = scaler.transform(X)
    cats = features["category"].fillna("unknown").astype(str).to_numpy()

    # 1. Per-category IsolationForest (unsupervised champion candidate)
    unsup_iso: dict[str, IsolationForest] = {}
    iso_raw = np.zeros(len(features))
    for cat in np.unique(cats):
        idx = np.where(cats == cat)[0]
        if len(idx) < 8:
            continue
        model = IsolationForest(
            n_estimators=300,
            contamination=contamination,
            random_state=random_state,
        )
        model.fit(Xs[idx])
        unsup_iso[str(cat)] = model
        iso_raw[idx] = -model.score_samples(Xs[idx])
    iso_score = percentile_score(iso_raw)

    # 2. Per-category LocalOutlierFactor (unsupervised challenger, novelty=True)
    unsup_lof: dict[str, LocalOutlierFactor] = {}
    lof_raw = np.zeros(len(features))
    for cat in np.unique(cats):
        idx = np.where(cats == cat)[0]
        if len(idx) < 10:
            continue
        model = LocalOutlierFactor(n_neighbors=min(20, len(idx) - 1), novelty=True)
        model.fit(Xs[idx])
        unsup_lof[str(cat)] = model
        lof_raw[idx] = -model.score_samples(Xs[idx])
    lof_score = percentile_score(lof_raw)

    # 3. Transparent peer-deviation baseline
    baseline_raw = (
        features["peer_z"].abs().to_numpy() / 10.0
        + features["zero_fraction"].to_numpy() * 0.5
        + features["zero_streak_max"].to_numpy() / 1000.0
    )
    baseline_score = percentile_score(baseline_raw)

    # 4. Supervised Classifier (STRICTLY on observed inspection_labels; zero pseudo-labeling)
    lab = labels.copy()
    if not lab.empty:
        lab["meter_id"] = lab["meter_id"].astype(str).str.strip().str.upper()
        lab["y"] = lab["outcome"].map({"confirmed": 1, "false_positive": 0, "no_issue": 0})
        lab = lab.dropna(subset=["y"]).groupby("meter_id", as_index=False)["y"].max()
    else:
        lab = pd.DataFrame(columns=["meter_id", "y"])

    labeled_mask = features["meter_id"].isin(set(lab["meter_id"]))
    train_df = features.loc[labeled_mask].merge(lab[["meter_id", "y"]], on="meter_id", how="inner")

    supervised = None
    supervised_score = np.zeros(len(features))
    supervised_available = False
    class_counts = train_df["y"].value_counts().to_dict() if not train_df.empty else {}
    cv_pr_auc = 0.0
    blend_cv_pr_auc = 0.0
    precision_at_10 = 0.0
    precision_at_25 = 0.0
    comparison_rows: list[dict] = []

    if (
        not train_df.empty
        and train_df["y"].nunique() == 2
        and int(class_counts.get(1, 0)) >= 5
        and int(class_counts.get(0, 0)) >= 5
    ):
        X_lbl = train_df[FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0.0)
        y_lbl = train_df["y"].astype(int).to_numpy()
        groups = train_df["meter_id"].to_numpy()

        n_splits = min(4, int(class_counts.get(1, 0)))
        oof_sup = np.zeros(len(train_df))
        if n_splits >= 2:
            cv = StratifiedGroupKFold(n_splits=n_splits)
            for tr_idx, va_idx in cv.split(X_lbl, y_lbl, groups):
                clf_cv = RandomForestClassifier(
                    n_estimators=300,
                    max_features="sqrt",
                    min_samples_leaf=2,
                    class_weight="balanced_subsample",
                    random_state=random_state,
                    n_jobs=-1,
                )
                clf_cv.fit(X_lbl.iloc[tr_idx], y_lbl[tr_idx])
                oof_sup[va_idx] = clf_cv.predict_proba(X_lbl.iloc[va_idx])[:, 1]
            cv_pr_auc = float(average_precision_score(y_lbl, oof_sup))
        else:
            oof_sup = np.zeros(len(train_df))

        # Fit final supervised model on all observed inspection labels
        supervised = RandomForestClassifier(
            n_estimators=500,
            max_features="sqrt",
            min_samples_leaf=2,
            class_weight="balanced_subsample",
            random_state=random_state,
            n_jobs=-1,
        )
        supervised.fit(X_lbl, y_lbl)
        supervised_score = supervised.predict_proba(X)[:, 1]
        supervised_available = True

        # Evaluate unsupervised & rank-blended candidates strictly on labeled out-of-fold indices
        lbl_indices = features.index[labeled_mask].to_numpy()
        iso_lbl = iso_score[lbl_indices]
        lof_lbl = lof_score[lbl_indices]
        base_lbl = baseline_score[lbl_indices]
        oof_blend = 0.45 * iso_lbl + 0.25 * lof_lbl + 0.30 * percentile_score(oof_sup)
        blend_cv_pr_auc = float(average_precision_score(y_lbl, oof_blend))
        precision_at_10 = _precision_at_k(y_lbl, oof_blend, 10)
        precision_at_25 = _precision_at_k(y_lbl, oof_blend, 25)

        comparison_rows = [
            {
                "candidate": "Peer-group median baseline",
                "role": "baseline",
                "pr_auc_cv": round(float(average_precision_score(y_lbl, base_lbl)), 4),
                "precision_at_10": round(_precision_at_k(y_lbl, base_lbl, 10), 4),
            },
            {
                "candidate": "Isolation Forest (per-category)",
                "role": "unsupervised_champion",
                "pr_auc_cv": round(float(average_precision_score(y_lbl, iso_lbl)), 4),
                "precision_at_10": round(_precision_at_k(y_lbl, iso_lbl, 10), 4),
            },
            {
                "candidate": "Local Outlier Factor (per-category)",
                "role": "unsupervised_challenger",
                "pr_auc_cv": round(float(average_precision_score(y_lbl, lof_lbl)), 4),
                "precision_at_10": round(_precision_at_k(y_lbl, lof_lbl, 10), 4),
            },
            {
                "candidate": "Random Forest (supervised, inspection_labels only)",
                "role": "supervised_branch",
                "pr_auc_cv": round(cv_pr_auc, 4),
                "precision_at_10": round(_precision_at_k(y_lbl, oof_sup, 10), 4),
            },
            {
                "candidate": "Rank Blend (0.45 IF + 0.25 LOF + 0.30 Sup)",
                "role": "champion_blend",
                "pr_auc_cv": round(blend_cv_pr_auc, 4),
                "precision_at_10": round(precision_at_10, 4),
            },
        ]

    # 5. Parallel Rank-Blended Score across all meters
    if supervised_available:
        blend = 0.45 * iso_score + 0.25 * lof_score + 0.30 * percentile_score(supervised_score)
        blend_weights = {"isolation_forest": 0.45, "lof": 0.25, "supervised_rank": 0.30}
    else:
        blend = 0.65 * iso_score + 0.35 * lof_score
        blend_weights = {"isolation_forest": 0.65, "lof": 0.35}

    scores = features[["meter_id", "feeder_id", "category"]].copy()
    scores["isolation_forest_score"] = iso_score
    scores["lof_score"] = lof_score
    scores["baseline_score"] = baseline_score
    scores["supervised_score"] = supervised_score
    scores["score"] = np.clip(blend, 0.0, 1.0)
    scores["rank"] = scores["score"].rank(method="first", ascending=False).astype(int)
    scores = scores.sort_values("rank").reset_index(drop=True)

    reason_map = {
        str(r["meter_id"]): build_human_reasons(r)
        for _, r in features.iterrows()
    }
    scores["reasons"] = scores["meter_id"].astype(str).map(reason_map)

    joblib.dump(
        {
            "scaler": scaler,
            "isolation_forest": unsup_iso,
            "lof": unsup_lof,
            "supervised": supervised,
            "features": FEATURES,
            "model_version": model_version,
            "supervised_available": supervised_available,
            "blend_weights": blend_weights,
        },
        out / "model.joblib",
    )

    comp_df = pd.DataFrame(comparison_rows)
    if not comp_df.empty:
        comp_df.to_csv(out / "candidate_comparison.csv", index=False)

    meta = {
        "model_version": model_version,
        "n_meters": int(len(features)),
        "n_labels": int(len(train_df)),
        "label_counts": {str(int(k)): int(v) for k, v in class_counts.items()},
        "supervised_available": supervised_available,
        "blend_weights": blend_weights,
        "cv_pr_auc": round(cv_pr_auc, 4),
        "blend_cv_pr_auc": round(blend_cv_pr_auc, 4),
        "precision_at_10": round(precision_at_10, 4),
        "precision_at_25": round(precision_at_25, 4),
        "warning": (
            "Scores are ranking indices, not calibrated theft probabilities. "
            "Inspections are sparse and non-random."
        ),
    }
    (out / "model_metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return scores, meta, comp_df
