import json
import uuid
import mlflow
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.preprocessing import StandardScaler
from sqlalchemy import create_engine, text
from app.core.config import settings
 
engine = create_engine(settings.database_url)
FEATURE_COLS = ["mean_kwh", "load_factor", "night_day_ratio", "zero_pct", "peer_z"]
 
 
def compute_meter_features(conn) -> pd.DataFrame:
    """Compute per-meter domain features directly in SQL + pandas for speed."""
    df = pd.read_sql(text("""
        SELECT
            m.meter_id,
            m.feeder_id,
            m.category,
            m.sanctioned_kw,
            AVG(r.kwh) AS mean_kwh,
            MAX(r.kwh) AS max_kwh,
            AVG(CASE WHEN EXTRACT(HOUR FROM r.ts_start AT TIME ZONE 'Asia/Kolkata') BETWEEN 0 AND 5 THEN r.kwh END) AS night_kwh,
            AVG(CASE WHEN EXTRACT(HOUR FROM r.ts_start AT TIME ZONE 'Asia/Kolkata') BETWEEN 10 AND 17 THEN r.kwh END) AS day_kwh,
            AVG(CASE WHEN r.kwh <= 0.01 THEN 1.0 ELSE 0.0 END) AS zero_pct
        FROM meters m
        JOIN meter_readings r ON m.meter_id = r.meter_id
        WHERE r.is_estimated = FALSE
        GROUP BY m.meter_id, m.feeder_id, m.category, m.sanctioned_kw
    """), conn)
 
    df["load_factor"] = df["mean_kwh"] / df["max_kwh"].replace(0, np.nan)
    df["night_day_ratio"] = df["night_kwh"] / df["day_kwh"].replace(0, np.nan)
 
    # Peer-group Z-score within each consumer category
    cat_stats = df.groupby("category")["mean_kwh"].agg(["mean", "std"]).reset_index()
    df = df.merge(cat_stats, on="category", how="left")
    df["peer_z"] = (df["mean_kwh"] - df["mean"]) / df["std"].replace(0, 1.0)
 
    for col in FEATURE_COLS:
        df[col] = df[col].fillna(0.0).replace([np.inf, -np.inf], 0.0)
    return df
 
 
def build_reasons(row: pd.Series) -> list[str]:
    reasons = []
    if row["zero_pct"] > 0.15:
        reasons.append(f"High near-zero readings ({row['zero_pct']*100:.1f}%)")
    if row["peer_z"] < -1.5:
        reasons.append(f"Consumption far below {row['category']} peers (z={row['peer_z']:.2f})")
    elif row["peer_z"] > 2.0:
        reasons.append(f"Consumption spike above {row['category']} peers (z={row['peer_z']:.2f})")
    if row["load_factor"] < 0.25:
        reasons.append(f"Low load factor ({row['load_factor']:.2f})")
    if row["night_day_ratio"] > 1.5:
        reasons.append(f"Abnormal night/day ratio ({row['night_day_ratio']:.2f})")
    return reasons or ["Multi-feature deviation from category peer group"]
 
 
def run_anomaly_scoring() -> dict:
    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment("gridsense-anomaly")
 
    with engine.connect() as conn:
        df = compute_meter_features(conn)
        labels = pd.read_sql(text("""
            SELECT meter_id, outcome
            FROM inspection_labels
            WHERE outcome IN ('confirmed', 'false_positive', 'no_issue')
        """), conn)
 
    # 1. Unsupervised Detector (per category)
    unsup_scores = np.zeros(len(df))
    for cat, idx in df.groupby("category").groups.items():
        X_cat = StandardScaler().fit_transform(df.loc[idx, FEATURE_COLS])
        iso = IsolationForest(n_estimators=100, contamination=0.05, random_state=42)
        iso.fit(X_cat)
        # Higher = more anomalous
        unsup_scores[idx] = -iso.score_samples(X_cat)
    df["unsup_rank"] = pd.Series(unsup_scores).rank(pct=True)
 
    # 2. Supervised Classifier (trained ONLY on confirmed inspection_labels)
    lbl_map = labels.assign(y=(labels["outcome"] == "confirmed").astype(int)).groupby("meter_id")["y"].max()
    df["y"] = df["meter_id"].map(lbl_map)
    labeled = df[df["y"].notna()].copy()
 
    scaler = StandardScaler()
    X_all = scaler.fit_transform(df[FEATURE_COLS])
    pr_auc = 0.0
 
    if len(labeled) >= 10 and labeled["y"].nunique() == 2:
        X_lbl = scaler.transform(labeled[FEATURE_COLS])
        y_lbl = labeled["y"].astype(int).values
        clf = LogisticRegression(class_weight="balanced", max_iter=500, random_state=42)
        clf.fit(X_lbl, y_lbl)
        sup_probs = clf.predict_proba(X_all)[:, 1]
        df["sup_rank"] = pd.Series(sup_probs).rank(pct=True)
        pr_auc = float(average_precision_score(y_lbl, clf.predict_proba(X_lbl)[:, 1]))
        # 3. Parallel Rank Blend (60% unsupervised + 40% supervised)
        df["score"] = 0.6 * df["unsup_rank"] + 0.4 * df["sup_rank"]
    else:
        df["score"] = df["unsup_rank"]
 
    df = df.sort_values("score", ascending=False).reset_index(drop=True)
    df["rank"] = df.index + 1
    df["reasons"] = df.apply(build_reasons, axis=1)
 
    run_id = f"run-{uuid.uuid4().hex[:8]}"
    model_version = "anomaly-blend-v1"
 
    with mlflow.start_run(run_name=run_id):
        mlflow.log_params({"blend_weights": "0.6_unsup_0.4_sup", "n_meters": len(df), "n_labels": len(labeled)})
        mlflow.log_metrics({"labeled_pr_auc": pr_auc})
 
    # Write ranked scores to PostgreSQL
    records = [
        {
            "run_id": run_id,
            "meter_id": r["meter_id"],
            "score": round(float(r["score"]), 4),
            "rank": int(r["rank"]),
            "reasons": json.dumps(r["reasons"]),
            "model_version": model_version,
        }
        for _, r in df.iterrows()
    ]
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO anomaly_scores (run_id, meter_id, score, rank, reasons, model_version)
            VALUES (:run_id, :meter_id, :score, :rank, CAST(:reasons AS jsonb), :model_version)
            ON CONFLICT (run_id, meter_id) DO NOTHING
        """), records)
 
    print(f"Scored {len(records)} meters | run_id={run_id} | labeled_pr_auc={pr_auc:.3f}")
    return {"run_id": run_id, "scored": len(records), "pr_auc": pr_auc}
 
 
if __name__ == "__main__":
    run_anomaly_scoring()
