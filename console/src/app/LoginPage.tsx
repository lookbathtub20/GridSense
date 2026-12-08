import React, { useState } from "react";
import { Lock, Zap } from "lucide-react";
import { useAuth } from "./auth";
import { ErrorBanner } from "../shared/StateViews";

const DEMO_ACCOUNTS = [
  { label: "Operator", user: "operator", pass: "operator123" },
  { label: "Engineer", user: "engineer", pass: "engineer123" },
  { label: "Planner", user: "planner", pass: "planner123" },
  { label: "Admin", user: "admin", pass: "admin123" },
];

export function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("operator");
  const [password, setPassword] = useState("operator123");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(username, password);
    } catch (err) {
      setError(err);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-6">
      <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900/90 p-7 shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="h-11 w-11 rounded-xl bg-sky-500/15 border border-sky-500/40 flex items-center justify-center">
            <Zap className="h-6 w-6 text-sky-400" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-white">GridSense Control Room</h1>
            <p className="text-xs text-slate-400">
              Sign in to access feeder forecasts, anomalies, SOP RAG &amp; dispatch triage
            </p>
          </div>
        </div>

        {error != null && (
          <div className="mb-4">
            <ErrorBanner error={error} />
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Username</label>
            <input
              type="text"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Password</label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={submitting}
            className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
          >
            <Lock className="h-4 w-4" />
            {submitting ? "Authenticating..." : "Sign In"}
          </button>
        </form>

        <div className="mt-6 pt-4 border-t border-slate-800">
          <div className="text-[11px] uppercase tracking-wider text-slate-400 mb-2">
            Demo Role Quick-Fill
          </div>
          <div className="grid grid-cols-4 gap-2">
            {DEMO_ACCOUNTS.map((acc) => (
              <button
                key={acc.user}
                type="button"
                onClick={() => {
                  setUsername(acc.user);
                  setPassword(acc.pass);
                }}
                className="rounded-lg border border-slate-700 bg-slate-950/70 px-2 py-1.5 text-xs text-slate-300 hover:border-sky-500/60 hover:text-white"
              >
                {acc.label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
