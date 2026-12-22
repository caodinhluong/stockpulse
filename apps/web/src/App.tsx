import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Boxes,
  Calculator,
  PackageX,
  TrendingUp,
} from "lucide-react";
import ForecastChart from "./components/ForecastChart";
import {
  fetchOverview,
  fetchSkuForecast,
  fmtVND,
  optimizePO,
  type ForecastResponse,
  type OverviewResponse,
  type PoOptimizeResponse,
} from "./lib/api";

function riskBadge(status: string): string {
  switch (status) {
    case "STOCKOUT_IMMINENT":
      return "border-rose-500/50 bg-rose-500/15 text-rose-300";
    case "REORDER_NOW":
      return "border-amber-500/50 bg-amber-500/15 text-amber-300";
    case "DEAD_STOCK_TRAP":
      return "border-violet-500/50 bg-violet-500/15 text-violet-300";
    default:
      return "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
  }
}

export default function App() {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [cellFilter, setCellFilter] = useState<string | null>(null);
  const [selectedSkuId, setSelectedSkuId] = useState<number | null>(null);
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);

  const [budgetM, setBudgetM] = useState<number>(800); // Million VND
  const [poPlan, setPoPlan] = useState<PoOptimizeResponse | null>(null);
  const [activeTab, setActiveTab] = useState<"forecast" | "optimizer">("forecast");
  const [error, setError] = useState<string | null>(null);

  const loadOverview = useCallback(async (cell: string | null) => {
    const data = await fetchOverview(cell);
    setOverview(data);
    if (data.skus.length > 0) {
      setSelectedSkuId((prev) =>
        prev && data.skus.some((s) => s.id === prev) ? prev : data.skus[0].id
      );
    }
  }, []);

  useEffect(() => {
    loadOverview(cellFilter).catch((e) =>
      setError(e instanceof Error ? e.message : "Unable to load StockPulse API")
    );
  }, [cellFilter, loadOverview]);

  useEffect(() => {
    if (!selectedSkuId) return;
    fetchSkuForecast(selectedSkuId, 30)
      .then(setForecast)
      .catch((e) => setError(e instanceof Error ? e.message : "Forecast error"));
  }, [selectedSkuId]);

  useEffect(() => {
    optimizePO(budgetM * 1_000_000)
      .then(setPoPlan)
      .catch(() => {});
  }, [budgetM]);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-30 border-b border-slate-800 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-teal-600 shadow-lg shadow-emerald-500/20">
              <TrendingUp className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold text-white">StockPulse</h1>
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-emerald-300">
                  Polars + DuckDB + TimescaleDB
                </span>
              </div>
              <p className="text-xs text-slate-400">
                ABC-XYZ Inventory Intelligence • Holt-Winters / Croston-SBA Forecasting • Cash-Flow PO Optimizer
              </p>
            </div>
          </div>

          <div className="flex rounded-lg border border-slate-800 bg-slate-900 p-1 text-xs">
            <button
              onClick={() => setActiveTab("forecast")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 font-semibold transition ${
                activeTab === "forecast"
                  ? "bg-emerald-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              ABC-XYZ &amp; Demand Forecast
            </button>
            <button
              onClick={() => setActiveTab("optimizer")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 font-semibold transition ${
                activeTab === "optimizer"
                  ? "bg-emerald-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              <Calculator className="h-3.5 w-3.5" />
              Cash-Flow PO Optimizer
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-5 py-6">
        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
            {error}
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

        {activeTab === "forecast" && overview && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Left: ABC-XYZ 9-Cell Heat Matrix + SKU List */}
            <aside className="space-y-4 lg:col-span-5">
              <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="flex items-center justify-between">
                  <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                    ABC-XYZ 9-Cell Matrix (Click to Filter)
                  </h2>
                  {cellFilter && (
                    <button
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
                            {cell[0] === "A" ? "Top 80% Rev" : cell[0] === "B" ? "Mid 15%" : "Tail 5%"} •{" "}
                            {cell[1] === "X" ? "Stable" : cell[1] === "Y" ? "Seasonal" : "Erratic"}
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
                  return (
                    <button
                      key={sku.id}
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
                          className={`shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-bold ${riskBadge(
                            sku.risk_status
                          )}`}
                        >
                          {sku.risk_status.replace(/_/g, " ")}
                        </span>
                      </div>

                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                        <span>
                          On-hand <strong className="text-slate-200">{sku.on_hand_qty}</strong> • ROP{" "}
                          <strong className="text-amber-300">{sku.reorder_point}</strong>
                        </span>
                        <span>
                          Cover:{" "}
                          <strong
                            className={
                              sku.days_of_supply <= sku.lead_time_days
                                ? "text-rose-400"
                                : "text-slate-200"
                            }
                          >
                            {sku.days_of_supply >= 999 ? "∞" : `${sku.days_of_supply}d`}
                          </strong>{" "}
                          (LT {sku.lead_time_days}d)
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </aside>

            {/* Right: Apache ECharts Time-Series Forecast & ROP Analytics */}
            <section className="lg:col-span-7">
              {forecast ? (
                <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-bold text-emerald-400">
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
                      <div className="text-[10px] uppercase tracking-wider text-slate-400">
                        30-Day Forecast Demand
                      </div>
                      <div className="text-2xl font-extrabold text-indigo-300">
                        {forecast.forecast.total_forecast_units} units
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Suggested PO: <strong>{forecast.sku.suggested_order_qty}</strong> (
                        {fmtVND(forecast.sku.suggested_po_cost_vnd)})
                      </div>
                    </div>
                  </div>

                  <ForecastChart data={forecast} />
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-slate-800 p-12 text-center text-xs text-slate-400">
                  Loading ECharts time-series forecast...
                </div>
              )}
            </section>
          </div>
        )}

        {activeTab === "optimizer" && poPlan && (
          <div className="space-y-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
            <div className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-800 pb-5">
              <div>
                <h2 className="text-base font-bold text-white">
                  Working-Capital Constrained Purchase Order Optimizer
                </h2>
                <p className="mt-1 max-w-2xl text-xs text-slate-400">
                  Allocates limited CFO cash across urgent SKUs by maximizing{" "}
                  <strong>Gross Margin Protected per VND</strong> while respecting supplier MOQs.
                </p>
              </div>
              <div className="w-full sm:w-80">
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
                <div className="text-[11px] text-slate-400">Approved SKUs</div>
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
                    <th className="py-2.5 pr-3">Class</th>
                    <th className="py-2.5 pr-3">Risk</th>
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
                      <td className="py-3 pr-3 font-mono font-bold">{o.abc_xyz}</td>
                      <td className="py-3 pr-3">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${riskBadge(
                            o.risk_status
                          )}`}
                        >
                          {o.risk_status.replace(/_/g, " ")}
                        </span>
                      </td>
                      <td className="py-3 pr-3 font-mono">
                        <strong>{o.allocated_qty}</strong> / {o.desired_qty}{" "}
                        <span className="text-[10px] text-slate-500">({o.allocation_type})</span>
                      </td>
                      <td className="py-3 pr-3 font-mono text-slate-200">{fmtVND(o.po_spend_vnd)}</td>
                      <td className="py-3 pr-3 font-mono font-bold text-emerald-400">
                        +{fmtVND(o.gross_margin_protected_vnd)}
                      </td>
                      <td className="py-3 font-mono text-sky-300">{o.roi_multiple}x</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {poPlan.deferred_skus.length > 0 && (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 text-xs">
                <div className="font-bold text-amber-300">
                  Deferred Under Current Cash Cap ({poPlan.deferred_skus.length} SKUs)
                </div>
                <div className="mt-2 flex flex-wrap gap-2">
                  {poPlan.deferred_skus.map((d) => (
                    <span
                      key={d.sku_code}
                      className="rounded-lg border border-amber-500/30 bg-slate-950/70 px-2.5 py-1 text-[11px] text-slate-300"
                    >
                      {d.sku_code} ({d.abc_xyz}) — needs {fmtVND(d.required_vnd)}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
