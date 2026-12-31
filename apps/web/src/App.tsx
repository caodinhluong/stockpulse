import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Boxes,
  Calculator,
  CheckCircle2,
  ClipboardList,
  Download,
  PackageCheck,
  PackageX,
  Send,
  TrendingUp,
  XCircle,
  Zap,
} from "lucide-react";
import AuthGate from "./components/AuthGate";
import ForecastChart from "./components/ForecastChart";
import {
  ApiError,
  approvePO,
  cancelPO,
  clearSession,
  downloadCsv,
  fetchAuditLogs,
  fetchHealth,
  fetchMe,
  fetchOverview,
  fetchPurchaseOrders,
  fetchSkuForecast,
  fmtVND,
  getStoredSession,
  ingestSale,
  newCommit,
  onSessionExpired,
  optimizePO,
  receivePO,
  setExpectedArrival,
  sendCommit,
  simulateShock,
  streamEvents,
  type AuditLogDTO,
  type AuthSession,
  type CommitAttempt,
  type ForecastResponse,
  type OverviewResponse,
  type PoOptimizeResponse,
  type PurchaseOrderDTO,
  type ShockSimulationResponse,
} from "./lib/api";
import {
  canApproveOrAdmin,
  canPlanOrReceive,
  deliveryNote,
  plus,
  poStatusBadgeClass,
  riskBadgeClass,
} from "./lib/stockpulse-helpers";

export default function App() {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [booting, setBooting] = useState(true);

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [cellFilter, setCellFilter] = useState<string | null>(null);
  const [selectedSkuId, setSelectedSkuId] = useState<number | null>(null);
  const [horizon, setHorizon] = useState<number>(30);
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);

  const [budgetM, setBudgetM] = useState<number>(500);
  const [poPlan, setPoPlan] = useState<PoOptimizeResponse | null>(null);
  // An order that got no answer: it may or may not have gone through
  const [unanswered, setUnanswered] = useState<CommitAttempt | null>(null);
  const [purchaseOrders, setPurchaseOrders] = useState<PurchaseOrderDTO[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogDTO[]>([]);

  // Quick daily sale ingest state
  const [saleUnits, setSaleUnits] = useState<number>(12);
  const [deductOnHand, setDeductOnHand] = useState<boolean>(true);

  // What-If Supply Shock Simulator state
  const [leadMult, setLeadMult] = useState<number>(1.5);
  const [demandMult, setDemandMult] = useState<number>(1.3);
  const [shockResult, setShockResult] = useState<ShockSimulationResponse | null>(null);

  const [activeTab, setActiveTab] = useState<"forecast" | "optimizer" | "orders" | "simulator">(
    "forecast"
  );
  const [sseState, setSseState] = useState<"CONNECTING" | "LIVE" | "OFFLINE">("OFFLINE");
  const [lastLiveMsg, setLastLiveMsg] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const refreshSeqRef = useRef(0);
  const refreshAllRef = useRef(async () => {});
  const loadFailedRef = useRef(false);
  const sseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const canPlan = canPlanOrReceive(session?.user.role);
  const isAdmin = canApproveOrAdmin(session?.user.role);

  const refreshAll = useCallback(async () => {
    if (!session) return;
    const seq = ++refreshSeqRef.current;
    try {
      const [ov, pos, plan] = await Promise.all([
        fetchOverview(cellFilter),
        fetchPurchaseOrders(),
        optimizePO(budgetM * 1_000_000),
      ]);
      if (seq !== refreshSeqRef.current) return;
      if (loadFailedRef.current) setBanner(null);
      loadFailedRef.current = false;
      setOverview(ov);
      setPurchaseOrders(pos);
      setPoPlan(plan);
      if (ov.skus.length > 0) {
        setSelectedSkuId((prev) =>
          prev && ov.skus.some((s) => s.id === prev) ? prev : ov.skus[0].id
        );
      }

      if (canApproveOrAdmin(session.user.role)) {
        const logs = await fetchAuditLogs();
        if (seq !== refreshSeqRef.current) return;
        setAuditLogs(logs);
      } else {
        setAuditLogs([]);
      }
    } catch (e) {
      if (seq !== refreshSeqRef.current) return;
      loadFailedRef.current = true;
      setBanner({
        kind: "err",
        text: e instanceof Error ? e.message : "Unable to load StockPulse API",
      });
    }
  }, [session, cellFilter, budgetM]);
  refreshAllRef.current = refreshAll;

  useEffect(() => {
    onSessionExpired(() => {
      handleLogout();
      setBanner(null);
    });
    const saved = getStoredSession();
    if (!saved) {
      setBooting(false);
      return;
    }
    fetchMe()
      .then((user) => setSession({ token: saved.token, user }))
      .catch(() => {
        clearSession();
        setSession(null);
      })
      .finally(() => setBooting(false));
  }, []);

  useEffect(() => {
    if (!session) {
      setSseState("OFFLINE");
      return;
    }
    const stream = new AbortController();
    let connections = 0;
    streamEvents(stream.signal, setSseState, ({ event, data }) => {
      if (event === "stockpulse_event") {
        try {
          const parsed = JSON.parse(data);
          if (parsed?.message) setLastLiveMsg(`${parsed.eventType}: ${parsed.message}`);
        } catch {
          // ignore
        }
      } else if (++connections === 1 && !loadFailedRef.current) {
        return; // The first load is already under way; later connections may have missed events.
      }
      if (sseTimerRef.current) clearTimeout(sseTimerRef.current);
      sseTimerRef.current = setTimeout(() => refreshAllRef.current(), 120);
    });
    return () => {
      if (sseTimerRef.current) clearTimeout(sseTimerRef.current);
      stream.abort();
    };
  }, [session]);

  useEffect(() => {
    if (session) refreshAll();
  }, [session, refreshAll]);

  useEffect(() => {
    if (!session || !overview || !selectedSkuId) return;
    let current = true;
    fetchSkuForecast(selectedSkuId, horizon)
      .then((fc) => current && setForecast(fc))
      .catch(
        (e) => current && setBanner({ kind: "err", text: e instanceof Error ? e.message : "Forecast error" })
      );
    return () => {
      current = false;
    };
    // overview: sales, deliveries and their dates change the projection too
  }, [session, overview, selectedSkuId, horizon]);

  const handleLogout = () => {
    clearSession();
    setSession(null);
    setOverview(null);
    setForecast(null);
    setPurchaseOrders([]);
    setAuditLogs([]);
    setShockResult(null);
    setUnanswered(null);
    setBanner(null);
    setLastLiveMsg(null);
  };

  const handleLogSale = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedSkuId || !overview) return;
    setBusy(true);
    setBanner(null);
    try {
      // The page may have been left open past midnight, and this total belongs to the day it shows
      const { business_date: today } = await fetchHealth();
      if (today !== overview.business_date) {
        await refreshAll();
        setBanner({ kind: "err", text: `It is now ${today}. Check the total for that day and save it again.` });
        return;
      }
      await ingestSale({
        sku_id: selectedSkuId,
        sale_date: overview.business_date,
        units_sold: saleUnits,
        deduct_on_hand: deductOnHand,
      });
      setBanner({
        kind: "ok",
        text: `Saved ${saleUnits} sold on ${overview.business_date} for SKU #${selectedSkuId}.`,
      });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Sale ingest failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleCommitPO = async () => {
    if (!poPlan) return;
    const attempt =
      unanswered ??
      newCommit(poPlan, `Committed from ${poPlan.cash_budget_vnd / 1_000_000}M VND CFO Cash Optimizer`);
    setBusy(true);
    setBanner(null);
    try {
      const res = await sendCommit(attempt);
      setUnanswered(null);
      const codes = res.purchase_orders.map((p) => p.po_code).join(", ");
      setBanner({
        kind: "ok",
        text: `Committed ${res.created_count} supplier PO(s): ${codes} (on_order_qty incremented atomically).`,
      });
      setActiveTab("orders");
      await refreshAll();
    } catch (err) {
      const refused = err instanceof ApiError && err.status < 500;
      setUnanswered(refused ? null : attempt);
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "PO commit failed" });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleApprovePO = async (poId: number) => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await approvePO(poId);
      setBanner({
        kind: "ok",
        text: `CFO/Admin approved ${res.po_code}. It is expected on ${res.expected_arrival_date}.`,
      });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Approve failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleSetArrival = async (e: React.FormEvent<HTMLFormElement>, poId: number) => {
    e.preventDefault();
    const date = String(new FormData(e.currentTarget).get("date"));
    setBusy(true);
    setBanner(null);
    try {
      const res = await setExpectedArrival(poId, date);
      setBanner({ kind: "ok", text: `${res.po_code} is now expected on ${res.expected_arrival_date}.` });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Changing the date failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleReceivePO = async (poId: number) => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await receivePO(poId);
      setBanner({
        kind: "ok",
        text: `Received goods for ${res.po_code}: +${res.received_units} units moved from on-order to on-hand!`,
      });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Receive failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleCancelPO = async (poId: number) => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await cancelPO(poId);
      setBanner({
        kind: "ok",
        text: `Cancelled ${res.po_code} and released reserved on-order inventory.`,
      });
      await refreshAll();
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Cancel failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleRunShock = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await simulateShock({
        lead_time_multiplier: leadMult,
        demand_multiplier: demandMult,
        cash_budget_vnd: budgetM * 1_000_000,
      });
      setShockResult(res);
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "Simulation failed" });
    } finally {
      setBusy(false);
    }
  };

  const handleCsvExport = async (path: string, filename: string) => {
    setBusy(true);
    setBanner(null);
    try {
      await downloadCsv(path, filename);
      setBanner({ kind: "ok", text: `Downloaded ${filename} (RFC 4180 formula-safe CSV).` });
    } catch (err) {
      setBanner({ kind: "err", text: err instanceof Error ? err.message : "CSV export failed" });
    } finally {
      setBusy(false);
    }
  };

  if (booting) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-xs text-slate-400">
        Initializing StockPulse...
      </div>
    );
  }

  if (!session) {
    return <AuthGate onAuthenticated={(s) => setSession(s)} />;
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-30 border-b border-slate-800 bg-slate-950/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-teal-600 shadow-lg shadow-emerald-500/20">
              <TrendingUp className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-base font-bold text-white">StockPulse</h1>
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-300">
                  Polars + DuckDB + TimescaleDB
                </span>
                <span
                  data-testid="sse-status"
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${
                    sseState === "LIVE"
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                      : "border-slate-700 bg-slate-900 text-slate-400"
                  }`}
                >
                  {sseState === "LIVE" ? "● LIVE SSE" : `○ ${sseState}`}
                </span>
              </div>
              <p className="text-xs text-slate-400">
                {lastLiveMsg ??
                  "ABC-XYZ Intelligence • Holt-Winters / Croston-SBA • Row-Locked PO Lifecycle • Shock Simulator"}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              data-testid="active-role"
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-[11px] font-bold text-emerald-300"
            >
              {session.user.role}
            </div>
            <button
              type="button"
              data-testid="logout-btn"
              onClick={handleLogout}
              className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              Switch Role
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-5 py-6">
        {/* 4-Tab Bar + CSV Exports */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              data-testid="tab-forecast"
              onClick={() => setActiveTab("forecast")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                activeTab === "forecast"
                  ? "bg-emerald-600 text-white"
                  : "bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              ABC-XYZ &amp; Forecast
            </button>
            <button
              type="button"
              data-testid="tab-optimizer"
              onClick={() => setActiveTab("optimizer")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                activeTab === "optimizer"
                  ? "bg-emerald-600 text-white"
                  : "bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <Calculator className="h-3.5 w-3.5" />
              Cash-Flow PO Optimizer
            </button>
            <button
              type="button"
              data-testid="tab-orders"
              onClick={() => setActiveTab("orders")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                activeTab === "orders"
                  ? "bg-emerald-600 text-white"
                  : "bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <ClipboardList className="h-3.5 w-3.5" />
              PO Pipeline ({purchaseOrders.length})
            </button>
            <button
              type="button"
              data-testid="tab-simulator"
              onClick={() => setActiveTab("simulator")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                activeTab === "simulator"
                  ? "bg-emerald-600 text-white"
                  : "bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <Zap className="h-3.5 w-3.5" />
              Shock Simulator &amp; Audit
            </button>
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              data-testid="btn-export-skus-csv"
              disabled={busy}
              onClick={() => handleCsvExport("/v1/skus/export.csv", "stockpulse-skus.csv")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" />
              SKUs CSV
            </button>
            <button
              type="button"
              data-testid="btn-export-po-csv"
              disabled={busy}
              onClick={() => handleCsvExport("/v1/po/export.csv", "stockpulse-purchase-orders.csv")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" />
              POs CSV
            </button>
          </div>
        </div>

        {banner && (
          <div
            data-testid="status-banner"
            className={`rounded-xl border px-4 py-3 text-xs font-medium ${
              banner.kind === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/40 bg-rose-500/10 text-rose-200"
            }`}
          >
            {banner.text}
          </div>
        )}

        {/* Executive KPI Cards */}
        {overview && (
          <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span>Total Inventory Capital</span>
                <Boxes className="h-3.5 w-3.5 text-sky-400" />
              </div>
              <div className="mt-1 text-xl font-extrabold text-white">
                {fmtVND(overview.summary.total_inventory_value_vnd)}
              </div>
              <div className="mt-1 text-[10px] text-slate-500" data-testid="sales-as-of">
                Sales up to {overview.summary.sales_as_of}
              </div>
            </div>
            <div className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-4">
              <div className="flex items-center justify-between text-[11px] text-rose-300">
                <span>Stockout Imminent</span>
                <AlertTriangle className="h-3.5 w-3.5 text-rose-400" />
              </div>
              <div className="mt-1 text-xl font-extrabold text-rose-400">
                {overview.summary.stockout_imminent_count} SKUs
              </div>
            </div>
            <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
              <div className="text-[11px] text-amber-300">Below Reorder Point</div>
              <div className="mt-1 text-xl font-extrabold text-amber-300">
                {overview.summary.reorder_now_count} SKUs
              </div>
            </div>
            <div className="rounded-xl border border-violet-500/30 bg-violet-500/5 p-4">
              <div className="flex items-center justify-between text-[11px] text-violet-300">
                <span>Dead-Stock Trap</span>
                <PackageX className="h-3.5 w-3.5 text-violet-400" />
              </div>
              <div className="mt-1 text-xl font-extrabold text-violet-300">
                {fmtVND(overview.summary.dead_stock_value_vnd)}
              </div>
            </div>
            <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
              <div className="text-[11px] text-emerald-300">Full Replenishment Need</div>
              <div className="mt-1 text-xl font-extrabold text-emerald-400">
                {fmtVND(overview.summary.total_suggested_po_vnd)}
              </div>
            </div>
          </section>
        )}

        {/* TAB 1: ABC-XYZ Matrix & ECharts Demand Forecast */}
        {activeTab === "forecast" && overview && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <aside className="space-y-4 lg:col-span-5">
              <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="flex items-center justify-between">
                  <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                    ABC-XYZ 9-Cell Matrix (Click to Filter)
                  </h2>
                  {cellFilter && (
                    <button
                      type="button"
                      onClick={() => setCellFilter(null)}
                      className="text-[11px] font-semibold text-emerald-400 hover:underline"
                    >
                      Clear ({cellFilter})
                    </button>
                  )}
                </div>

                <div className="mt-3 grid grid-cols-3 gap-2">
                  {(["AX", "AY", "AZ", "BX", "BY", "BZ", "CX", "CY", "CZ"] as const).map(
                    (cell) => {
                      const count = overview.abc_xyz_matrix[cell] ?? 0;
                      const active = cellFilter === cell;
                      return (
                        <button
                          key={cell}
                          type="button"
                          data-testid={`abc-cell-${cell}`}
                          onClick={() => setCellFilter(active ? null : cell)}
                          className={`rounded-xl border p-2.5 text-left transition ${
                            active
                              ? "border-emerald-400 bg-emerald-500/20 text-white"
                              : count > 0
                              ? "border-slate-700 bg-slate-950/70 text-slate-200 hover:border-slate-500"
                              : "border-slate-800/70 bg-slate-950/30 text-slate-500"
                          }`}
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono text-xs font-bold">{cell}</span>
                            <span className="text-sm font-extrabold">{count}</span>
                          </div>
                          <div className="mt-0.5 text-[9px] text-slate-400">
                            {cell[0] === "A" ? "Top 80%" : cell[0] === "B" ? "Mid 15%" : "Tail 5%"}{" "}
                            • {cell[1] === "X" ? "Stable" : cell[1] === "Y" ? "Variable" : "Erratic"}
                          </div>
                        </button>
                      );
                    }
                  )}
                </div>
              </div>

              <div className="space-y-2">
                {overview.skus.map((sku) => {
                  const selected = sku.id === selectedSkuId;
                  const delivery = deliveryNote(sku);
                  return (
                    <button
                      key={sku.id}
                      type="button"
                      data-testid={`sku-card-${sku.sku_code}`}
                      onClick={() => setSelectedSkuId(sku.id)}
                      className={`w-full rounded-xl border p-3.5 text-left transition ${
                        selected
                          ? "border-emerald-500/80 bg-slate-900 shadow-lg shadow-emerald-500/10"
                          : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[11px] font-bold text-emerald-300">
                              {sku.sku_code}
                            </span>
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-bold text-slate-200">
                              {sku.abc_xyz}
                            </span>
                          </div>
                          <div className="mt-1 truncate text-xs font-bold text-white">
                            {sku.name}
                          </div>
                        </div>
                        <span
                          className={`shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-bold ${riskBadgeClass(
                            sku.risk_status
                          )}`}
                        >
                          {sku.risk_status.replace(/_/g, " ")}
                        </span>
                      </div>

                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                        <span data-testid={`sku-stock-${sku.sku_code}`}>
                          On-hand <strong className="text-slate-200">{sku.on_hand_qty}</strong> •
                          On-order <strong className="text-sky-300">{sku.on_order_qty}</strong> •
                          ROP <strong className="text-amber-300">{sku.reorder_point}</strong>
                        </span>
                        <span>
                          Cover:{" "}
                          <strong
                            className={
                              sku.days_until_empty <= sku.lead_time_days
                                ? "text-rose-400"
                                : "text-slate-200"
                            }
                          >
                            {sku.days_of_supply >= 999 ? "∞" : `${sku.days_of_supply}d`}
                          </strong>
                        </span>
                      </div>
                      {delivery && (
                        <div
                          data-testid={`sku-delivery-${sku.sku_code}`}
                          className={`mt-1 text-[11px] ${delivery.bad ? "text-rose-300" : "text-sky-300"}`}
                        >
                          {delivery.text}
                        </div>
                      )}
                    </button>
                  );
                })}
              </div>
            </aside>

            <section className="lg:col-span-7">
              {forecast ? (
                <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span
                          data-testid="selected-sku-code"
                          className="font-mono text-xs font-bold text-emerald-400"
                        >
                          {forecast.sku.sku_code}
                        </span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-bold text-white">
                          Class {forecast.sku.abc_xyz} (CV {forecast.sku.demand_cv})
                        </span>
                      </div>
                      <h2 className="mt-1 text-lg font-bold text-white">{forecast.sku.name}</h2>
                      <p className="text-xs text-slate-400">
                        Supplier: {forecast.sku.supplier_name} • Margin {forecast.sku.margin_pct}% •
                        Lead Time {forecast.sku.lead_time_days}d (±{forecast.sku.lead_time_std_days}d)
                      </p>
                    </div>

                    <div className="text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        {[14, 30, 60].map((h) => (
                          <button
                            key={h}
                            type="button"
                            onClick={() => setHorizon(h)}
                            className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                              horizon === h
                                ? "bg-emerald-600 text-white"
                                : "bg-slate-800 text-slate-400 hover:text-white"
                            }`}
                          >
                            {h}d
                          </button>
                        ))}
                      </div>
                      <div className="mt-1 text-xl font-extrabold text-indigo-300">
                        {forecast.forecast.total_forecast_units} units
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Suggested PO: <strong>{forecast.sku.suggested_order_qty}</strong> (
                        {fmtVND(forecast.sku.suggested_po_cost_vnd)})
                      </div>
                    </div>
                  </div>

                  <ForecastChart data={forecast} />

                  {/* POS Daily Sale Ingest into TimescaleDB Hypertable */}
                  <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
                    <div className="text-xs font-bold uppercase tracking-wider text-slate-400">
                      Ingest Daily POS Sale Into TimescaleDB Hypertable
                    </div>
                    {!canPlan ? (
                      <p
                        data-testid="viewer-readonly-notice"
                        className="mt-2 text-xs text-amber-300"
                      >
                        Read-only VIEWER role — sales ingestion, PO commits, and goods receipts
                        require PLANNER or SUPPLY_ADMIN.
                      </p>
                    ) : (
                      <form onSubmit={handleLogSale} className="mt-2.5 flex flex-wrap items-center gap-3">
                        <div className="flex items-center gap-2 text-xs text-slate-300">
                          <span>Total sold on {overview?.business_date}:</span>
                          <input
                            type="number"
                            data-testid="input-sale-units"
                            min={0}
                            max={1000}
                            value={saleUnits}
                            onChange={(e) => setSaleUnits(Number(e.target.value) || 0)}
                            className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
                          />
                        </div>
                        <label className="flex items-center gap-1.5 text-xs text-slate-300">
                          <input
                            type="checkbox"
                            checked={deductOnHand}
                            onChange={(e) => setDeductOnHand(e.target.checked)}
                            className="accent-emerald-500"
                          />
                          Deduct on-hand stock
                        </label>
                        <button
                          type="submit"
                          data-testid="btn-log-sale"
                          disabled={busy}
                          className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          Log Sale to Hypertable
                        </button>
                      </form>
                    )}
                  </div>
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-slate-800 p-12 text-center text-xs text-slate-400">
                  Loading ECharts time-series forecast...
                </div>
              )}
            </section>
          </div>
        )}

        {/* TAB 2: Cash-Flow PO Optimizer & 1-Click Commit */}
        {activeTab === "optimizer" && poPlan && (
          <div className="space-y-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
            <div className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-800 pb-5">
              <div>
                <h2 className="text-base font-bold text-white">
                  Working-Capital Constrained Purchase Order Optimizer
                </h2>
                <p className="mt-1 max-w-2xl text-xs text-slate-400">
                  Spreads the budget over the suggested orders by <strong>urgency, ABC class and
                  margin</strong>, in whole supplier MOQ lots — then commits real supplier POs
                  atomically.
                </p>
              </div>
              <div className="flex flex-wrap items-end gap-4">
                <div className="w-64">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-400">Cash Budget Ceiling:</span>
                    <span className="font-mono text-base font-extrabold text-emerald-400">
                      {budgetM}M ₫
                    </span>
                  </div>
                  <input
                    type="range"
                    min={100}
                    max={2500}
                    step={50}
                    value={budgetM}
                    onChange={(e) => setBudgetM(Number(e.target.value))}
                    className="mt-2 w-full accent-emerald-500"
                  />
                </div>
                {canPlan && unanswered && (
                  <div className="max-w-xs space-y-2 text-[11px] text-amber-200" data-testid="commit-unanswered">
                    <p>
                      The last order got no answer and may have gone through. Sending it again will not order twice.
                    </p>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        data-testid="btn-resend-po"
                        disabled={busy}
                        onClick={handleCommitPO}
                        className="rounded-xl bg-amber-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-amber-500 disabled:opacity-50"
                      >
                        Send It Again
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setUnanswered(null);
                          setActiveTab("orders");
                        }}
                        className="rounded-xl border border-slate-700 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                      >
                        Drop It &amp; Check Orders
                      </button>
                    </div>
                  </div>
                )}
                {canPlan && !unanswered && poPlan.approved_orders.length > 0 && (
                  <button
                    type="button"
                    data-testid="btn-commit-po"
                    // Not while the plan on screen is still the one for the previous budget
                    disabled={busy || poPlan.cash_budget_vnd !== budgetM * 1_000_000}
                    onClick={handleCommitPO}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-bold text-white shadow-lg transition hover:bg-emerald-500 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" />
                    Commit Optimized POs ({poPlan.approved_orders.length} SKUs)
                  </button>
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
                <div className="text-[11px] text-slate-400">Allocated PO Spend</div>
                <div className="mt-1 text-xl font-extrabold text-white">
                  {fmtVND(poPlan.allocated_spend_vnd)}
                </div>
                <div className="text-[10px] text-emerald-400">
                  {poPlan.budget_utilization_pct}% budget utilized
                </div>
              </div>
              <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3.5">
                <div className="text-[11px] text-emerald-300">Gross Margin Protected</div>
                <div className="mt-1 text-xl font-extrabold text-emerald-400">
                  {fmtVND(poPlan.total_gross_margin_protected_vnd)}
                </div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
                <div className="text-[11px] text-slate-400">Recommended SKUs</div>
                <div className="mt-1 text-xl font-extrabold text-sky-300">
                  {poPlan.approved_orders.length}
                </div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
                <div className="text-[11px] text-slate-400">Deferred (Over Budget)</div>
                <div className="mt-1 text-xl font-extrabold text-amber-300">
                  {poPlan.deferred_skus.length}
                </div>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
                  <tr>
                    <th className="py-2.5 pr-3">SKU</th>
                    <th className="py-2.5 pr-3">Supplier</th>
                    <th className="py-2.5 pr-3">Class</th>
                    <th className="py-2.5 pr-3">Allocated Qty</th>
                    <th className="py-2.5 pr-3">PO Spend</th>
                    <th className="py-2.5 pr-3">Margin Protected</th>
                    <th className="py-2.5">ROI</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {poPlan.approved_orders.map((o) => (
                    <tr key={o.sku_code}>
                      <td className="py-3 pr-3">
                        <div className="font-mono font-bold text-emerald-300">{o.sku_code}</div>
                        <div className="text-[11px] text-slate-400">{o.name}</div>
                      </td>
                      <td className="py-3 pr-3 text-slate-300">{o.supplier_name}</td>
                      <td className="py-3 pr-3 font-mono font-bold">{o.abc_xyz}</td>
                      <td className="py-3 pr-3 font-mono">
                        <strong>{o.allocated_qty}</strong> / {o.desired_qty}{" "}
                        <span className="text-[10px] text-slate-500">({o.allocation_type})</span>
                      </td>
                      <td className="py-3 pr-3 font-mono text-slate-200">
                        {fmtVND(o.po_spend_vnd)}
                      </td>
                      <td className="py-3 pr-3 font-mono font-bold text-emerald-400">
                        +{fmtVND(o.gross_margin_protected_vnd)}
                      </td>
                      <td className="py-3 font-mono text-sky-300">{o.roi_multiple}x</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* TAB 3: Persisted Row-Locked PO Pipeline & Warehouse Receipt */}
        {activeTab === "orders" && (
          <div className="space-y-4">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
              <h2 className="text-sm font-bold text-white">
                Persisted Purchase Order Pipeline (Row-Locked Approval &amp; Goods Receipt)
              </h2>
              <p className="mt-1 text-xs text-slate-400">
                Lifecycle: <strong>SUBMITTED</strong> → <strong>APPROVED</strong> (CFO/Supply
                Admin) → <strong>RECEIVED</strong> (Planner transfers on-order qty into on-hand
                stock atomically via <code>SELECT ... FOR UPDATE</code>).
              </p>

              <div data-testid="po-pipeline-list" className="mt-4 space-y-3">
                {purchaseOrders.map((po) => (
                  <div
                    key={po.id}
                    data-testid={`po-card-${po.po_code}`}
                    className="rounded-xl border border-slate-800 bg-slate-950/70 p-4"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-sm font-bold text-emerald-300">
                            {po.po_code}
                          </span>
                          <span
                            data-testid={`po-status-${po.po_code}`}
                            className={`rounded border px-2 py-0.5 text-[10px] font-bold ${poStatusBadgeClass(
                              po.status
                            )}`}
                          >
                            {po.status}
                          </span>
                          <span className="text-xs font-semibold text-white">
                            {po.supplier_name}
                          </span>
                        </div>
                        <div className="mt-1 text-[11px] text-slate-400">
                          {po.total_units} units • <strong>{fmtVND(po.total_cost_vnd)}</strong> •
                          Created by {po.created_by}
                          {po.approved_by ? ` • Approved by ${po.approved_by}` : ""}
                        </div>
                        {po.status === "APPROVED" && (
                          <form
                            // A new date from the server replaces what the field holds
                            key={po.expected_arrival_date}
                            onSubmit={(e) => handleSetArrival(e, po.id)}
                            className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-300"
                          >
                            <span data-testid={`po-arrival-${po.po_code}`}>
                              Expected <strong>{po.expected_arrival_date ?? "(no date)"}</strong>
                              {po.expected_arrival_date &&
                                overview &&
                                po.expected_arrival_date < overview.business_date && (
                                  <strong className="ml-1 text-rose-300">OVERDUE</strong>
                                )}
                            </span>
                            {canPlan && (
                              <>
                                <input
                                  type="date"
                                  name="date"
                                  required
                                  aria-label={`New arrival date of ${po.po_code}`}
                                  data-testid={`input-arrival-${po.po_code}`}
                                  min={overview?.business_date}
                                  defaultValue={po.expected_arrival_date ?? ""}
                                  className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white [color-scheme:dark]"
                                />
                                <button
                                  type="submit"
                                  data-testid={`btn-arrival-${po.po_code}`}
                                  disabled={busy}
                                  className="rounded-lg border border-slate-700 px-2 py-1 font-semibold hover:bg-slate-800 disabled:opacity-50"
                                >
                                  Change Date
                                </button>
                              </>
                            )}
                          </form>
                        )}
                        {po.notes && (
                          <div className="mt-1 text-[11px] text-slate-500">{po.notes}</div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        {po.status === "SUBMITTED" && isAdmin && (
                          <button
                            type="button"
                            data-testid={`btn-approve-${po.po_code}`}
                            disabled={busy}
                            onClick={() => handleApprovePO(po.id)}
                            className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-sky-500 disabled:opacity-50"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Approve PO
                          </button>
                        )}
                        {po.status === "APPROVED" && canPlan && (
                          <button
                            type="button"
                            data-testid={`btn-receive-${po.po_code}`}
                            disabled={busy}
                            onClick={() => handleReceivePO(po.id)}
                            className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
                          >
                            <PackageCheck className="h-3.5 w-3.5" />
                            Receive Goods (+On-Hand)
                          </button>
                        )}
                        {(po.status === "SUBMITTED" || po.status === "APPROVED") && isAdmin && (
                          <button
                            type="button"
                            data-testid={`btn-cancel-${po.po_code}`}
                            disabled={busy}
                            onClick={() => handleCancelPO(po.id)}
                            className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            Cancel
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-800 pt-2.5 text-[11px]">
                      {po.items.map((it) => (
                        <span
                          key={it.id}
                          className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 text-slate-300"
                        >
                          <strong className="font-mono text-emerald-300">{it.sku_code}</strong> ×{" "}
                          {it.ordered_qty} ({fmtVND(it.subtotal_vnd)})
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: What-If Supply Shock Simulator & Governance Audit Trail */}
        {activeTab === "simulator" && (
          <div className="space-y-5">
            <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
              <div>
                <h2 className="flex items-center gap-2 text-base font-bold text-white">
                  <Zap className="h-5 w-5 text-amber-400" />
                  What-If Supplier Lead-Time &amp; Demand Shock Simulator
                </h2>
                <p className="mt-1 text-xs text-slate-400">
                  Stress-test port delays and peak-season demand surges to measure incremental
                  Safety Stock and CFO Working-Capital Shock before stockouts happen.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-400">Lead-Time Multiplier</span>
                    <span className="font-mono font-bold text-amber-300">{leadMult.toFixed(1)}x</span>
                  </div>
                  <input
                    type="range"
                    min={1.0}
                    max={2.5}
                    step={0.1}
                    value={leadMult}
                    onChange={(e) => setLeadMult(Number(e.target.value))}
                    className="mt-2 w-full accent-amber-500"
                  />
                </div>
                <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-400">Demand Surge Multiplier</span>
                    <span className="font-mono font-bold text-rose-300">{demandMult.toFixed(1)}x</span>
                  </div>
                  <input
                    type="range"
                    min={1.0}
                    max={2.5}
                    step={0.1}
                    value={demandMult}
                    onChange={(e) => setDemandMult(Number(e.target.value))}
                    className="mt-2 w-full accent-rose-500"
                  />
                </div>
                <div className="flex items-center">
                  <button
                    type="button"
                    data-testid="btn-run-shock"
                    disabled={busy}
                    onClick={handleRunShock}
                    className="w-full rounded-xl bg-gradient-to-r from-amber-500 to-rose-500 px-4 py-3 text-xs font-bold text-slate-950 shadow-lg hover:opacity-90 disabled:opacity-50"
                  >
                    Run Supply Shock Stress Test
                  </button>
                </div>
              </div>

              {shockResult && (
                <div data-testid="shock-result-panel" className="space-y-4">
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <div className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-3.5">
                      <div className="text-[11px] text-rose-300">Shocked Stockout Imminent</div>
                      <div className="mt-1 text-2xl font-extrabold text-rose-400">
                        {shockResult.impact.shocked_stockout_imminent} SKUs
                      </div>
                      <div className="text-[10px] text-rose-200">
                        {plus(shockResult.impact.delta_stockout_imminent)}
                        {shockResult.impact.delta_stockout_imminent} vs baseline
                      </div>
                    </div>
                    <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3.5">
                      <div className="text-[11px] text-amber-300">Additional Safety Stock</div>
                      <div className="mt-1 text-2xl font-extrabold text-amber-300">
                        {plus(shockResult.impact.delta_safety_stock_units)}
                        {shockResult.impact.delta_safety_stock_units} u
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
                      <div className="text-[11px] text-slate-400">Working-Capital Cash Shock</div>
                      <div
                        data-testid="shock-cash-delta"
                        className="mt-1 text-xl font-extrabold text-white"
                      >
                        {plus(shockResult.impact.delta_cash_shock_vnd)}
                        {fmtVND(shockResult.impact.delta_cash_shock_vnd)}
                      </div>
                    </div>
                    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5">
                      <div className="text-[11px] text-slate-400">Affected SKUs</div>
                      <div className="mt-1 text-2xl font-extrabold text-sky-300">
                        {shockResult.affected_skus.length}
                      </div>
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    {shockResult.affected_skus.slice(0, 8).map((s) => (
                      <div
                        key={s.sku_code}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2 text-xs"
                      >
                        <div>
                          <span className="font-mono font-bold text-emerald-300">{s.sku_code}</span>{" "}
                          <span className="text-slate-200">{s.name}</span>
                        </div>
                        <div className="flex items-center gap-3 font-mono text-[11px]">
                          <span className="text-slate-400">
                            {s.baseline_risk} → <strong className="text-rose-300">{s.shocked_risk}</strong>
                          </span>
                          <span className="text-amber-300">{plus(s.delta_safety_stock)}{s.delta_safety_stock} SS</span>
                          <span className="text-white">{plus(s.delta_po_cost_vnd)}{fmtVND(s.delta_po_cost_vnd)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Governance Audit Trail (Supply Admin Only) */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
              <h3 className="text-sm font-bold text-white">Governance Audit Trail</h3>
              {!isAdmin ? (
                <p className="mt-2 text-xs text-slate-400">
                  Governance audit logs require SUPPLY_ADMIN privileges.
                </p>
              ) : (
                <div data-testid="audit-log-list" className="mt-3 space-y-2">
                  {auditLogs.slice(0, 25).map((log) => (
                    <div
                      key={log.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2.5 text-xs"
                    >
                      <div>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-300">
                          {log.action}
                        </span>
                        <span className="ml-2 text-slate-200">{log.summary}</span>
                      </div>
                      <span className="text-[10px] text-slate-500">
                        {log.actor_email} ({log.actor_role}) •{" "}
                        {new Date(log.created_at).toLocaleString()}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
