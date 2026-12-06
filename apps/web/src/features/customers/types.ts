export type CustomerPeriodMetrics = {
  date_from: string;
  date_to: string;
  customers: number;
  new_customers: number;
  returning_customers: number;
};

export type RfmHistory = {
  id: number;
  dataset_fingerprint: string;
  as_of_date: string;
  window_days: number;
  window_start_date: string;
  customer_count: number;
  scoring_version: string;
  segment_rules_version: string;
  created_at: string;
};

export type RfmCustomer = {
  customer_unique_id: string;
  first_purchase_date: string;
  last_purchase_date: string;
  recency_days: number;
  frequency: number;
  monetary: number;
  r_score: number;
  f_score: number;
  m_score: number;
  segment: string;
  lifecycle: "new" | "returning";
};

export type RfmPage = RfmHistory & {
  scoring_method: string;
  cutoff_metadata: {
    method: string;
    tie_policy: string;
    metrics: Record<"recency" | "frequency" | "monetary", {
      direction: "lower_is_better" | "higher_is_better";
      quantile_values: number[];
      score_ranges: Record<string, { min: number | null; max: number | null; count: number }>;
    }>;
  };
  segment_rules: Record<string, string>;
  summary: {
    current: CustomerPeriodMetrics;
    previous: CustomerPeriodMetrics;
    growth_percent: {
      customers: number | null;
      new_customers: number | null;
      returning_customers: number | null;
    };
  };
  segments: Array<{ segment: string; customers: number; monetary: number }>;
  items: RfmCustomer[];
  total: number;
  page: number;
  page_size: number;
};
