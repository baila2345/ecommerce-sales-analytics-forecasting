import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { getAnalyticsDashboard } from "../features/analytics/api";
import { currencyFormatter, numberFormatter } from "../features/analytics/formatters";
import type { AnalyticsDashboard } from "../features/analytics/types";
import { getRfmHistory, getRfmSnapshot } from "../features/customers/api";
import type { RfmPage } from "../features/customers/types";
import { listForecasts } from "../features/forecasts/api";
import type { ForecastBatch } from "../features/forecasts/types";
import { getLatestSnapshot } from "../features/modelLab/api";

function percentChange(current: number, previous: number): string | null {
  if (previous === 0) return null;
  const value = ((current - previous) / previous) * 100;
  return `${value > 0 ? "+" : ""}${new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 1 }).format(value)}%`;
}

export function HomePage() {
  const [dashboard, setDashboard] = useState<AnalyticsDashboard | null>(null);
  const [rfm, setRfm] = useState<RfmPage[]>([]);
  const [forecast, setForecast] = useState<ForecastBatch | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.allSettled([
      getAnalyticsDashboard({}),
      getLatestSnapshot().then(async (snapshot) => {
        const [history, seven, thirty] = await Promise.all([
          getRfmHistory(snapshot.fingerprint).catch(() => []),
          listForecasts(snapshot.fingerprint, 7).catch(() => []),
          listForecasts(snapshot.fingerprint, 30).catch(() => []),
        ]);
        const reports = await Promise.all(history.slice(0, 2).map((item) => getRfmSnapshot(item.id, 1)));
        const latest = [...seven, ...thirty].filter((item) => item.status === "succeeded")
          .sort((a, b) => b.id - a.id)[0] ?? null;
        return { reports, latest };
      }),
    ]).then(([sales, other]) => {
      if (!active) return;
      if (sales.status === "fulfilled") setDashboard(sales.value);
      else setError(true);
      if (other.status === "fulfilled") {
        setRfm(other.value.reports);
        setForecast(other.value.latest);
      }
      setLoading(false);
    });
    return () => { active = false; };
  }, []);

  const trend = dashboard?.revenue_trend ?? [];
  const currentMonth = trend.at(-1);
  const previousMonth = trend.at(-2);
  const currentRisk = rfm[0]?.segments.find((item) => item.segment === "at_risk")?.customers;
  const previousRisk = rfm[1]?.segments.find((item) => item.segment === "at_risk")?.customers;
  const evaluated = forecast?.points.filter((point) => point.actual_value != null) ?? [];
  const forecastTotal = evaluated.reduce((sum, point) => sum + point.point_value, 0);
  const actualTotal = evaluated.reduce((sum, point) => sum + (point.actual_value ?? 0), 0);

  return <main className="admin-home">
    <header className="home-heading"><div><h1>Tổng quan</h1><p>Doanh thu, khách hàng và chất lượng dự báo từ dữ liệu hiện có.</p></div><Link to="/analytics">Xem báo cáo chi tiết →</Link></header>
    {error && <p className="analytics-error" role="alert">Không tải được doanh thu. Hãy kiểm tra dữ liệu đã nhập và thử lại.</p>}
    {loading ? <div className="analytics-loading" aria-label="Đang tải tổng quan"><span /><span /><span /></div> : <>
      <section className="home-metrics" aria-label="Chỉ số chính">
        <article><span>Doanh thu tháng gần nhất</span><strong>{currentMonth ? currencyFormatter.format(currentMonth.revenue) : "Chưa có dữ liệu"}</strong><small>{currentMonth && previousMonth ? `${percentChange(currentMonth.revenue, previousMonth.revenue) ?? "Chưa thể so sánh"} so với tháng trước` : "Cần ít nhất hai tháng để so sánh"}</small></article>
        <article><span>Khách cần chú ý (At risk)</span><strong>{currentRisk == null ? "Chưa phân khúc" : numberFormatter.format(currentRisk)}</strong><small>{currentRisk != null && previousRisk != null ? `${percentChange(currentRisk, previousRisk) ?? "Chưa thể so sánh"} so với lần phân khúc trước` : "Cần hai lần phân khúc để so sánh"}</small></article>
        <article><span>Dự báo so với thực tế</span><strong>{evaluated.length ? percentChange(forecastTotal, actualTotal) ?? "Chưa thể so sánh" : "Đang chờ thực tế"}</strong><small>{evaluated.length ? `${evaluated.length} ngày đã có số thực tế · dự báo ${currencyFormatter.format(forecastTotal)}` : "Chỉ tính các ngày đã chốt số liệu"}</small></article>
      </section>
      <section className="home-detail-grid">
        <article className="analytics-panel"><div className="analytics-panel__heading"><div><h2>Doanh thu theo tháng</h2></div></div>{trend.length ? <div className="home-month-list">{trend.slice(-6).reverse().map((month) => <div key={month.period}><span>{month.period}</span><strong>{currencyFormatter.format(month.revenue)}</strong></div>)}</div> : <p className="home-empty">Chưa có doanh thu. Nhập dữ liệu đơn hàng để xem xu hướng.</p>}<Link className="home-section-link" to="/analytics">Phân tích doanh thu →</Link></article>
        <article className="analytics-panel"><div className="analytics-panel__heading"><div><h2>Việc cần theo dõi</h2></div></div><div className="home-action-list"><div><strong>Khách hàng</strong><p>{rfm[0] ? `Lần phân khúc gần nhất: ${rfm[0].as_of_date}.` : "Chưa có phân khúc khách hàng."}</p><Link to="/customers">Xem khách hàng →</Link></div><div><strong>Dự báo</strong><p>{forecast ? `${evaluated.length}/${forecast.points.length} ngày đã có thực tế.` : "Chưa có lần dự báo thành công."}</p><Link to={forecast ? "/monitoring" : "/forecasts"}>{forecast ? "Xem giám sát →" : "Tạo dự báo →"}</Link></div></div></article>
      </section>
    </>}
  </main>;
}
