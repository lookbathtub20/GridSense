import React from "react";
import { NavLink } from "react-router-dom";
import {
  Activity,
  AlertOctagon,
  BookOpenCheck,
  LogOut,
  ServerCog,
  TrendingUp,
  Zap,
} from "lucide-react";
import { useAuth } from "../app/auth";
import type { UserRole } from "../api/types";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  roles: UserRole[];
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Operator Home & Triage", icon: Activity, roles: ["operator", "admin"] },
  { to: "/anomalies", label: "Anomaly Inbox", icon: AlertOctagon, roles: ["operator", "admin"] },
  { to: "/forecast", label: "Forecast Explorer", icon: TrendingUp, roles: ["operator", "planner", "admin"] },
  { to: "/knowledge", label: "Knowledge Assistant", icon: BookOpenCheck, roles: ["operator", "engineer", "planner", "admin"] },
  { to: "/platform", label: "Platform & MLOps", icon: ServerCog, roles: ["admin"] },
];

export function Layout({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex">
      <aside className="w-64 shrink-0 border-r border-slate-800/80 bg-slate-900/70 flex flex-col">
        <div className="px-5 py-4 border-b border-slate-800/80 flex items-center gap-2.5">
          <div className="h-9 w-9 rounded-lg bg-sky-500/15 border border-sky-500/40 flex items-center justify-center">
            <Zap className="h-5 w-5 text-sky-400" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-white">GridSense</div>
            <div className="text-[11px] text-slate-400">Control Room Console</div>
          </div>
        </div>

        <nav className="flex-1 px-3 py-4 space-y-1">
          {NAV_ITEMS.map((item) => {
            const allowed = user ? item.roles.includes(user.role) : false;
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  [
                    "flex items-center justify-between rounded-lg px-3 py-2.5 text-sm transition-colors",
                    isActive
                      ? "bg-sky-500/15 text-sky-300 border border-sky-500/30 font-medium"
                      : allowed
                      ? "text-slate-300 hover:bg-slate-800/70 hover:text-white"
                      : "text-slate-500 hover:bg-slate-900/60",
                  ].join(" ")
                }
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </span>
                {!allowed && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                    403
                  </span>
                )}
              </NavLink>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-800/80 space-y-3">
          <div className="rounded-lg bg-slate-950/70 border border-slate-800 px-3 py-2">
            <div className="text-xs text-slate-400">Signed in as</div>
            <div className="mt-0.5 flex items-center justify-between">
              <span className="text-sm font-semibold text-white">{user?.username}</span>
              <span className="rounded-full bg-sky-500/20 border border-sky-500/40 px-2 py-0.5 text-[11px] font-mono uppercase text-sky-300">
                {user?.role}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={logout}
            className="w-full flex items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-800/70 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            <LogOut className="h-3.5 w-3.5" />
            Sign Out
          </button>
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 border-b border-slate-800/80 bg-slate-900/40 px-6 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span className="inline-block h-2 w-2 rounded-full bg-emerald-400" />
            <span>Gateway Connected · Asia/Kolkata Display</span>
          </div>
          <div className="text-xs font-mono text-slate-400">
            12 Feeders · 600 Meters · Hybrid RAG + Agentic Triage
          </div>
        </header>
        <main className="flex-1 p-6 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}
