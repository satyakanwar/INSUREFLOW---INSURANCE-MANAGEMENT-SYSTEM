import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";

import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";

const NAV: { to: string; label: string; icon: string }[] = [
  { to: "/", label: "Dashboard", icon: "M3 12l9-9 9 9M5 10v10h5v-6h4v6h5V10" },
  { to: "/plans", label: "Insurance plans", icon: "M4 6h16M4 12h16M4 18h10" },
  { to: "/calculator", label: "Premium calculator", icon: "M7 3h10v18H7zM9 7h6M9 11h2m2 0h2M9 15h2m2 0h2" },
  { to: "/applications", label: "Applications", icon: "M9 12h6m-6 4h6M7 3h7l5 5v13H7z" },
  { to: "/policies", label: "My policies", icon: "M12 3l8 3v6c0 5-3.4 8.5-8 10-4.6-1.5-8-5-8-10V6z" },
  { to: "/payments", label: "Payments", icon: "M3 7h18v10H3zM3 11h18" },
  { to: "/claims", label: "Claims", icon: "M12 8v5m0 3h.01M5 20h14L12 4z" },
  { to: "/ai-assistant", label: "AI Assistant", icon: "M12 3l1.9 4.6L18.5 9l-4.6 1.9L12 15.5l-1.9-4.6L5.5 9l4.6-1.4zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" },
  { to: "/assistant", label: "Document Q&A", icon: "M21 12a8 8 0 01-11.6 7.1L4 20l1-4.6A8 8 0 1121 12zM8.5 12h.01M12 12h.01M15.5 12h.01" },
  { to: "/profile", label: "Profile & KYC", icon: "M12 12a4 4 0 100-8 4 4 0 000 8zm-7 9a7 7 0 0114 0" },
];

function Icon({ d }: { d: string }) {
  return <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"><path d={d} /></svg>;
}

function NotificationBell() {
  const { data } = useQuery({ queryKey: ["unread-count"], queryFn: async () => (await api.get<{ count: number }>("/notifications/me/unread-count")).data, refetchInterval: 30_000 });
  const count = data?.count ?? 0;
  return (
    <Link to="/notifications" className="relative rounded-full p-2 text-slate-600 hover:bg-slate-100" aria-label={`Notifications, ${count} unread`}>
      <Icon d="M15 17h5l-1.4-1.4A2 2 0 0118 14.2V11a6 6 0 10-12 0v3.2a2 2 0 01-.6 1.4L4 17h5m6 0a3 3 0 11-6 0" />
      {count > 0 && <span className="absolute -right-0.5 -top-0.5 flex h-5 min-w-5 items-center justify-center rounded-full bg-red-600 px-1 text-[11px] font-semibold text-white">{count > 99 ? "99+" : count}</span>}
    </Link>
  );
}

export function Brand({ suffix }: { suffix?: string }) {
  return (
    <span className="flex items-center gap-2 text-lg font-semibold text-brand-800">
      <img src="/favicon.svg" alt="" className="h-8 w-8" /> InsureFlow{suffix && <span className="text-sm font-medium text-slate-500">{suffix}</span>}
    </span>
  );
}

export function Shell({ children }: { children?: ReactNode }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const nav = (
    <nav aria-label="Main" className="flex flex-col gap-1">
      {NAV.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.to === "/"} onClick={() => setOpen(false)}
          className={({ isActive }) => `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium ${isActive ? "bg-brand-50 text-brand-800" : "text-slate-700 hover:bg-slate-100"}`}>
          <Icon d={n.icon} /> {n.label}
        </NavLink>
      ))}
    </nav>
  );
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[16rem_1fr]">
      <aside className="hidden border-r border-slate-200 bg-white p-4 lg:block">
        <div className="mb-6 px-2"><Brand /></div>
        {nav}
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 bg-slate-900/40 lg:hidden" onClick={() => setOpen(false)}>
          <div className="h-full w-72 bg-white p-4" onClick={(e) => e.stopPropagation()}>
            <div className="mb-6 px-2"><Brand /></div>
            {nav}
          </div>
        </div>
      )}
      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-slate-200 bg-white/90 px-4 py-3 backdrop-blur lg:px-8">
          <button type="button" className="rounded-lg p-2 text-slate-700 hover:bg-slate-100 lg:hidden" aria-label="Open menu" onClick={() => setOpen(true)}>
            <Icon d="M4 6h16M4 12h16M4 18h16" />
          </button>
          <span className="lg:hidden"><Brand /></span>
          <div className="ml-auto flex items-center gap-2">
            <NotificationBell />
            <span className="hidden text-sm text-slate-700 sm:inline">{user?.fullName}</span>
            <button type="button" onClick={async () => { await logout(); navigate("/login"); }} className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">
              Sign out
            </button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 lg:px-8">{children ?? <Outlet />}</main>
        <footer className="px-4 pb-6 text-center text-xs text-slate-500 lg:px-8">
          Development build · Plans and premiums are illustrative and not insurer-approved.
        </footer>
      </div>
    </div>
  );
}
