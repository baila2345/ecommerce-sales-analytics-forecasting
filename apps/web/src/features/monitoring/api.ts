import { apiRequest } from "../../api/client";
import { tokenStorage } from "../auth/storage";
import type { MonitoringReport } from "./types";


export function getMonitoring(
  runId: number,
  windowDays: number,
): Promise<MonitoringReport> {
  const query = new URLSearchParams({
    run_id: String(runId),
    window_days: String(windowDays),
  });
  return apiRequest<MonitoringReport>(`/api/v1/monitoring?${query}`, {
    token: tokenStorage.get(),
  });
}
