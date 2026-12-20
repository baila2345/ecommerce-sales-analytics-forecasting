import { useState } from "react";

import { currencyFormatter, numberFormatter } from "../formatters";
import type { DeliveryPerformance, ProductPerformance, RegionPerformance, SellerPerformance } from "../types";

type Column<T> = { label: string; value: (row: T) => string | number; search?: (row: T) => string; render?: (row: T) => React.ReactNode; numeric?: boolean };

function CopyId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  return <button className="copy-id" type="button" title={id} aria-label={`Sao chép mã ${id}`} onClick={() => { void navigator.clipboard?.writeText(id).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1600); }); }}>{copied ? "Đã sao chép" : `${id.slice(0, 8)}… ⧉`}</button>;
}

function DataTable<T>({ rows, columns, searchLabel }: { rows: T[]; columns: Column<T>[]; searchLabel: string }) {
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<number | null>(null);
  const [descending, setDescending] = useState(true);
  const filtered = rows.filter((row) => columns.some((column) => `${column.value(row)} ${column.search?.(row) ?? ""}`.toLowerCase().includes(search.toLowerCase())));
  const sorted = sort === null ? filtered : [...filtered].sort((a, b) => {
    const first = columns[sort].value(a), second = columns[sort].value(b);
    const comparison = typeof first === "number" && typeof second === "number" ? first - second : String(first).localeCompare(String(second), "vi");
    return descending ? -comparison : comparison;
  });
  return <div><input className="table-search" type="search" aria-label={searchLabel} placeholder="Tìm trong bảng (/)" value={search} onChange={(event) => setSearch(event.target.value)} /><div className="analytics-table-wrap"><table className="analytics-table"><thead><tr>{columns.map((column, index) => <th className={column.numeric ? "is-numeric" : ""} key={column.label}><button className="sort-header" type="button" aria-label={`Sắp xếp theo ${column.label}`} onClick={() => { setDescending(sort === index ? !descending : true); setSort(index); }}>{column.label}{sort === index ? (descending ? " ↓" : " ↑") : ""}</button></th>)}</tr></thead><tbody>{sorted.map((row, index) => <tr key={index}>{columns.map((column) => <td className={column.numeric ? "is-numeric" : ""} key={column.label}>{column.render ? column.render(row) : String(column.value(row))}</td>)}</tr>)}</tbody></table></div>{sorted.length === 0 && <p className="home-empty">Không có dữ liệu phù hợp.</p>}</div>;
}

export function ProductTable({ rows }: { rows: ProductPerformance[] }) { return <DataTable rows={rows} searchLabel="Tìm sản phẩm" columns={[
  { label: "Sản phẩm", value: (row) => row.category, search: (row) => row.product_id, render: (row) => <span><strong>{row.category}</strong><br /><CopyId id={row.product_id} /></span> },
  { label: "Đã bán", value: (row) => row.units, render: (row) => numberFormatter.format(row.units), numeric: true },
  { label: "Doanh thu", value: (row) => row.revenue, render: (row) => <strong>{currencyFormatter.format(row.revenue)}</strong>, numeric: true },
]} />; }
export function SellerTable({ rows }: { rows: SellerPerformance[] }) { return <DataTable rows={rows} searchLabel="Tìm người bán" columns={[
  { label: "Người bán", value: (row) => row.location, search: (row) => row.seller_id, render: (row) => <span><strong>{row.location || "Chưa rõ khu vực"}</strong><br /><CopyId id={row.seller_id} /></span> },
  { label: "Đơn hàng", value: (row) => row.orders, render: (row) => numberFormatter.format(row.orders), numeric: true },
  { label: "Doanh thu", value: (row) => row.revenue, render: (row) => <strong>{currencyFormatter.format(row.revenue)}</strong>, numeric: true },
]} />; }
export function RegionTable({ rows }: { rows: RegionPerformance[] }) { return <DataTable rows={rows} searchLabel="Tìm bang" columns={[
  { label: "Bang", value: (row) => row.state },
  { label: "Khách hàng", value: (row) => row.customers, render: (row) => numberFormatter.format(row.customers), numeric: true },
  { label: "Đơn hàng", value: (row) => row.orders, render: (row) => numberFormatter.format(row.orders), numeric: true },
  { label: "Doanh thu", value: (row) => row.revenue, render: (row) => <strong>{currencyFormatter.format(row.revenue)}</strong>, numeric: true },
]} />; }
export function DeliveryTable({ rows }: { rows: DeliveryPerformance[] }) { return <DataTable rows={rows} searchLabel="Tìm bang giao hàng" columns={[
  { label: "Bang", value: (row) => row.state },
  { label: "Đơn đã giao", value: (row) => row.delivered_orders, render: (row) => numberFormatter.format(row.delivered_orders), numeric: true },
  { label: "Giao trung bình", value: (row) => row.average_days, render: (row) => `${row.average_days} ngày`, numeric: true },
  { label: "Đúng hạn", value: (row) => row.on_time_rate, render: (row) => `${row.on_time_rate}%`, numeric: true },
]} />; }
