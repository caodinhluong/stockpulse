export interface SkuMetric {
  id: number;
  sku_code: string;
  name: string;
  category: string;
  supplier_name: string;
  unit_cost_vnd: number;
  unit_price_vnd: number;
  unit_margin_vnd: number;
  margin_pct: number;
  on_hand_qty: number;
  on_order_qty: number;
  moq: number;
  lead_time_days: number;
  lead_time_std_days: number;
  abc_class: "A" | "B" | "C";
  xyz_class: "X" | "Y" | "Z";
  abc_xyz: string;
  revenue_180d_vnd: number;
  units_30d: number;
  avg_daily_demand: number;
  effective_daily_demand: number;
  demand_cv: number;
  safety_stock: number;
  reorder_point: number;
  days_of_supply: number;
  projected_stockout_date: string | null;
  suggested_order_qty: number;
  suggested_po_cost_vnd: number;
  inventory_value_vnd: number;
  risk_status: "STOCKOUT_IMMINENT" | "REORDER_NOW" | "DEAD_STOCK_TRAP" | "HEALTHY";
}

export interface OverviewResponse {
  summary: {
    total_skus: number;
    stockout_imminent_count: number;
    reorder_now_count: number;
    dead_stock_count: number;
    total_inventory_value_vnd: number;
    dead_stock_value_vnd: number;
    total_suggested_po_vnd: number;
  };
  abc_xyz_matrix: Record<string, number>;
  skus: SkuMetric[];
}

export interface ForecastResponse {
  sku: SkuMetric;
  history: Array<{ date: string; units_sold: number }>;
  forecast: {
    model: string;
    horizon_days: number;
    backtest_days: number;
    wape_pct: number;
    mae_units: number;
    zero_demand_ratio: number;
    total_forecast_units: number;
    avg_daily_forecast: number;
    points: Array<{ date: string; p10: number; p50: number; p90: number }>;
  };
  inventory_projection: Array<{ date: string; projected_on_hand: number }>;
}

export interface PoOptimizeResponse {
  cash_budget_vnd: number;
  allocated_spend_vnd: number;
  remaining_cash_vnd: number;
  budget_utilization_pct: number;
  total_gross_margin_protected_vnd: number;
  approved_orders: Array<{
    sku_id: number;
    sku_code: string;
    name: string;
    supplier_name: string;
    abc_xyz: string;
    risk_status: string;
    desired_qty: number;
    allocated_qty: number;
    allocation_type: string;
    unit_cost_vnd: number;
    po_spend_vnd: number;
    gross_margin_protected_vnd: number;
    roi_multiple: number;
    priority_score: number;
  }>;
  deferred_skus: Array<{
    sku_code: string;
    name: string;
    abc_xyz: string;
    risk_status: string;
    desired_qty: number;
    required_vnd: number;
    reason: string;
  }>;
}

const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8086";

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const fetchOverview = (cell?: string | null) =>
  apiFetch<OverviewResponse>(
    cell ? `/v1/overview?abc_xyz=${encodeURIComponent(cell)}` : "/v1/overview"
  );

export const fetchSkuForecast = (skuId: number, horizon = 30) =>
  apiFetch<ForecastResponse>(`/v1/skus/${skuId}/forecast?horizon=${horizon}`);

export const optimizePO = (cashBudgetVnd: number) =>
  apiFetch<PoOptimizeResponse>("/v1/po/optimize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cash_budget_vnd: cashBudgetVnd }),
  });

export function fmtVND(v: number): string {
  if (v >= 1_000_000_000) return `${(v / 1_000_000_000).toFixed(2)}B ₫`;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M ₫`;
  return `${v.toLocaleString("en-US")} ₫`;
}
