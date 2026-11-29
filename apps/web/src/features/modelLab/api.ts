import { ApiError, apiRequest } from "../../api/client";
import { tokenStorage } from "../auth/storage";
import type {
  BacktestConfig,
  BacktestRun,
  DatasetSnapshot,
  ModelCode,
  ModelArtifact,
  ModelSelection,
} from "./types";


export function getLatestSnapshot(): Promise<DatasetSnapshot> {
  return apiRequest<DatasetSnapshot>("/api/v1/datasets/snapshots/latest", {
    token: tokenStorage.get(),
  });
}

export type RunFilter = Pick<
  BacktestConfig,
  "dataset_fingerprint" | "horizon_days" | "holdout_days" |
  "min_train_days" | "step_days" | "season_length" | "sarima_maxiter" |
  "m2_n_estimators" | "m2_learning_rate" | "m2_num_leaves" |
  "m2_max_depth" | "m2_min_child_samples" | "m2_seed" |
  "m3_n_estimators" | "m3_learning_rate" | "m3_num_leaves" |
  "m3_max_depth" | "m3_min_child_samples" | "m3_seed" | "m4_alpha_grid"
>;

export async function getLatestRun(
  modelCode: ModelCode,
  filter?: RunFilter,
): Promise<BacktestRun | null> {
  const query = new URLSearchParams({ model_code: modelCode });
  if (filter) {
    query.set("dataset_fingerprint", filter.dataset_fingerprint);
    query.set("horizon_days", String(filter.horizon_days));
    query.set("holdout_days", String(filter.holdout_days));
    query.set("min_train_days", String(filter.min_train_days));
    query.set("step_days", String(filter.step_days));
    if (modelCode === "M0") query.set("season_length", String(filter.season_length));
    if (modelCode === "M1") query.set("sarima_maxiter", String(filter.sarima_maxiter));
    if (modelCode === "M2" || modelCode === "M4") {
      query.set("m2_n_estimators", String(filter.m2_n_estimators));
      query.set("m2_learning_rate", String(filter.m2_learning_rate));
      query.set("m2_num_leaves", String(filter.m2_num_leaves));
      query.set("m2_max_depth", String(filter.m2_max_depth));
      query.set("m2_min_child_samples", String(filter.m2_min_child_samples));
      query.set("m2_seed", String(filter.m2_seed));
    }
    if (modelCode === "M3" || modelCode === "M4") {
      query.set("m3_n_estimators", String(filter.m3_n_estimators));
      query.set("m3_learning_rate", String(filter.m3_learning_rate));
      query.set("m3_num_leaves", String(filter.m3_num_leaves));
      query.set("m3_max_depth", String(filter.m3_max_depth));
      query.set("m3_min_child_samples", String(filter.m3_min_child_samples));
      query.set("m3_seed", String(filter.m3_seed));
    }
    if (modelCode === "M4") {
      filter.m4_alpha_grid.forEach((alpha) => query.append("m4_alpha_grid", String(alpha)));
    }
  }
  try {
    return await apiRequest<BacktestRun>(`/api/v1/models/runs/latest?${query}`, {
      token: tokenStorage.get(),
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function runBacktest(config: BacktestConfig): Promise<BacktestRun> {
  return apiRequest<BacktestRun>("/api/v1/models/backtests", {
    method: "POST",
    token: tokenStorage.get(),
    body: JSON.stringify(config),
  });
}

export function getRun(runId: number): Promise<BacktestRun> {
  return apiRequest<BacktestRun>(`/api/v1/models/runs/${runId}`, {
    token: tokenStorage.get(),
  });
}

export async function getLatestSelection(
  filter: RunFilter,
): Promise<ModelSelection | null> {
  const query = new URLSearchParams({
    dataset_fingerprint: filter.dataset_fingerprint,
    horizon_days: String(filter.horizon_days),
    holdout_days: String(filter.holdout_days),
    min_train_days: String(filter.min_train_days),
    step_days: String(filter.step_days),
  });
  try {
    return await apiRequest<ModelSelection>(`/api/v1/models/selections/latest?${query}`, {
      token: tokenStorage.get(),
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function createSelection(runIds: number[]): Promise<ModelSelection> {
  return apiRequest<ModelSelection>("/api/v1/models/selections", {
    method: "POST",
    token: tokenStorage.get(),
    body: JSON.stringify({ run_ids: runIds }),
  });
}

export function getSelection(selectionId: number): Promise<ModelSelection> {
  return apiRequest<ModelSelection>(`/api/v1/models/selections/${selectionId}`, {
    token: tokenStorage.get(),
  });
}

export function openSelectionHoldout(selectionId: number): Promise<ModelSelection> {
  return apiRequest<ModelSelection>(`/api/v1/models/selections/${selectionId}/holdout`, {
    method: "POST",
    token: tokenStorage.get(),
  });
}

export function trainFinalModel(selectionId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>("/api/v1/models/trains", {
    method: "POST",
    token: tokenStorage.get(),
    body: JSON.stringify({ selection_id: selectionId }),
  });
}

export function getModelArtifact(artifactId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>(`/api/v1/models/trains/${artifactId}`, {
    token: tokenStorage.get(),
  });
}

export async function getLatestModelArtifact(
  selectionId: number,
): Promise<ModelArtifact | null> {
  try {
    return await apiRequest<ModelArtifact>(
      `/api/v1/models/trains/latest?selection_id=${selectionId}`,
      { token: tokenStorage.get() },
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export async function getActiveModel(
  target: string,
  horizonDays: number,
): Promise<ModelArtifact | null> {
  const query = new URLSearchParams({
    target,
    horizon_days: String(horizonDays),
  });
  try {
    return await apiRequest<ModelArtifact>(`/api/v1/models/active?${query}`, {
      token: tokenStorage.get(),
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function activateModelRun(runId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>(`/api/v1/models/runs/${runId}/activate`, {
    method: "POST",
    token: tokenStorage.get(),
  });
}
