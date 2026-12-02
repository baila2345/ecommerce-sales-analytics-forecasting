from datetime import date
from hashlib import sha256
import json


def forecast_batch_key(
    *,
    dataset_fingerprint: str,
    target: str,
    horizon_days: int,
    origin_date: date,
    feature_cutoff_date: date,
    point_model_run_id: int,
    point_artifact_id: int,
    interval_model_run_id: int,
    interval_artifact_id: int,
    forecast_policy_version: str,
) -> str:
    """Return the canonical idempotency key for one forecast request."""

    payload = {
        "dataset_fingerprint": dataset_fingerprint,
        "feature_cutoff_date": feature_cutoff_date.isoformat(),
        "forecast_policy_version": forecast_policy_version,
        "horizon_days": horizon_days,
        "interval_artifact_id": interval_artifact_id,
        "interval_model_run_id": interval_model_run_id,
        "origin_date": origin_date.isoformat(),
        "point_artifact_id": point_artifact_id,
        "point_model_run_id": point_model_run_id,
        "target": target,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()
