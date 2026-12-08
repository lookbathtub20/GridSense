# Model, index or prompt card

**Name and version:** GridSense meter anomaly rank-blend detector, `anomaly-blend-v2`  
**Squad:** Anomaly Intelligence  
**Purpose and intended users:** Rank the 600 distribution meters by likelihood of tampering, bypass, or meter fault for field inspection planning by operators and admins (`GET /api/v1/anomalies`). Not for automated billing adjustments or disconnection without field verification.

## Data
Hourly smart-meter readings (`meter_readings`), meter metadata (`meters`), and historical inspection outcomes (`inspection_labels` with outcomes `confirmed`, `false_positive`, `no_issue`, `access_denied`). Inspections labeled `access_denied` are explicitly excluded from supervised training negatives.

## Method
Per-category `RobustScaler` + unsupervised `IsolationForest` (`n_estimators=300`, `contamination=0.03`) and `LocalOutlierFactor`, combined via percentile rank blending with a supervised `RandomForestClassifier` when sufficient labeled inspections exist (`app/ml/models.py`). Generates 1–3 human-readable reasons per meter (`zero_streak_max`, `zero_fraction`, `peer_z`, `load_factor`, `night_day_ratio`, `week_change`).

## Evaluation
Meter-disjoint `StratifiedGroupKFold` cross-validation on labeled inspections (`cv_pr_auc`, `blend_cv_pr_auc`, `precision@10`, `precision@25`), logged to MLflow experiment `gridsense-anomaly-v2` and exported to Prometheus (`gridsense_anomaly_pr_auc`).

## Limits and failure modes
- Synthetic dataset with limited confirmed tampering labels; supervised signal depends on ongoing field inspection feedback (`POST /api/v1/anomalies/{meter_id}/feedback`).
- Legitimately vacant premises can exhibit extended zero-consumption streaks (SOP-04 requires occupancy checks before assuming tampering).
- Category peer comparison (`peer_z`) degrades if fewer than 8 meters exist in a category.

## Operation
Batch scoring runs via `python -m app.ml.pipeline`, saving `model.joblib` and `model_metadata.json` to `ANOMALY_MODEL_DIR` and logging artifacts/metrics to MLflow. `anomaly-api` serves the latest `run_id` from `public.anomaly_scores`. Roll back by re-running scoring with the previous model version or restoring the prior artifact bundle.
