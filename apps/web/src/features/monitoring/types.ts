export type MonitoringAlert = {
  code: string;
  severity: "info" | "warning";
  message: string;
  value: number | null;
  threshold: number | null;
};

export type MonitoringReport = {
  point_model_run_id: number;
  dataset_fingerprint: string;
  horizon_days: 7 | 30;
  window_days: number;
  observed_from: string | null;
  observed_to: string | null;
  prediction_count: number;
  actual_count: number;
  actual_coverage: number;
  mae: number | null;
  rmse: number | null;
  wape: number | null;
  mean_bias: number | null;
  interval_coverage_p10_p90: number | null;
  mean_interval_width: number | null;
  status: "pending" | "healthy" | "warning";
  alerts: MonitoringAlert[];
};
