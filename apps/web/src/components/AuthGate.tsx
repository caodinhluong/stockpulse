import React, { useEffect, useState } from "react";
import { TrendingUp } from "lucide-react";
import { fetchHealth, loginWithPassword, type AuthSession } from "../lib/api";

interface AuthGateProps {
  onAuthenticated: (session: AuthSession) => void;
}

const DEMO_ACCOUNTS = [
  {
    testId: "demo-login-admin",
    label: "Supply Director / CFO",
    role: "SUPPLY_ADMIN",
    email: "admin@stockpulse.dev",
    pass: "Admin@2026",
    desc: "Full governance: approve & cancel POs, receive goods, register SKUs & inspect audit trail.",
  },
  {
    testId: "demo-login-planner",
    label: "Demand Planner",
    role: "PLANNER",
    email: "planner@stockpulse.dev",
    pass: "Planner@2026",
    desc: "Daily planning: commit optimized POs, receive warehouse goods & ingest POS sales.",
  },
  {
    testId: "demo-login-viewer",
    label: "Executive Auditor",
    role: "VIEWER",
    email: "viewer@stockpulse.dev",
    pass: "Viewer@2026",
    desc: "Read-only visibility: ABC-XYZ matrix, ECharts forecasts, What-If shocks & CSV exports.",
  },
];

export default function AuthGate({ onAuthenticated }: AuthGateProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [demo, setDemo] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth()
      .then((health) => setDemo(health.demo_mode))
      .catch(() => setError("Unable to reach the StockPulse API"));
  }, []);

  const signIn = async (targetEmail: string, targetPass: string) => {
    setBusy(true);
    setError(null);
    try {
      const session = await loginWithPassword(targetEmail, targetPass);
      onAuthenticated(session);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 px-4 py-10 text-slate-100">
      <div className="w-full max-w-2xl space-y-6 rounded-2xl border border-slate-800 bg-slate-900/80 p-7 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-teal-600 shadow-lg shadow-emerald-500/20">
            <TrendingUp className="h-6 w-6 text-white" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-xl font-bold text-white">StockPulse v2.0</h1>
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-emerald-300">
                Polars + DuckDB + TimescaleDB
              </span>
            </div>
            <p className="text-xs text-slate-400">
              ABC-XYZ Inventory Intelligence • Row-Locked PO Pipeline • What-If Supply Shock Simulator
            </p>
          </div>
        </div>

        {error && (
          <div
            data-testid="auth-error"
            className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs font-medium text-rose-200"
          >
            {error}
          </div>
        )}

        {demo && (
        <div>
          <div className="mb-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            1-Click Demo Supply Chain Roles
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {DEMO_ACCOUNTS.map((acc) => (
              <button
                key={acc.email}
                type="button"
                data-testid={acc.testId}
                disabled={busy}
                onClick={() => signIn(acc.email, acc.pass)}
                className="flex flex-col justify-between rounded-xl border border-slate-700 bg-slate-950/70 p-3.5 text-left transition hover:border-emerald-500/70 hover:bg-slate-900 disabled:opacity-50"
              >
                <div>
                  <div className="text-xs font-bold text-emerald-300">{acc.label}</div>
                  <div className="mt-0.5 font-mono text-[10px] text-slate-500">{acc.role}</div>
                  <p className="mt-2 text-[11px] leading-relaxed text-slate-400">{acc.desc}</p>
                </div>
                <div className="mt-3 text-[11px] font-semibold text-emerald-400">Sign in →</div>
              </button>
            ))}
          </div>
        </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            signIn(email, password);
          }}
          className="space-y-3 border-t border-slate-800 pt-5"
        >
          <div className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
            {demo ? "Or sign in with credentials" : "Sign in"}
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-[11px] text-slate-400" htmlFor="login-email">
                Email
              </label>
              <input
                id="login-email"
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400" htmlFor="login-pass">
                Password
              </label>
              <input
                id="login-pass"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            data-testid="login-submit"
            className="w-full rounded-xl bg-emerald-600 py-2.5 text-xs font-bold text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            {busy ? "Authenticating..." : "Sign In to StockPulse Console"}
          </button>
        </form>
      </div>
    </div>
  );
}
