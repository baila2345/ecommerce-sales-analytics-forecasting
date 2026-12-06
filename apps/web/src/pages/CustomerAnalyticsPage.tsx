import { useEffect, useState } from "react";

import { ApiError } from "../api/client";
import {
  createRfmSnapshot,
  getRfmHistory,
  getRfmSnapshot,
} from "../features/customers/api";
import type { RfmHistory, RfmPage } from "../features/customers/types";
import { useAuth } from "../features/auth/AuthProvider";
import { getLatestSnapshot } from "../features/modelLab/api";
import type { DatasetSnapshot } from "../features/modelLab/types";


const number = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
  maximumFractionDigits: 0,
});

const segmentLabels: Record<string, string> = {
  champions: "Champions",
  loyal: "Loyal",
  promising: "Promising",
  at_risk: "At risk",
  hibernating: "Hibernating",
  big_spenders: "Big spenders",
  regular: "Regular",
};

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Không thể tải dữ liệu khách hàng.";
}

function growth(value: number | null): string {
  if (value == null) return "Không xác định";
  return `${value > 0 ? "+" : ""}${number.format(value)}%`;
}

export function CustomerAnalyticsPage() {
  const { user } = useAuth();
  const canBuild = user?.role === "admin" || user?.role === "analyst";
  const [dataset, setDataset] = useState<DatasetSnapshot | null>(null);
  const [history, setHistory] = useState<RfmHistory[]>([]);
  const [report, setReport] = useState<RfmPage | null>(null);
  const [asOfDate, setAsOfDate] = useState("");
  const [windowDays, setWindowDays] = useState(365);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = async (fingerprint: string) => {
    const items = await getRfmHistory(fingerprint);
    setHistory(items);
    return items;
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    getLatestSnapshot()
      .then(async (latest) => {
        if (!active) return;
        setDataset(latest);
        setAsOfDate(latest.mature_until);
        const items = await getRfmHistory(latest.fingerprint);
        if (!active) return;
        setHistory(items);
        if (items[0]) {
          const latestReport = await getRfmSnapshot(items[0].id, 1);
          if (active) {
            setReport(latestReport);
            setWindowDays(latestReport.window_days);
            setAsOfDate(latestReport.as_of_date);
          }
        }
      })
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  const build = async () => {
    if (!dataset) return;
    setWorking(true);
    setError(null);
    try {
      const next = await createRfmSnapshot(
        dataset.fingerprint,
        asOfDate,
        windowDays,
      );
      setReport(next);
      setPage(1);
      await loadHistory(dataset.fingerprint);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setWorking(false);
    }
  };

  const selectSnapshot = async (snapshotId: number, nextPage = 1) => {
    setLoading(true);
    setError(null);
    try {
      const next = await getRfmSnapshot(snapshotId, nextPage);
      setReport(next);
      setPage(nextPage);
      setAsOfDate(next.as_of_date);
      setWindowDays(next.window_days);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setLoading(false);
    }
  };

  const totalPages = report ? Math.max(1, Math.ceil(report.total / report.page_size)) : 1;

  return (
    <main className="customer-page">
      <header className="forecast-heading">
        <div>
          <p className="section-label">Customer analytics</p>
          <h1>RFM & vòng đời khách hàng</h1>
          <p>Scoring tái lập theo customer unique ID, dữ liệu delivered và cutoff đã trưởng thành.</p>
        </div>
        <div className="customer-controls">
          <label><span>As-of date</span><input type="date" value={asOfDate} max={dataset?.mature_until} onChange={(event) => setAsOfDate(event.target.value)} /></label>
          <label><span>Cửa sổ</span><select value={windowDays} onChange={(event) => setWindowDays(Number(event.target.value))}><option value={90}>90 ngày</option><option value={180}>180 ngày</option><option value={365}>365 ngày</option><option value={730}>730 ngày</option></select></label>
          {canBuild ? <button className="button button--primary" type="button" disabled={!dataset || !asOfDate || working} onClick={build}>{working ? "Đang tính..." : "Tạo RFM snapshot"}</button> : null}
        </div>
      </header>

      {error ? <div className="analytics-error" role="alert"><span>!</span><div><strong>Không thể tải RFM</strong><p>{error}</p></div></div> : null}
      {loading && !report ? <div className="forecast-loading"><span /><span /><span /></div> : null}
      {!loading && !report ? <div className="forecast-empty"><span>◎</span><div><strong>Chưa có RFM snapshot</strong><p>Chọn cutoff và tạo snapshot đầu tiên để phân tích khách hàng.</p></div></div> : null}

      {report ? (
        <>
          <section className="monitoring-summary customer-summary">
            <article><span>Khách hiện tại</span><strong>{number.format(report.summary.current.customers)}</strong><small>{growth(report.summary.growth_percent.customers)} so với kỳ trước</small></article>
            <article><span>Khách mới</span><strong>{number.format(report.summary.current.new_customers)}</strong><small>{growth(report.summary.growth_percent.new_customers)} so với kỳ trước</small></article>
            <article><span>Khách quay lại</span><strong>{number.format(report.summary.current.returning_customers)}</strong><small>{growth(report.summary.growth_percent.returning_customers)} so với kỳ trước</small></article>
            <article><span>Khoảng quan sát</span><strong>{report.window_days} ngày</strong><small>{report.window_start_date} → {report.as_of_date}</small></article>
          </section>

          <section className="customer-grid">
            <article className="analytics-panel">
              <div className="analytics-panel__heading"><div><span>Segment distribution</span><h2>Phân khúc khách hàng</h2></div><small>{report.total} khách</small></div>
              <div className="customer-segments">
                {report.segments.map((segment) => <div key={segment.segment}><span><b>{segmentLabels[segment.segment] ?? segment.segment}</b><small>{number.format(segment.customers)} khách</small></span><strong>{money.format(segment.monetary)}</strong></div>)}
              </div>
            </article>
            <article className="analytics-panel">
              <div className="analytics-panel__heading"><div><span>Snapshot history</span><h2>Lịch sử RFM</h2></div><small>{history.length} bản</small></div>
              <div className="forecast-history-list customer-history">
                {history.map((item) => <button className={item.id === report.id ? "is-selected" : ""} type="button" key={item.id} onClick={() => selectSnapshot(item.id)}><span><b>Snapshot #{item.id}</b><small>{item.as_of_date} · {item.window_days} ngày</small></span><small>{item.customer_count} khách</small></button>)}
              </div>
            </article>
          </section>

          <section className="analytics-panel customer-cutoffs">
            <div className="analytics-panel__heading"><div><span>Scoring quality</span><h2>Cutoff quantile và xử lý tie</h2></div><small>{report.scoring_method}</small></div>
            <p>Q20/Q40/Q60/Q80 được học riêng trên snapshot. Giá trị trùng được xếp hạng ổn định bằng customer unique ID; không dùng thông tin định danh cá nhân.</p>
            <div className="customer-cutoff-grid">
              {(["recency", "frequency", "monetary"] as const).map((metric) => {
                const cutoff = report.cutoff_metadata.metrics[metric];
                return <div key={metric}><span>{metric}</span><strong>{cutoff.quantile_values.map((value) => number.format(value)).join(" · ")}</strong><small>{cutoff.direction === "lower_is_better" ? "Thấp hơn tốt hơn" : "Cao hơn tốt hơn"}</small></div>;
              })}
            </div>
          </section>

          <section className="analytics-panel">
            <div className="analytics-panel__heading"><div><span>Customer-level RFM</span><h2>Chi tiết điểm và segment</h2></div><small>Trang {page}/{totalPages}</small></div>
            <div className="table-wrap"><table className="analytics-table customer-table"><thead><tr><th>Customer unique ID</th><th>Lifecycle</th><th>Recency</th><th>Frequency</th><th>Monetary</th><th>R / F / M</th><th>Segment</th></tr></thead><tbody>{report.items.map((item) => <tr key={item.customer_unique_id}><td><code>{item.customer_unique_id}</code></td><td><span className={`customer-lifecycle customer-lifecycle--${item.lifecycle}`}>{item.lifecycle === "new" ? "Mới" : "Quay lại"}</span></td><td>{item.recency_days} ngày</td><td>{number.format(item.frequency)}</td><td>{money.format(item.monetary)}</td><td><b>{item.r_score} / {item.f_score} / {item.m_score}</b></td><td>{segmentLabels[item.segment] ?? item.segment}</td></tr>)}</tbody></table></div>
            <div className="customer-pagination"><button className="button button--ghost" type="button" disabled={page <= 1 || loading} onClick={() => selectSnapshot(report.id, page - 1)}>Trang trước</button><span>{report.total} khách · {report.page_size} dòng/trang</span><button className="button button--ghost" type="button" disabled={page >= totalPages || loading} onClick={() => selectSnapshot(report.id, page + 1)}>Trang sau</button></div>
          </section>

          <section className="forecast-lineage-strip">
            <div><span>Dataset fingerprint</span><code>{report.dataset_fingerprint}</code></div>
            <div><span>Scoring</span><strong>{report.scoring_version}</strong></div>
            <div><span>Tie policy</span><strong>Stable rank</strong></div>
            <div><span>Segment rules</span><strong>{report.segment_rules_version}</strong></div>
          </section>
        </>
      ) : null}
    </main>
  );
}
