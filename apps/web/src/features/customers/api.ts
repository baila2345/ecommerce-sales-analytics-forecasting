import { apiRequest } from "../../api/client";
import { tokenStorage } from "../auth/storage";
import type { RfmHistory, RfmPage } from "./types";


const auth = () => ({ token: tokenStorage.get() });

export function createRfmSnapshot(
  datasetFingerprint: string,
  asOfDate: string,
  windowDays: number,
  pageSize = 20,
): Promise<RfmPage> {
  const query = new URLSearchParams({ page: "1", page_size: String(pageSize) });
  return apiRequest<RfmPage>(`/api/v1/customers/rfm/snapshots?${query}`, {
    method: "POST",
    ...auth(),
    body: JSON.stringify({
      dataset_fingerprint: datasetFingerprint,
      as_of_date: asOfDate,
      window_days: windowDays,
    }),
  });
}

export function getRfmSnapshot(
  snapshotId: number,
  page: number,
  pageSize = 20,
): Promise<RfmPage> {
  const query = new URLSearchParams({
    snapshot_id: String(snapshotId),
    page: String(page),
    page_size: String(pageSize),
  });
  return apiRequest<RfmPage>(`/api/v1/customers/rfm?${query}`, auth());
}

export function getRfmHistory(datasetFingerprint: string): Promise<RfmHistory[]> {
  const query = new URLSearchParams({
    dataset_fingerprint: datasetFingerprint,
    limit: "20",
  });
  return apiRequest<RfmHistory[]>(`/api/v1/customers/rfm/history?${query}`, auth());
}
