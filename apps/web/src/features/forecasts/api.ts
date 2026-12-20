import { apiRequest } from "../../api/client";
import { tokenStorage } from "../auth/storage";
import type { ModelArtifact } from "../modelLab/types";
import type {
  ForecastBatch,
  ForecastExplanation,
  ForecastReadiness,
} from "./types";


const auth = () => ({ token: tokenStorage.get() });

export function getForecastReadiness(
  datasetFingerprint: string,
  horizonDays: 7 | 30,
): Promise<ForecastReadiness> {
  const query = new URLSearchParams({
    dataset_fingerprint: datasetFingerprint,
    target: "revenue",
    horizon_days: String(horizonDays),
  });
  return apiRequest<ForecastReadiness>(`/api/v1/forecasts/readiness?${query}`, auth());
}

export function listForecasts(
  datasetFingerprint: string,
  horizonDays: 7 | 30,
): Promise<ForecastBatch[]> {
  const query = new URLSearchParams({
    dataset_fingerprint: datasetFingerprint,
    horizon_days: String(horizonDays),
    limit: "20",
  });
  return apiRequest<ForecastBatch[]>(`/api/v1/forecasts?${query}`, auth());
}

export function createForecast(
  datasetFingerprint: string,
  horizonDays: 7 | 30,
  originDate: string,
): Promise<ForecastBatch> {
  return apiRequest<ForecastBatch>("/api/v1/forecasts", {
    method: "POST",
    ...auth(),
    body: JSON.stringify({
      dataset_fingerprint: datasetFingerprint,
      target: "revenue",
      horizon_days: horizonDays,
      origin_date: originDate,
    }),
  });
}

export function getForecast(batchId: number): Promise<ForecastBatch> {
  return apiRequest<ForecastBatch>(`/api/v1/forecasts/${batchId}`, auth());
}

export function deleteForecast(batchId: number): Promise<{ id: number }> {
  return apiRequest<{ id: number }>(`/api/v1/forecasts/${batchId}`, {
    method: "DELETE",
    ...auth(),
  });
}

export function getForecastExplanation(
  batchId: number,
  forecastDate: string,
): Promise<ForecastExplanation> {
  const query = new URLSearchParams({ forecast_date: forecastDate, top_n: "8" });
  return apiRequest<ForecastExplanation>(
    `/api/v1/forecasts/${batchId}/explanations?${query}`,
    auth(),
  );
}

export function trainQuantile(selectionId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>("/api/v1/models/quantiles/trains", {
    method: "POST",
    ...auth(),
    body: JSON.stringify({ selection_id: selectionId }),
  });
}

export function getQuantileArtifact(artifactId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>(
    `/api/v1/models/quantiles/trains/${artifactId}`,
    auth(),
  );
}

export function activateQuantile(artifactId: number): Promise<ModelArtifact> {
  return apiRequest<ModelArtifact>(
    `/api/v1/models/quantiles/${artifactId}/activate`,
    { method: "POST", ...auth() },
  );
}
