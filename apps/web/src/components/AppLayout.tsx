import { NavLink, Outlet } from "react-router-dom";
import type { ReactNode } from "react";
import { useEffect } from "react";

import { useAuth } from "../features/auth/AuthProvider";

const roleLabels = { admin: "Quản trị viên", analyst: "Chuyên viên phân tích", manager: "Người quản lý" };
const paths = {
  overview: <><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
  chart: <><path d="M3 20V4M3 20h18M7 16l4-5 3 2 5-7"/></>,
  users: <><circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M17 5a3 3 0 0 1 0 6M18 14a5 5 0 0 1 3 5v1"/></>,
  forecast: <><path d="M3 17l6-6 4 3 8-9M16 5h5v5"/></>,
  model: <><path d="M9 3h6M10 3v7l-5 8a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-8V3M8 15h8"/></>,
  monitor: <><path d="M2 12h4l3-6 4 12 3-6h6"/></>,
  import: <><path d="M12 3v12m0-12L8 7m4-4 4 4M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/></>,
};
function Icon({ children }: { children: ReactNode }) { return <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>; }
function Nav({ to, icon, children, end }: { to: string; icon: ReactNode; children: ReactNode; end?: boolean }) { return <NavLink className={({ isActive }) => `nav-item${isActive ? " nav-item--active" : ""}`} to={to} end={end}><Icon>{icon}</Icon><span>{children}</span></NavLink>; }

export function AppLayout() {
  const { user, logout } = useAuth();
  const canImport = user?.role === "admin" || user?.role === "analyst";
  useEffect(() => {
    const focusSearch = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.altKey || event.ctrlKey || event.metaKey || event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement) return;
      const search = document.querySelector<HTMLInputElement>(".table-search");
      if (search) { event.preventDefault(); search.focus(); }
    };
    window.addEventListener("keydown", focusSearch);
    return () => window.removeEventListener("keydown", focusSearch);
  }, []);
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand brand--sidebar"><span className="brand__mark" aria-hidden="true"><i/><i/><i/></span><strong>Salescope</strong></div>
      <nav className="sidebar__nav" aria-label="Điều hướng chính">
        <Nav to="/" icon={paths.overview} end>Tổng quan</Nav>
        <p className="sidebar__section-label">Phân tích</p>
        <Nav to="/analytics" icon={paths.chart}>Doanh thu</Nav>
        <Nav to="/customers" icon={paths.users}>Khách hàng</Nav>
        <Nav to="/forecasts" icon={paths.forecast}>Dự báo</Nav>
        <Nav to="/model-lab" icon={paths.model}>Mô hình</Nav>
        <Nav to="/monitoring" icon={paths.monitor}>Giám sát</Nav>
        {canImport && <><p className="sidebar__section-label sidebar__section-label--spaced">Quản trị</p><Nav to="/imports" icon={paths.import}>Nhập dữ liệu</Nav></>}
      </nav>
      <div className="sidebar__footer"><div className="user-mini"><span className="user-mini__copy"><strong>{user?.email}</strong><small>{user ? roleLabels[user.role] : ""}</small></span></div><button className="sidebar__logout" type="button" onClick={logout}>Đăng xuất</button></div>
    </aside>
    <div className="workspace"><Outlet /></div>
  </div>;
}
