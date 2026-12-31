import { errorText, fmtVND, newKey, parseSse, type SseMessage, type SupplyRole } from "./stockpulse-helpers";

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
  /** Like days_of_supply, but counting the deliveries that come before the shelf is empty. */
  days_until_empty: number;
  arrivals: Array<{ date: string; days_ahead: number; units: number }>;
  /** Units of approved orders whose arrival date has passed; they count for nothing until it is changed. */
  overdue_qty: number;
  projected_stockout_date: string | null;
  suggested_order_qty: number;
  suggested_po_cost_vnd: number;
  inventory_value_vnd: number;
  risk_status: "STOCKOUT_IMMINENT" | "REORDER_NOW" | "DEAD_STOCK_TRAP" | "HEALTHY";
}

export interface OverviewResponse {
  /** The day it is at the warehouse, which can differ from the browser's. */
  business_date: string;
  summary: {
    sales_as_of: string;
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
  /** units_sold is null on the last days if their sales are not in yet. */
  history: Array<{ date: string; units_sold: number | null }>;
  forecast: {
    model: string;
    horizon_days: number;
    /** 0 if the history is too short; the figures below are then null. */
    backtest_days: number;
    backtest_forecast_units: number | null;
    backtest_actual_units: number | null;
    /** Also null when nothing was sold, and for SKUs that rarely sell. */
    wape_pct: number | null;
    mae_units: number | null;
    zero_demand_ratio: number;
    total_forecast_units: number;
    avg_daily_forecast: number;
    /** Starts today, or tomorrow if today's sales are in. No range with less than 4 weeks of history. */
    points: Array<{ date: string; p10: number | null; expected: number; p90: number | null }>;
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
    on_order_qty: number;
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
  received_qty: number;
  unit_cost_vnd: number;
  subtotal_vnd: number;
}

export interface PurchaseOrderDTO {
  id: number;
  po_code: string;
  supplier_name: string;
  status:
    | "SUBMITTED"
    | "APPROVED"
    | "PARTIALLY_RECEIVED"
    | "RECEIVED"
    | "REJECTED"
    | "CANCELLED"
    /** Part of it arrived, and the rest was cancelled. */
    | "CLOSED_SHORT";
  total_units: number;
  received_units: number;
  total_cost_vnd: number;
  notes: string;
  created_by: string;
  approved_by: string | null;
  created_at: string;
  approved_at: string | null;
  expected_arrival_date: string | null;
  /** The latest delivery. */
  received_at: string | null;
  /** When it was rejected, cancelled or closed short, by whom and why. */
  cancelled_at: string | null;
  closed_by: string | null;
  close_reason: string;
  items: PurchaseOrderItemDTO[];
}

export interface BudgetsResponse {
  current_month: string;
  awaiting_approval_vnd: number;
  /** Newest first. limit_vnd and remaining_vnd are null in a month without a limit. */
  months: Array<{
    month: string;
    limit_vnd: number | null;
    approved_vnd: number;
    remaining_vnd: number | null;
  }>;
}

export interface MovementDTO {
  id: number;
  movement_type: string;
  delta_on_hand: number;
  delta_on_order: number;
  on_hand_after: number;
  on_order_after: number;
  po_code: string | null;
  actor_email: string;
  notes: string;
  created_at: string;
}

export interface StockCheckResponse {
  skus_checked: number;
  differences: Array<{ sku_code: string }>;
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

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
  }
}

let sessionExpired = () => {};
/** Called when the server no longer accepts the session, so that the app can show the sign-in screen. */
export function onSessionExpired(callback: () => void): void {
  sessionExpired = callback;
}
function expireSession(): void {
  clearSession();
  sessionExpired();
}

/**
 * Live updates. Read with fetch because EventSource cannot send a header, and a token in the
 * address ends up in logs and history. Reconnects until the signal is aborted.
 */
export async function streamEvents(
  signal: AbortSignal,
  onState: (state: "CONNECTING" | "LIVE" | "OFFLINE") => void,
  onEvent: (event: SseMessage) => void
): Promise<void> {
  while (!signal.aborted) {
    onState("CONNECTING");
    try {
      const token = getStoredSession()?.token ?? "";
      const res = await fetch(`${API_BASE}/v1/events/stream`, {
        headers: { Authorization: `Bearer ${token}` },
        signal,
      });
      if (res.status === 401) return expireSession();
      if (res.ok && res.body) {
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          const parsed = parseSse(buffer + value);
          buffer = parsed.rest;
          for (const message of parsed.messages) {
            if (message.event === "connected") onState("LIVE");
            onEvent(message);
          }
        }
      }
    } catch {
      // Network failure or abort; the loop decides which.
    }
    if (signal.aborted) return;
    onState("OFFLINE");
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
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
    if (res.status === 401 && opts.auth !== false) expireSession();
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) msg = errorText(data.detail);
      else if (data?.error) msg = data.error;
    } catch {
      // ignore
    }
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}

const postJson = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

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

export const fetchHealth = () =>
  apiFetch<{ demo_mode: boolean; business_date: string }>("/health", {}, { auth: false });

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

export interface CommitAttempt {
  body: string;
  key: string;
}

/** An order for exactly the plan on screen. */
export const newCommit = (plan: PoOptimizeResponse, notes = ""): CommitAttempt => ({
  key: newKey(),
  body: JSON.stringify({
    cash_budget_vnd: plan.cash_budget_vnd,
    items: plan.approved_orders.map((o) => ({
      sku_id: o.sku_id,
      ordered_qty: o.allocated_qty,
      expected_on_order_qty: o.on_order_qty,
    })),
    notes,
  }),
});

/** Sending the same attempt again never orders twice: the server answers as it did the first time. */
export const sendCommit = ({ body, key }: CommitAttempt) =>
  apiFetch<{ created_count: number; purchase_orders: PurchaseOrderDTO[] }>("/v1/po/commit", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": key },
    body,
  });

export const approvePO = (poId: number) =>
  apiFetch<{ po_id: number; po_code: string; expected_arrival_date: string }>(`/v1/po/${poId}/approve`, {
    method: "POST",
  });

export const setExpectedArrival = (poId: number, date: string) =>
  apiFetch<{ po_code: string; expected_arrival_date: string }>(`/v1/po/${poId}/expected-arrival`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_arrival_date: date }),
  });

export const rejectPO = (poId: number, reason: string) =>
  apiFetch<{ po_code: string }>(`/v1/po/${poId}/reject`, postJson({ reason }));

/** already_received_qty is what the page showed, so that the same delivery cannot be recorded twice. */
export const receivePO = (
  poId: number,
  items: Array<{ sku_id: number; received_qty: number; already_received_qty: number }>
) =>
  apiFetch<{ po_code: string; received_units: number; open_units: number }>(
    `/v1/po/${poId}/receive`,
    postJson({ items })
  );

/** Cancels what is still to come. */
export const cancelPO = (poId: number, reason: string) =>
  apiFetch<{ po_code: string; status: PurchaseOrderDTO["status"]; released_units: number }>(
    `/v1/po/${poId}/cancel`,
    postJson({ reason })
  );

export const fetchBudgets = () => apiFetch<BudgetsResponse>("/v1/budgets");

export const setBudget = (month: string, limitVnd: number | null) =>
  apiFetch<{ month: string }>("/v1/budgets", postJson({ month, limit_vnd: limitVnd }));

export const fetchMovements = (skuId: number, beforeId?: number) =>
  apiFetch<{ movements: MovementDTO[]; next_before_id: number | null }>(
    `/v1/skus/${skuId}/movements?limit=10${beforeId ? `&before_id=${beforeId}` : ""}`
  );

export const countStock = (
  skuId: number,
  count: { counted_qty: number; on_hand_qty: number; reason: string }
) => apiFetch<{ sku_code: string; on_hand_qty: number; change: number }>(`/v1/skus/${skuId}/count`, postJson(count));

export const checkStock = () => apiFetch<StockCheckResponse>("/v1/stock/check");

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
