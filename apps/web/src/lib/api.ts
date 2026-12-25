import { fmtVND, type SupplyRole } from "./stockpulse-helpers";

export interface AuthUser {
  id: number;
  email: string;
  fullName: string;
  role: SupplyRole;
}

export interface AuthSession {
  token: string;
  user: AuthUser;
}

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

export interface PurchaseOrderItemDTO {
  id: number;
  sku_id: number;
  sku_code: string;
  sku_name: string;
  ordered_qty: number;
  unit_cost_vnd: number;
  subtotal_vnd: number;
}

export interface PurchaseOrderDTO {
  id: number;
  po_code: string;
  supplier_name: string;
  status: "SUBMITTED" | "APPROVED" | "RECEIVED" | "CANCELLED";
  total_units: number;
  total_cost_vnd: number;
  notes: string;
  created_by: string;
  approved_by: string | null;
  created_at: string;
  approved_at: string | null;
  received_at: string | null;
  cancelled_at: string | null;
  items: PurchaseOrderItemDTO[];
}

export interface ShockSimulationResponse {
  scenario: {
    lead_time_multiplier: number;
    demand_multiplier: number;
    cash_budget_vnd: number;
  };
  impact: {
    baseline_stockout_imminent: number;
    shocked_stockout_imminent: number;
    delta_stockout_imminent: number;
    baseline_safety_stock_units: number;
    shocked_safety_stock_units: number;
    delta_safety_stock_units: number;
    baseline_po_need_vnd: number;
    shocked_po_need_vnd: number;
    delta_cash_shock_vnd: number;
    shocked_deferred_count: number;
  };
  affected_skus: Array<{
    sku_id: number;
    sku_code: string;
    name: string;
    abc_xyz: string;
    baseline_risk: string;
    shocked_risk: string;
    baseline_dos: number;
    shocked_dos: number;
    delta_safety_stock: number;
    delta_po_cost_vnd: number;
  }>;
}

export interface AuditLogDTO {
  id: number;
  actor_email: string;
  actor_role: string;
  action: string;
  entity_id: string;
  summary: string;
  created_at: string;
}

const API_BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8086";
const SESSION_KEY = "stockpulse_v2_session";

export function getStoredSession(): AuthSession | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as AuthSession;
    if (parsed?.token && parsed?.user?.email && parsed?.user?.role) return parsed;
    return null;
  } catch {
    return null;
  }
}

export function saveSession(session: AuthSession): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(SESSION_KEY, JSON.stringify(session));
}

export function clearSession(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(SESSION_KEY);
}

export function buildSseUrl(token: string): string {
  return `${API_BASE}/v1/events/stream?token=${encodeURIComponent(token)}`;
}

async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  opts: { auth?: boolean } = { auth: true }
): Promise<T> {
  const headers = new Headers(init.headers ?? {});
  if (opts.auth !== false) {
    const session = getStoredSession();
    if (session?.token) {
      headers.set("Authorization", `Bearer ${session.token}`);
    }
  }
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    if (res.status === 401 && opts.auth !== false) clearSession();
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) msg = data.detail;
      else if (data?.error) msg = data.error;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export async function loginWithPassword(email: string, password: string): Promise<AuthSession> {
  const data = await apiFetch<AuthSession>(
    "/v1/auth/login",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    },
    { auth: false }
  );
  saveSession(data);
  return data;
}

export const fetchMe = () => apiFetch<AuthUser>("/v1/auth/me");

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

export async function fetchPurchaseOrders(): Promise<PurchaseOrderDTO[]> {
  const data = await apiFetch<{ purchase_orders: PurchaseOrderDTO[] }>("/v1/po");
  return data.purchase_orders;
}

export const commitOptimizedPO = (cashBudgetVnd: number, notes = "") =>
  apiFetch<{ created_count: number; purchase_orders: PurchaseOrderDTO[] }>("/v1/po/commit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cash_budget_vnd: cashBudgetVnd, notes }),
  });

export const approvePO = (poId: number) =>
  apiFetch<{ po_id: number; po_code: string; status: string }>(`/v1/po/${poId}/approve`, {
    method: "POST",
  });

export const receivePO = (poId: number) =>
  apiFetch<{ po_id: number; po_code: string; status: string; received_units: number }>(
    `/v1/po/${poId}/receive`,
    { method: "POST" }
  );

export const cancelPO = (poId: number) =>
  apiFetch<{ po_id: number; po_code: string; status: string }>(`/v1/po/${poId}/cancel`, {
    method: "POST",
  });

export const ingestSale = (payload: {
  sku_id: number;
  sale_date: string;
  units_sold: number;
  deduct_on_hand: boolean;
}) =>
  apiFetch<{ status: string }>("/v1/sales/ingest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

export const simulateShock = (payload: {
  lead_time_multiplier: number;
  demand_multiplier: number;
  cash_budget_vnd: number;
}) =>
  apiFetch<ShockSimulationResponse>("/v1/simulate/shock", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

export async function fetchAuditLogs(): Promise<AuditLogDTO[]> {
  const data = await apiFetch<{ logs: AuditLogDTO[] }>("/v1/audit-logs");
  return data.logs;
}

export async function downloadCsv(path: string, filename: string): Promise<string> {
  const session = getStoredSession();
  const headers = new Headers();
  if (session?.token) headers.set("Authorization", `Bearer ${session.token}`);
  const res = await fetch(`${API_BASE}${path}`, { headers });
  if (!res.ok) throw new Error(`CSV export failed (HTTP ${res.status})`);
  const text = await res.text();
  if (typeof window !== "undefined") {
    const blob = new Blob([text], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }
  return text;
}

export { fmtVND };
