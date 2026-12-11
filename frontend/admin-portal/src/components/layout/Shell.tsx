import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";

import { useAuth } from "../../lib/auth";
import { label } from "../../lib/format";
import { can } from "../../lib/permissions";

const NAV: { to: string; label: string; perm?: string; icon: string }[] = [
  { to: "/", label: "Dashboard", icon: "M3 12l9-9 9 9M5 10v10h5v-6h4v6h5V10" },
  { to: "/customers", label: "Customers", perm: "customers:read", icon: "M17 20h5v-2a4 4 0 00-5-3.9M9 20H2v-2a4 4 0 017-2.6M12 7a4 4 0 11-8 0 4 4 0 018 0zm8 1a3 3 0 11-6 0 3 3 0 016 0z" },
  { to: "/products", label: "Products", perm: "products:write", icon: "M4 6h16M4 12h16M4 18h10" },
  { to: "/applications", label: "Applications", perm: "applications:read", icon: "M9 12h6m-6 4h6M7 3h7l5 5v13H7z" },
  { to: "/policies", label: "Policies", perm: "policies:read", icon: "M12 3l8 3v6c0 5-3.4 8.5-8 10-4.6-1.5-8-5-8-10V6z" },
  { to: "/payments", label: "Payments", perm: "payments:read", icon: "M3 7h18v10H3zM3 11h18" },
  { to: "/claims", label: "Claims", perm: "claims:read", icon: "M12 8v5m0 3h.01M5 20h14L12 4z" },
  { to: "/ai-claims", label: "AI Claims Assistant", perm: "claims:read", icon: "M12 3l1.9 4.6L18.5 9l-4.6 1.9L12 15.5l-1.9-4.6L5.5 9l4.6-1.4zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" },
  { to: "/documents", label: "Documents", perm: "documents:read", icon: "M7 3h7l5 5v13H7zM14 3v5h5" },
  { to: "/assistant", label: "AI Knowledge Assistant", icon: "M8 10h8M8 14h5M21 12c0 4.4-4 8-9 8a9.9 9.9 0 01-4-.8L3 20l1.4-3.7A7.6 7.6 0 013 12c0-4.4 4-8 9-8s9 3.6 9 8z" },
  { to: "/knowledge-base", label: "AI Knowledge Base", perm: "knowledge:manage", icon: "M4 5a2 2 0 012-2h12v16H6a2 2 0 00-2 2zm0 0v16M8 7h6M8 11h6" },
  { to: "/users", label: "Users & roles", perm: "users:read", icon: "M12 12a4 4 0 100-8 4 4 0 000 8zm-7 9a7 7 0 0114 0" },
  { to: "/audit", label: "Audit logs", perm: "audit:read", icon: "M9 5h10M9 12h10M9 19h10M4 5h.01M4 12h.01M4 19h.01" },
  { to: "/reports", label: "Reports", perm: "reports:read", icon: "M4 20V10m6 10V4m6 16v-7m4 7H2" },
];

function Icon({ d }: { d: string }) {
  return <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>;
}

export function Brand() {
  return <span className="flex items-center gap-2 text-lg font-semibold text-white"><img src="/favicon.svg" alt="" className="h-8 w-8" /> InsureFlow <span className="rounded bg-white/15 px-1.5 py-0.5 text-xs font-medium">Admin</span></span>;
}

export function Shell() {
  const { user, logout, mfaSetupRequired } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const items = NAV.filter((n) => !n.perm || can(user?.roles, n.perm));
  const nav = (
    <nav aria-label="Admin" className="flex flex-col gap-1">
      {items.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.to === "/"} onClick={() => setOpen(false)}
          className={({ isActive }) => `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium ${isActive ? "bg-white/15 text-white" : "text-slate-300 hover:bg-white/10 hover:text-white"}`}>
          <Icon d={n.icon} /> {n.label}
        </NavLink>
      ))}
    </nav>
  );
  const side = <div className="flex h-full flex-col bg-slate-900 p-4"><div className="mb-6 px-2"><Brand /></div>{nav}<p className="mt-auto px-2 text-xs text-slate-500">Staff access is audited.</p></div>;
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[16rem_1fr]">
      <aside className="hidden lg:block">{side}</aside>
      {open && <div className="fixed inset-0 z-40 bg-slate-900/40 lg:hidden" onClick={() => setOpen(false)}><div className="h-full w-72" onClick={(e) => e.stopPropagation()}>{side}</div></div>}
      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 lg:px-8">
          <button type="button" className="rounded-lg p-2 text-slate-700 hover:bg-slate-100 lg:hidden" aria-label="Open menu" onClick={() => setOpen(true)}><Icon d="M4 6h16M4 12h16M4 18h16" /></button>
          <div className="ml-auto flex items-center gap-3">
            <NavLink to="/account" className="text-right text-sm">
              <span className="block font-medium text-slate-900">{user?.fullName}</span>
              <span className="block text-xs text-slate-500">{user?.roles.map(label).join(", ")}</span>
            </NavLink>
            <button type="button" onClick={async () => { await logout(); navigate("/login"); }} className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">Sign out</button>
          </div>
        </header>
        {mfaSetupRequired && <div className="bg-amber-50 px-4 py-2 text-sm text-amber-900 lg:px-8">Two-factor authentication is required for staff. <NavLink to="/account" className="font-medium underline">Set it up now</NavLink>.</div>}
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 lg:px-8"><Outlet /></main>
      </div>
    </div>
  );
}
