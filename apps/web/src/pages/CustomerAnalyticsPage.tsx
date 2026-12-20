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
const segmentColors: Record<string, string> = {
  champions: "#7939d5", at_risk: "#e96b25", hibernating: "#cd4c87",
  promising: "#069caf", loyal: "#3d78db", new: "#14986f",
  big_spenders: "#9a5fb5", regular: "#7b827b",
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
  const [search, setSearch] = useState("");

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
  const segments = [...(report?.segments ?? [])].sort((a, b) => b.monetary - a.monetary);
  const totalCustomers = segments.reduce((sum, item) => sum + item.customers, 0);
  const totalRevenue = segments.reduce((sum, item) => sum + item.monetary, 0);
  const filteredItems = report?.items.filter((item) => item.customer_unique_id.toLowerCase().includes(search.toLowerCase()) || (segmentLabels[item.segment] ?? item.segment).toLowerCase().includes(search.toLowerCase())) ?? [];

  return (
    <main className="customer-page">
      <header className="forecast-heading">
        <div>
          <h1>Khách hàng</h1>
          <p>Phân nhóm theo lần mua gần nhất, tần suất và giá trị chi tiêu (RFM).</p>
        </div>
        <div className="customer-controls">
          <label><span>Tính đến ngày</span><input type="date" value={asOfDate} max={dataset?.mature_until} onChange={(event) => setAsOfDate(event.target.value)} /></label>
          <label><span>Cửa sổ</span><select value={windowDays} onChange={(event) => setWindowDays(Number(event.target.value))}><option value={90}>90 ngày</option><option value={180}>180 ngày</option><option value={365}>365 ngày</option><option value={730}>730 ngày</option></select></label>
          {canBuild ? <button className="button button--primary" type="button" disabled={!dataset || !asOfDate || working} onClick={build}>{working ? "Đang tính..." : "Cập nhật phân khúc"}</button> : null}
        </div>
      </header>

      {error ? <div className="analytics-error" role="alert"><span>!</span><div><strong>Không thể tải RFM</strong><p>{error}</p></div></div> : null}
      {loading && !report ? <div className="forecast-loading"><span /><span /><span /></div> : null}
      {!loading && !report ? <div className="forecast-empty"><span>◎</span><div><strong>Chưa có phân khúc khách hàng</strong><p>Chọn ngày và cập nhật phân khúc để bắt đầu phân tích khách hàng.</p></div></div> : null}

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
              <div className="analytics-panel__heading"><div><h2>Phân khúc khách hàng</h2></div><small>{number.format(report.total)} khách</small></div>
              <p className="segment-caption">Theo số khách</p><div className="segment-stack" role="img" aria-label="Tỷ trọng khách hàng theo phân khúc">{segments.map((segment) => <span key={segment.segment} style={{ width: `${totalCustomers ? segment.customers / totalCustomers * 100 : 0}%`, background: segmentColors[segment.segment] ?? "#7b827b" }} title={`${segmentLabels[segment.segment] ?? segment.segment}: ${number.format(segment.customers)} khách`} />)}</div>
              <p className="segment-caption">Theo doanh thu</p><div className="segment-stack" role="img" aria-label="Tỷ trọng doanh thu theo phân khúc">{segments.map((segment) => <span key={segment.segment} style={{ width: `${totalRevenue ? segment.monetary / totalRevenue * 100 : 0}%`, background: segmentColors[segment.segment] ?? "#7b827b" }} title={`${segmentLabels[segment.segment] ?? segment.segment}: ${money.format(segment.monetary)}`} />)}</div>
              <div className="segment-table"><div className="segment-table__head"><span>Phân khúc</span><span>Khách</span><span>Doanh thu</span></div>{segments.map((segment) => <div key={segment.segment}><span><i style={{ background: segmentColors[segment.segment] ?? "#7b827b" }} />{segmentLabels[segment.segment] ?? segment.segment}</span><span>{number.format(segment.customers)}</span><strong>{money.format(segment.monetary)}</strong></div>)}</div>
            </article>
            <article className="analytics-panel">
              <div className="analytics-panel__heading"><div><h2>Lịch sử phân tích</h2></div><small>{history.length} lần</small></div>
              <div className="forecast-history-list customer-history">
                {history.map((item) => <button className={item.id === report.id ? "is-selected" : ""} type="button" key={item.id} onClick={() => selectSnapshot(item.id)}><span><b>Lần phân tích #{item.id}</b><small>{item.as_of_date} · {item.window_days} ngày</small></span><small>{number.format(item.customer_count)} khách</small></button>)}
              </div>
            </article>
          </section>

          <details className="technical-details"><summary>Chi tiết kỹ thuật về cách tính RFM</summary><section className="customer-cutoffs">
            <div className="analytics-panel__heading"><div><h2>Ngưỡng điểm và giá trị trùng</h2></div></div>
            <p>Q20/Q40/Q60/Q80 được học riêng trên snapshot. Giá trị trùng được xếp hạng ổn định bằng customer unique ID; không dùng thông tin định danh cá nhân.</p>
            <div className="customer-cutoff-grid">
              {(["recency", "frequency", "monetary"] as const).map((metric) => {
                const cutoff = report.cutoff_metadata.metrics[metric];
                return <div key={metric}><span>{metric}</span><strong>{cutoff.quantile_values.map((value) => number.format(value)).join(" · ")}</strong><small>{cutoff.direction === "lower_is_better" ? "Thấp hơn tốt hơn" : "Cao hơn tốt hơn"}</small></div>;
              })}
            </div>
          <div className="technical-meta"><span>Dữ liệu: {report.dataset_fingerprint}</span><span>Scoring: {report.scoring_version}</span><span>Segment: {report.segment_rules_version}</span></div></section></details>

          <section className="analytics-panel">
            <div className="analytics-panel__heading"><div><h2>Chi tiết khách hàng</h2></div><small>Trang {page}/{totalPages}</small></div>
            <input className="table-search" type="search" aria-label="Tìm khách hàng trong trang" placeholder="Tìm mã khách hoặc phân khúc (/)" value={search} onChange={(event) => setSearch(event.target.value)} />
            <div className="table-wrap"><table className="analytics-table customer-table"><thead><tr><th>Mã khách hàng</th><th>Vòng đời</th><th>Lần mua gần nhất</th><th>Số lần mua</th><th>Chi tiêu</th><th>R / F / M</th><th>Phân khúc</th></tr></thead><tbody>{filteredItems.map((item) => <tr key={item.customer_unique_id}><td><code>{item.customer_unique_id}</code></td><td><span className={`customer-lifecycle customer-lifecycle--${item.lifecycle}`}>{item.lifecycle === "new" ? "Mới" : "Quay lại"}</span></td><td>{item.recency_days} ngày</td><td>{number.format(item.frequency)}</td><td>{money.format(item.monetary)}</td><td><b>{item.r_score} / {item.f_score} / {item.m_score}</b></td><td><span className="segment-name"><i style={{ background: segmentColors[item.segment] ?? "#7b827b" }} />{segmentLabels[item.segment] ?? item.segment}</span></td></tr>)}</tbody></table>{filteredItems.length === 0 && <p className="home-empty">Không có khách hàng khớp với từ khóa trong trang này.</p>}</div>
            <div className="customer-pagination"><button className="button button--ghost" type="button" disabled={page <= 1 || loading} onClick={() => selectSnapshot(report.id, page - 1)}>Trang trước</button><span>{report.total} khách · {report.page_size} dòng/trang</span><button className="button button--ghost" type="button" disabled={page >= totalPages || loading} onClick={() => selectSnapshot(report.id, page + 1)}>Trang sau</button></div>
          </section>

        </>
      ) : null}
    </main>
  );
}
