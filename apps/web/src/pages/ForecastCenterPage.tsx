import { useCallback, useEffect, useMemo, useState } from "react";

import { ApiError } from "../api/client";
import { useAuth } from "../features/auth/AuthProvider";
import {
  activateQuantile,
  createForecast,
  deleteForecast,
  getForecast,
  getForecastExplanation,
  getForecastReadiness,
  getQuantileArtifact,
  listForecasts,
  trainQuantile,
} from "../features/forecasts/api";
import type {
  ForecastBatch,
  ForecastExplanation,
  ForecastPoint,
  ForecastReadiness,
} from "../features/forecasts/types";
import { getLatestSnapshot } from "../features/modelLab/api";
import type { DatasetSnapshot } from "../features/modelLab/types";


const money = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
  maximumFractionDigits: 0,
});
const dateFormatter = new Intl.DateTimeFormat("vi-VN", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  timeZone: "UTC",
});
const terminalStatuses = new Set(["succeeded", "failed"]);
const blockerLabels: Record<string, string> = {
  ACTIVE_POINT_MODEL_REQUIRED: "Chưa có point model active cho horizon này.",
  ACTIVE_INTERVAL_MODEL_REQUIRED: "Chưa có Quantile LightGBM active.",
  POINT_ARTIFACT_NOT_READY: "Point artifact chưa train xong.",
  INTERVAL_ARTIFACT_NOT_READY: "Interval artifact chưa train xong.",
  POINT_ARTIFACT_DATASET_MISMATCH: "Point artifact thuộc snapshot khác.",
  INTERVAL_ARTIFACT_DATASET_MISMATCH: "Interval artifact thuộc snapshot khác.",
  POINT_ARTIFACT_ORIGIN_MISMATCH: "Origin của point artifact không tương thích.",
  INTERVAL_ARTIFACT_ORIGIN_MISMATCH: "Origin của interval artifact không tương thích.",
  POINT_ARTIFACT_CUTOFF_MISMATCH: "Cutoff của point artifact không tương thích.",
  INTERVAL_ARTIFACT_CUTOFF_MISMATCH: "Cutoff của interval artifact không tương thích.",
  POINT_ARTIFACT_INTEGRITY_FAILED: "Checksum point artifact không hợp lệ.",
  INTERVAL_ARTIFACT_INTEGRITY_FAILED: "Checksum interval artifact không hợp lệ.",
};

function formatDate(value: string | null): string {
  return value ? dateFormatter.format(new Date(`${value}T00:00:00Z`)) : "—";
}

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Không thể tải Forecast Center. Vui lòng thử lại.";
}

export function ForecastCenterPage() {
  const { user } = useAuth();
  const canOperate = user?.role === "admin" || user?.role === "analyst";
  const canActivate = user?.role === "admin";
  const [snapshot, setSnapshot] = useState<DatasetSnapshot | null>(null);
  const [horizon, setHorizon] = useState<7 | 30>(30);
  const [readiness, setReadiness] = useState<ForecastReadiness | null>(null);
  const [batches, setBatches] = useState<ForecastBatch[]>([]);
  const [selectedBatch, setSelectedBatch] = useState<ForecastBatch | null>(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [explanation, setExplanation] = useState<ForecastExplanation | null>(null);

  const refresh = useCallback(async (
    currentSnapshot: DatasetSnapshot,
    currentHorizon: 7 | 30,
  ) => {
    const [nextReadiness, nextBatches] = await Promise.all([
      getForecastReadiness(currentSnapshot.fingerprint, currentHorizon),
      listForecasts(currentSnapshot.fingerprint, currentHorizon),
    ]);
    setReadiness(nextReadiness);
    setBatches(nextBatches);
    setSelectedBatch((current) => {
      const refreshed = current
        ? nextBatches.find((batch) => batch.id === current.id)
        : null;
      return refreshed ?? nextBatches[0] ?? null;
    });
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    getLatestSnapshot()
      .then((nextSnapshot) => {
        if (!active) return;
        setSnapshot(nextSnapshot);
      })
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError));
      })
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!snapshot) return;
    let active = true;
    setLoading(true);
    setError(null);
    refresh(snapshot, horizon)
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [horizon, snapshot?.fingerprint, refresh]);

  const pendingCandidate = readiness?.interval_candidate;
  useEffect(() => {
    if (!snapshot || !pendingCandidate || terminalStatuses.has(pendingCandidate.status)) {
      return;
    }
    let active = true;
    const poll = window.setInterval(() => {
      getQuantileArtifact(pendingCandidate.id)
        .then((artifact) => {
          if (!active) return;
          if (terminalStatuses.has(artifact.status)) {
            window.clearInterval(poll);
            return refresh(snapshot, horizon);
          }
        })
        .catch((requestError) => {
          if (active) setError(errorMessage(requestError));
          window.clearInterval(poll);
        });
    }, 1500);
    return () => {
      active = false;
      window.clearInterval(poll);
    };
  }, [pendingCandidate?.id, pendingCandidate?.status, snapshot, horizon, refresh]);

  useEffect(() => {
    if (!selectedBatch || terminalStatuses.has(selectedBatch.status)) return;
    let active = true;
    const poll = window.setInterval(() => {
      getForecast(selectedBatch.id)
        .then((batch) => {
          if (!active) return;
          setSelectedBatch(batch);
          setBatches((current) => [
            batch,
            ...current.filter((item) => item.id !== batch.id),
          ]);
          if (terminalStatuses.has(batch.status)) window.clearInterval(poll);
        })
        .catch((requestError) => {
          if (active) setError(errorMessage(requestError));
          window.clearInterval(poll);
        });
    }, 1200);
    return () => {
      active = false;
      window.clearInterval(poll);
    };
  }, [selectedBatch?.id, selectedBatch?.status]);

  useEffect(() => {
    setExplanation(null);
  }, [selectedBatch?.id]);

  async function startQuantileTraining() {
    const selectionId = readiness?.point_artifact?.selection_id;
    if (!selectionId || !snapshot || !canOperate) return;
    setWorking("quantile");
    setError(null);
    try {
      await trainQuantile(selectionId);
      await refresh(snapshot, horizon);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(null);
    }
  }

  async function activateInterval() {
    const candidate = readiness?.interval_candidate;
    if (!candidate || candidate.status !== "succeeded" || !snapshot || !canActivate) return;
    setWorking("activate");
    setError(null);
    try {
      await activateQuantile(candidate.id);
      await refresh(snapshot, horizon);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(null);
    }
  }

  async function generateForecast() {
    if (!snapshot || !readiness?.ready || !readiness.origin_date || !canOperate) return;
    setWorking("forecast");
    setError(null);
    try {
      const batch = await createForecast(
        snapshot.fingerprint,
        horizon,
        readiness.origin_date,
      );
      setSelectedBatch(batch);
      setBatches((current) => [
        batch,
        ...current.filter((item) => item.id !== batch.id),
      ]);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(null);
    }
  }

  async function explainDate(forecastDate: string) {
    if (!selectedBatch) return;
    setWorking(`explain-${forecastDate}`);
    setError(null);
    try {
      setExplanation(
        await getForecastExplanation(selectedBatch.id, forecastDate),
      );
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(null);
    }
  }

  async function removeSelectedForecast() {
    if (!selectedBatch || !canActivate || !terminalStatuses.has(selectedBatch.status)) return;
    const batchId = selectedBatch.id;
    if (!window.confirm(`Xóa batch #${batchId} và toàn bộ kết quả dự báo của batch này?`)) return;
    setWorking("delete");
    setError(null);
    try {
      await deleteForecast(batchId);
      const remaining = batches.filter((batch) => batch.id !== batchId);
      setBatches(remaining);
      setSelectedBatch(remaining[0] ?? null);
      setExplanation(null);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(null);
    }
  }

  const candidate = readiness?.interval_candidate;
  const canTrainQuantile = Boolean(
    canOperate
      && readiness?.point_artifact
      && !readiness.interval_artifact
      && (!candidate || candidate.status === "failed"),
  );
  const matchingBatch = batches.find((batch) =>
    batch.origin_date === readiness?.origin_date
    && batch.point_artifact_id === readiness?.point_artifact?.id
    && batch.interval_artifact_id === readiness?.interval_artifact?.id,
  );
  const selectedUsesActiveModel = selectedBatch?.point_artifact_id === readiness?.point_artifact?.id
    && selectedBatch?.interval_artifact_id === readiness?.interval_artifact?.id;

  return (
    <main className="forecast-page">
      <header className="forecast-heading">
        <div>
          <p className="section-label">Revenue planning</p>
          <h1>Forecast Center</h1>
          <p>Point forecast và dải Quantile LightGBM P10–P90 theo cùng lineage.</p>
        </div>
        <div className="horizon-switch" aria-label="Chọn horizon">
          <button className={horizon === 7 ? "is-active" : ""} type="button" onClick={() => setHorizon(7)}>7 ngày</button>
          <button className={horizon === 30 ? "is-active" : ""} type="button" onClick={() => setHorizon(30)}>30 ngày</button>
        </div>
      </header>

      {error && <div className="analytics-error" role="alert"><span>!</span><div><strong>Không thể hoàn tất yêu cầu</strong><p>{error}</p></div></div>}

      {loading ? <ForecastLoading /> : snapshot && readiness ? (
        <>
          <section className="forecast-readiness-grid">
            <ReadinessCard
              label="Point model"
              artifact={readiness.point_artifact}
              empty="Chưa active M3 cho horizon này"
            />
            <ReadinessCard
              label="Interval model"
              artifact={readiness.interval_artifact ?? readiness.interval_candidate}
              empty="Chưa train Quantile LightGBM"
            />
            <article className={`forecast-ready-card ${readiness.ready ? "is-ready" : ""}`}>
              <span>Forecast gate</span>
              <strong>{readiness.ready ? "Sẵn sàng tạo forecast" : "Chưa đủ lineage"}</strong>
              <small>Origin {formatDate(readiness.origin_date)} · cutoff {formatDate(readiness.feature_cutoff_date)}</small>
              <div className="forecast-actions">
                {canTrainQuantile && <button className="button button--ghost" type="button" disabled={working !== null} onClick={startQuantileTraining}>{working === "quantile" ? "Đang xếp hàng..." : "Train quantile"}</button>}
                {candidate?.status === "succeeded" && !candidate.is_active && canActivate && <button className="button button--ghost" type="button" disabled={working !== null} onClick={activateInterval}>{working === "activate" ? "Đang activate..." : "Activate interval"}</button>}
                <button className="button button--primary" type="button" disabled={!readiness.ready || !canOperate || working !== null} onClick={generateForecast}>{working === "forecast" ? "Đang tạo..." : `Tạo forecast ${horizon} ngày`}</button>
              </div>
              {matchingBatch?.status === "succeeded" && <small>Cùng dữ liệu, origin và artifact active sẽ dùng lại batch #{matchingBatch.id}. Xóa batch này để chạy lại; muốn đổi mô hình, hãy kích hoạt artifact mới trong Model Lab.</small>}
            </article>
          </section>

          {!readiness.ready && (
            <section className="forecast-blockers" aria-label="Điều kiện chưa đạt">
              <strong>Forecast chưa thể công bố</strong>
              <ul>{readiness.blockers.map((blocker) => <li key={blocker}>{blockerLabels[blocker] ?? blocker}</li>)}</ul>
            </section>
          )}

          <section className="forecast-lineage-strip">
            <div><span>Dataset fingerprint</span><code title={snapshot.fingerprint}>{snapshot.fingerprint}</code></div>
            <div><span>Point lineage</span><strong>{selectedBatch ? `Run #${selectedBatch.point_model_run_id} · Artifact #${selectedBatch.point_artifact_id}` : "—"}</strong></div>
            <div><span>Interval lineage</span><strong>{selectedBatch ? `Run #${selectedBatch.interval_model_run_id} · Artifact #${selectedBatch.interval_artifact_id}` : "—"}</strong></div>
            <div><span>Policy</span><strong>{selectedBatch?.forecast_policy_version ?? "—"}</strong></div>
          </section>
          {selectedBatch && !selectedUsesActiveModel && <p className="forecast-lineage-note">Batch đang xem dùng artifact cũ. Forecast mới sẽ dùng artifact active hiển thị ở trên.</p>}

          <section className="forecast-content-grid">
            <article className="analytics-panel forecast-chart-panel">
              <div className="analytics-panel__heading">
                <div><span>Forecast output</span><h2>Doanh thu dự báo và dải P10–P90</h2></div>
                {selectedBatch && <small className={`run-state run-state--${selectedBatch.status}`}>{selectedBatch.status}</small>}
              </div>
              {selectedBatch?.status === "succeeded" && selectedBatch.points.length > 0
                ? <ForecastChart points={selectedBatch.points} />
                : <div className="forecast-empty"><span>⌁</span><div><strong>{selectedBatch ? `Job đang ${selectedBatch.status}` : "Chưa có forecast"}</strong><p>{selectedBatch?.error?.message ?? "Hoàn tất model gate rồi tạo forecast đầu tiên."}</p></div></div>}
            </article>

            <article className="analytics-panel forecast-history-panel">
              <div className="analytics-panel__heading"><div><span>History</span><h2>Các batch gần nhất</h2></div><small>{batches.length} batch</small></div>
              {selectedBatch && canActivate && terminalStatuses.has(selectedBatch.status) && <button className="forecast-delete-button" type="button" disabled={working !== null} onClick={removeSelectedForecast}>{working === "delete" ? "Đang xóa..." : `Xóa batch #${selectedBatch.id}`}</button>}
              <div className="forecast-history-list">
                {batches.map((batch) => (
                  <button className={selectedBatch?.id === batch.id ? "is-selected" : ""} key={batch.id} type="button" onClick={() => setSelectedBatch(batch)}>
                    <span><b>Batch #{batch.id}</b><small>Origin {formatDate(batch.origin_date)}</small></span>
                    <span className={`run-state run-state--${batch.status}`}>{batch.status}</span>
                  </button>
                ))}
                {batches.length === 0 && <p className="forecast-history-empty">Chưa có batch cho horizon {horizon} ngày.</p>}
              </div>
            </article>
          </section>

          {selectedBatch?.status === "succeeded" && (
            <>
              <ForecastTable
                points={selectedBatch.points}
                explaining={working?.startsWith("explain-") ? working.slice(8) : null}
                onExplain={explainDate}
              />
              {explanation && <ExplanationPanel explanation={explanation} />}
            </>
          )}
        </>
      ) : null}
    </main>
  );
}

function ReadinessCard({ label, artifact, empty }: {
  label: string;
  artifact: ForecastReadiness["point_artifact"];
  empty: string;
}) {
  return (
    <article className="forecast-model-card">
      <div><span>{label}</span><span className={`run-state ${artifact?.is_active ? "run-state--active" : artifact ? `run-state--${artifact.status}` : ""}`}>{artifact?.is_active ? "active" : artifact?.status ?? "missing"}</span></div>
      <strong>{artifact ? `${artifact.model_code} · Artifact #${artifact.id}` : empty}</strong>
      <small>{artifact ? `Run #${artifact.source_run_id} · trained ${formatDate(artifact.training_as_of)}` : "Cần hoàn tất workflow trong Model Lab."}</small>
    </article>
  );
}

function ForecastChart({ points }: { points: ForecastPoint[] }) {
  const chart = useMemo(() => {
    const width = 760;
    const height = 270;
    const padding = { left: 58, right: 18, top: 18, bottom: 34 };
    const maximum = Math.max(...points.map((point) => point.p90), 1) * 1.08;
    const x = (index: number) => padding.left + (index / Math.max(points.length - 1, 1)) * (width - padding.left - padding.right);
    const y = (value: number) => padding.top + (1 - value / maximum) * (height - padding.top - padding.bottom);
    const line = (key: "point_value" | "p50") => points.map((point, index) => `${x(index)},${y(point[key])}`).join(" ");
    const band = [
      ...points.map((point, index) => `${x(index)},${y(point.p10)}`),
      ...[...points].reverse().map((point, reverseIndex) => `${x(points.length - reverseIndex - 1)},${y(point.p90)}`),
    ].join(" ");
    return { width, height, padding, maximum, x, y, line, band };
  }, [points]);
  const tickIndexes = Array.from(new Set([0, Math.floor((points.length - 1) / 2), points.length - 1]));
  return (
    <div className="forecast-chart-wrap">
      <svg className="forecast-chart" viewBox={`0 0 ${chart.width} ${chart.height}`} role="img" aria-label="Biểu đồ point forecast, P50 và dải P10 đến P90">
        {[0, .25, .5, .75, 1].map((ratio) => {
          const value = chart.maximum * ratio;
          const y = chart.y(value);
          return <g key={ratio}><line className="chart-grid-line" x1={chart.padding.left} x2={chart.width - chart.padding.right} y1={y} y2={y} /><text className="chart-axis-label" x={chart.padding.left - 8} y={y + 4} textAnchor="end">{money.format(value)}</text></g>;
        })}
        <polygon className="forecast-band" points={chart.band} />
        <polyline className="forecast-p50" points={chart.line("p50")} />
        <polyline className="forecast-point-line" points={chart.line("point_value")} />
        {tickIndexes.map((index) => <text className="chart-axis-label" key={index} x={chart.x(index)} y={chart.height - 8} textAnchor={index === 0 ? "start" : index === points.length - 1 ? "end" : "middle"}>{formatDate(points[index].forecast_date)}</text>)}
      </svg>
      <div className="forecast-chart-legend"><span><i className="legend-point" />Point model</span><span><i className="legend-p50" />Quantile P50</span><span><i className="legend-band" />P10–P90</span><small>P50 có thể khác point forecast.</small></div>
    </div>
  );
}

function ForecastTable({ points, explaining, onExplain }: {
  points: ForecastPoint[];
  explaining: string | null;
  onExplain: (forecastDate: string) => void;
}) {
  return (
    <section className="analytics-panel">
      <div className="analytics-panel__heading"><div><span>Daily values</span><h2>Chi tiết forecast</h2></div><small>{points.length} ngày</small></div>
      <div className="analytics-table-wrap">
        <table className="analytics-table forecast-table"><thead><tr><th>Ngày</th><th>Actual</th><th>Point</th><th>P10</th><th>P50</th><th>P90</th><th>Độ rộng</th><th /></tr></thead><tbody>{points.map((point) => <tr key={point.forecast_date}><td>{formatDate(point.forecast_date)}</td><td>{point.actual_value == null ? "Chưa mature" : <span title={point.actual_snapshot_id ? `Snapshot #${point.actual_snapshot_id}` : undefined}>{money.format(point.actual_value)}</span>}</td><td>{money.format(point.point_value)}</td><td>{money.format(point.p10)}</td><td>{money.format(point.p50)}</td><td>{money.format(point.p90)}</td><td>{money.format(point.p90 - point.p10)}</td><td><button className="forecast-explain-button" type="button" disabled={explaining !== null} onClick={() => onExplain(point.forecast_date)}>{explaining === point.forecast_date ? "Đang tải" : "Giải thích"}</button></td></tr>)}</tbody></table>
      </div>
    </section>
  );
}

function ExplanationPanel({ explanation }: { explanation: ForecastExplanation }) {
  const decomposition = explanation.decomposition;
  if (!explanation.supported || !decomposition) {
    return <section className="analytics-panel forecast-explanation"><div className="analytics-panel__heading"><div><span>Explanation</span><h2>Model chưa hỗ trợ giải thích cục bộ</h2></div></div><p>{explanation.message}</p></section>;
  }
  return (
    <section className="analytics-panel forecast-explanation" aria-live="polite">
      <div className="analytics-panel__heading">
        <div><span>Local explanation · {formatDate(explanation.forecast_date)}</span><h2>Điều gì đóng góp vào dự đoán?</h2></div>
        <small>M3 · Run #{explanation.point_model_run_id}</small>
      </div>
      <p className="forecast-explanation__note">Đây là đóng góp vào dự đoán của mô hình, không phải quan hệ nhân quả. Baseline dùng trung bình component trưởng thành từ {formatDate(decomposition.reference_from)} đến {formatDate(decomposition.reference_to)}.</p>
      <div className="forecast-decomposition-grid">
        <div><span>Baseline revenue</span><strong>{money.format(decomposition.baseline_revenue)}</strong></div>
        <div><span>Orders contribution</span><strong className={decomposition.orders_contribution >= 0 ? "is-positive" : "is-negative"}>{signedMoney(decomposition.orders_contribution)}</strong></div>
        <div><span>AOV contribution</span><strong className={decomposition.aov_contribution >= 0 ? "is-positive" : "is-negative"}>{signedMoney(decomposition.aov_contribution)}</strong></div>
        <div><span>Predicted revenue</span><strong>{money.format(decomposition.predicted_revenue)}</strong></div>
      </div>
      <div className="forecast-shap-grid">
        <ShapList title="Orders model" component={decomposition.orders} />
        <ShapList title="AOV model" component={decomposition.aov} />
      </div>
    </section>
  );
}

function ShapList({ title, component }: {
  title: string;
  component: NonNullable<ForecastExplanation["decomposition"]>["orders"];
}) {
  const maximum = Math.max(...component.top_contributions.map((item) => Math.abs(item.contribution)), 1);
  return (
    <div className="forecast-shap-list">
      <div><h3>{title}</h3><small>Baseline {component.baseline_value.toFixed(2)} → forecast {component.predicted_value.toFixed(2)} · SHAP scale: {component.contribution_scale}</small></div>
      {component.top_contributions.map((item) => (
        <div className="forecast-shap-row" key={item.feature_name}>
          <span title={`${item.feature_name} = ${item.feature_value.toFixed(4)}`}>{item.feature_name}</span>
          <i className={item.contribution >= 0 ? "is-positive" : "is-negative"} style={{ width: `${Math.max(4, Math.abs(item.contribution) / maximum * 100)}%` }} />
          <b>{item.contribution >= 0 ? "+" : ""}{item.contribution.toFixed(2)}</b>
        </div>
      ))}
    </div>
  );
}

function signedMoney(value: number): string {
  return `${value >= 0 ? "+" : "−"}${money.format(Math.abs(value))}`;
}

function ForecastLoading() {
  return <div className="forecast-loading" aria-label="Đang tải Forecast Center"><span /><span /><span /></div>;
}
