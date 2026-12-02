import { useEffect, useMemo, useState } from "react";

import { ApiError } from "../api/client";
import { listForecasts } from "../features/forecasts/api";
import type { ForecastBatch } from "../features/forecasts/types";
import { getLatestSnapshot } from "../features/modelLab/api";
import { getMonitoring } from "../features/monitoring/api";
import type { MonitoringReport } from "../features/monitoring/types";


const money = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
  maximumFractionDigits: 0,
});
const number = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 });

function message(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Không thể tải dữ liệu monitoring.";
}

export function MonitoringPage() {
  const [batches, setBatches] = useState<ForecastBatch[]>([]);
  const [runId, setRunId] = useState<number | null>(null);
  const [windowDays, setWindowDays] = useState(30);
  const [report, setReport] = useState<MonitoringReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    getLatestSnapshot()
      .then(async (snapshot) => {
        const [seven, thirty] = await Promise.all([
          listForecasts(snapshot.fingerprint, 7),
          listForecasts(snapshot.fingerprint, 30),
        ]);
        if (!active) return;
        const succeeded = [...seven, ...thirty].filter(
          (batch) => batch.status === "succeeded",
        );
        setBatches(succeeded);
        setRunId(succeeded[0]?.point_model_run_id ?? null);
      })
      .catch((requestError) => {
        if (active) setError(message(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!runId) {
      setReport(null);
      return;
    }
    let active = true;
    setLoading(true);
    setError(null);
    getMonitoring(runId, windowDays)
      .then((next) => { if (active) setReport(next); })
      .catch((requestError) => { if (active) setError(message(requestError)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [runId, windowDays]);

  const runs = useMemo(() => {
    const unique = new Map<number, ForecastBatch>();
    batches.forEach((batch) => {
      if (!unique.has(batch.point_model_run_id)) {
        unique.set(batch.point_model_run_id, batch);
      }
    });
    return [...unique.values()];
  }, [batches]);

  return (
    <main className="monitoring-page">
      <header className="forecast-heading">
        <div>
          <p className="section-label">Model operations</p>
          <h1>Monitoring</h1>
          <p>Chỉ đánh giá trên actual đã trưởng thành và lưu đầy đủ snapshot nguồn.</p>
        </div>
        <div className="monitoring-controls">
          <label><span>Point model run</span><select value={runId ?? ""} onChange={(event) => setRunId(Number(event.target.value) || null)}><option value="">Chưa có run</option>{runs.map((batch) => <option value={batch.point_model_run_id} key={batch.point_model_run_id}>Run #{batch.point_model_run_id} · {batch.horizon_days} ngày</option>)}</select></label>
          <label><span>Cửa sổ</span><select value={windowDays} onChange={(event) => setWindowDays(Number(event.target.value))}><option value={30}>30 ngày</option><option value={60}>60 ngày</option><option value={90}>90 ngày</option></select></label>
        </div>
      </header>

      {error && <div className="analytics-error" role="alert"><span>!</span><div><strong>Không thể tải monitoring</strong><p>{error}</p></div></div>}
      {loading && !report ? <div className="forecast-loading"><span /><span /><span /></div> : null}
      {!loading && runs.length === 0 ? <div className="forecast-empty"><span>◎</span><div><strong>Chưa có forecast thành công</strong><p>Tạo forecast trong Forecast Center trước khi theo dõi chất lượng.</p></div></div> : null}

      {report && (
        <>
          <section className="monitoring-summary">
            <MetricCard label="Actual coverage" value={`${number.format(report.actual_coverage * 100)}%`} detail={`${report.actual_count}/${report.prediction_count} prediction`} />
            <MetricCard label="WAPE" value={report.wape == null ? "Chờ actual" : `${number.format(report.wape)}%`} detail={`MAE ${report.mae == null ? "—" : money.format(report.mae)}`} />
            <MetricCard label="P10–P90 coverage" value={report.interval_coverage_p10_p90 == null ? "Chờ ≥5 actual" : `${number.format(report.interval_coverage_p10_p90 * 100)}%`} detail={`Width ${report.mean_interval_width == null ? "—" : money.format(report.mean_interval_width)}`} />
            <MetricCard label="Mean bias" value={report.mean_bias == null ? "—" : money.format(report.mean_bias)} detail="Dương = overforecast" />
          </section>

          <section className={`monitoring-status monitoring-status--${report.status}`}>
            <div><span>Monitoring state</span><strong>{report.status === "healthy" ? "Ổn định" : report.status === "warning" ? "Cần theo dõi" : "Đang chờ actual"}</strong></div>
            <p>Run #{report.point_model_run_id} · horizon {report.horizon_days} ngày · cửa sổ {report.window_days} ngày</p>
          </section>

          <section className="analytics-panel monitoring-alerts">
            <div className="analytics-panel__heading"><div><span>Rule-based alerts</span><h2>Cảnh báo chất lượng</h2></div><small>{report.alerts.length} cảnh báo</small></div>
            {report.alerts.length ? report.alerts.map((alert) => <div className={`monitoring-alert monitoring-alert--${alert.severity}`} key={alert.code}><span>{alert.severity === "warning" ? "!" : "i"}</span><div><strong>{alert.code}</strong><p>{alert.message}</p></div><small>{alert.value == null ? "" : number.format(alert.value)}{alert.threshold == null ? "" : ` / ngưỡng ${number.format(alert.threshold)}`}</small></div>) : <div className="monitoring-empty-alerts">Không có cảnh báo trong cửa sổ hiện tại.</div>}
          </section>

          <section className="forecast-lineage-strip">
            <div><span>Dataset fingerprint</span><code>{report.dataset_fingerprint}</code></div>
            <div><span>Observed from</span><strong>{report.observed_from ?? "Chưa có"}</strong></div>
            <div><span>Observed to</span><strong>{report.observed_to ?? "Chưa có"}</strong></div>
            <div><span>Actual policy</span><strong>Mature only</strong></div>
          </section>
        </>
      )}
    </main>
  );
}

function MetricCard({ label, value, detail }: {
  label: string;
  value: string;
  detail: string;
}) {
  return <article><span>{label}</span><strong>{value}</strong><small>{detail}</small></article>;
}
