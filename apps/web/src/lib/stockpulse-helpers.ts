export type SupplyRole = "VIEWER" | "PLANNER" | "SUPPLY_ADMIN";

const ROLE_RANK: Record<SupplyRole, number> = {
  VIEWER: 0,
  PLANNER: 1,
  SUPPLY_ADMIN: 2,
};

export function roleAtLeast(role: SupplyRole | null | undefined, required: SupplyRole): boolean {
  if (!role) return false;
  return ROLE_RANK[role] >= ROLE_RANK[required];
}

export function canPlanOrReceive(role: SupplyRole | null | undefined): boolean {
  return roleAtLeast(role, "PLANNER");
}

export function canApproveOrAdmin(role: SupplyRole | null | undefined): boolean {
  return roleAtLeast(role, "SUPPLY_ADMIN");
}

export function fmtVND(v: number): string {
  const abs = Math.abs(v || 0);
  const sign = v < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}${(abs / 1_000_000_000).toFixed(2)}B ₫`;
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(1)}M ₫`;
  return `${sign}${Math.round(abs).toLocaleString("en-US")} ₫`;
}

export function plus(v: number): string {
  return v > 0 ? "+" : "";
}

export function backtestText(fc: {
  backtest_days: number;
  backtest_forecast_units: number | null;
  backtest_actual_units: number | null;
  mae_units: number | null;
  wape_pct: number | null;
}): string {
  if (!fc.backtest_days) return "Backtest: not enough history yet (5 weeks)";
  const wape = fc.wape_pct === null ? "" : ` • WAPE: ${fc.wape_pct}%`;
  return (
    `Backtest, last ${fc.backtest_days} days: forecast ${fc.backtest_forecast_units}, ` +
    `sold ${fc.backtest_actual_units} • MAE: ${fc.mae_units} u/day${wape}`
  );
}

/** What is known about the units on order, or null if there are none. */
export function deliveryNote(sku: {
  on_order_qty: number;
  overdue_qty: number;
  arrivals: Array<{ date: string; days_ahead: number; units: number }>;
  days_until_empty: number;
}): { text: string; bad: boolean } | null {
  if (sku.overdue_qty > 0) {
    return { text: `${sku.overdue_qty} units are overdue. Enter a new arrival date on the order.`, bad: true };
  }
  const next = sku.arrivals[0];
  if (next) {
    const late = next.days_ahead > 0 && next.days_ahead >= sku.days_until_empty;
    return {
      text: `Next delivery ${next.date} (+${next.units})${late ? ", after the shelf is empty" : ""}`,
      bad: late,
    };
  }
  return sku.on_order_qty > 0 ? { text: "On order, no arrival date before approval", bad: false } : null;
}

/** The lines of an order with units still to come, as a delivery of all of them. */
export function stillToCome(
  items: Array<{ sku_id: number; sku_code: string; ordered_qty: number; received_qty: number }>
): Array<{ sku_id: number; sku_code: string; received_qty: number; already_received_qty: number }> {
  return items
    .filter((it) => it.received_qty < it.ordered_qty)
    .map((it) => ({
      sku_id: it.sku_id,
      sku_code: it.sku_code,
      received_qty: it.ordered_qty - it.received_qty,
      already_received_qty: it.received_qty,
    }));
}

/** The current month, the ones after it, and the last three before it. Months come newest first. */
export function budgetMonths<M extends { month: string }>(budgets: { current_month: string; months: M[] }): M[] {
  const from = budgets.months.filter((m) => m.month >= budgets.current_month).reverse();
  return [...from, ...budgets.months.filter((m) => m.month < budgets.current_month).slice(0, 3)];
}

export function budgetText(m: {
  limit_vnd: number | null;
  approved_vnd: number;
  remaining_vnd: number | null;
}): string {
  if (m.limit_vnd === null || m.remaining_vnd === null) return `${fmtVND(m.approved_vnd)} approved, no limit set`;
  const rest =
    m.remaining_vnd < 0 ? `${fmtVND(-m.remaining_vnd)} over the limit` : `${fmtVND(m.remaining_vnd)} left`;
  return `${fmtVND(m.approved_vnd)} approved of ${fmtVND(m.limit_vnd)}, ${rest}`;
}

export function movementText(type: string): string {
  const known: Record<string, string> = {
    OPENING_BALANCE: "Opening balance",
    PO_COMMITTED: "Ordered",
    PO_RECEIVED: "Received",
    PO_REJECTED: "Order rejected",
    PO_CANCELLED: "Order cancelled",
    SALE_DEDUCTION: "Sold",
    SALE_CORRECTION: "Sale corrected",
    STOCK_COUNT: "Counted",
  };
  return known[type] ?? type;
}

/** FastAPI sends a sentence for its own errors and a list for rejected fields. */
export function errorText(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return "The request was rejected.";
  return detail
    .map((d: { loc?: unknown[]; msg?: string }) => {
      const field = d.loc?.filter((part) => part !== "body").join(".");
      const message = (d.msg ?? "is not valid").replace(/^Value error, /, "");
      return field ? `${field}: ${message}` : message;
    })
    .join("; ");
}

export interface SseMessage {
  event: string;
  data: string;
}

/** Splits received text into complete messages and the unfinished rest. Comments (pings) are dropped. */
export function parseSse(text: string): { messages: SseMessage[]; rest: string } {
  const blocks = text.split("\n\n");
  const rest = blocks.pop() ?? "";
  const messages: SseMessage[] = [];
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event: ")) event = line.slice(7);
      else if (line.startsWith("data: ")) data.push(line.slice(6));
    }
    if (data.length > 0) messages.push({ event, data: data.join("\n") });
  }
  return { messages, rest };
}

/** crypto.randomUUID only exists on https and localhost. */
export function newKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function riskBadgeClass(status: string): string {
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

export function poStatusBadgeClass(status: string): string {
  switch (status) {
    case "SUBMITTED":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    case "APPROVED":
      return "border-sky-500/40 bg-sky-500/15 text-sky-300";
    case "PARTIALLY_RECEIVED":
      return "border-teal-500/40 bg-teal-500/15 text-teal-200";
    case "CLOSED_SHORT":
      return "border-violet-500/40 bg-violet-500/15 text-violet-300";
    case "RECEIVED":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    default:
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  }
}
