export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export type ForecastArtifactReadiness = {
  id: number;
  status: JobStatus;
  selection_id: number;
  source_run_id: number;
  model_code: string;
  is_active: boolean;
  training_as_of: string;
  label_cutoff: string;
  error: { code: string; message: string; stage?: string } | null;
};

export type ForecastReadiness = {
  dataset_fingerprint: string;
  target: "revenue";
  horizon_days: 7 | 30;
  ready: boolean;
  origin_date: string | null;
  feature_cutoff_date: string | null;
  point_artifact: ForecastArtifactReadiness | null;
  interval_artifact: ForecastArtifactReadiness | null;
  interval_candidate: ForecastArtifactReadiness | null;
  blockers: string[];
};

export type ForecastPoint = {
  forecast_date: string;
  actual_value: number | null;
  actual_snapshot_id: number | null;
  actual_reconciled_at: string | null;
  point_value: number;
  p10: number;
  p50: number;
  p90: number;
};

export type ShapContribution = {
  feature_name: string;
  feature_value: number;
  contribution: number;
};

export type ComponentExplanation = {
  predicted_value: number;
  baseline_value: number;
  base_value: number;
  raw_prediction: number;
  contribution_scale: string;
  shap_additivity_error: number;
  top_contributions: ShapContribution[];
};

export type ForecastExplanation = {
  batch_id: number;
  forecast_date: string;
  point_model_run_id: number;
  point_artifact_id: number;
  model_code: string;
  supported: boolean;
  message: string | null;
  decomposition: {
    reference_from: string;
    reference_to: string;
    reference_policy: string;
    baseline_revenue: number;
    predicted_revenue: number;
    orders_contribution: number;
    aov_contribution: number;
    reconciliation_error: number;
    orders: ComponentExplanation;
    aov: ComponentExplanation;
  } | null;
};

export type ForecastBatch = {
  id: number;
  status: JobStatus;
  batch_key: string;
  snapshot_id: number;
  dataset_fingerprint: string;
  target: "revenue";
  horizon_days: 7 | 30;
  origin_date: string;
  feature_cutoff_date: string;
  point_model_run_id: number;
  point_artifact_id: number;
  interval_model_run_id: number;
  interval_artifact_id: number;
  forecast_policy_version: string;
  points: ForecastPoint[];
  job_id: string | null;
  error: { code: string; message: string; stage?: string } | null;
  created_at: string;
  started_at: string | null;
  generated_at: string | null;
  completed_at: string | null;
};
