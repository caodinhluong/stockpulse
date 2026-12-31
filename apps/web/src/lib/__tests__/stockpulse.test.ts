import { describe, expect, it } from "vitest";
import {
  backtestText,
  budgetMonths,
  budgetText,
  canApproveOrAdmin,
  canPlanOrReceive,
  deliveryNote,
  errorText,
  fmtVND,
  movementText,
  newKey,
  parseSse,
  poStatusBadgeClass,
  riskBadgeClass,
  roleAtLeast,
  stillToCome,
} from "../stockpulse-helpers";

describe("StockPulse RBAC & Supply Chain UI Helpers", () => {
  it("enforces three-tier supply chain RBAC hierarchy", () => {
    expect(roleAtLeast("SUPPLY_ADMIN", "VIEWER")).toBe(true);
    expect(roleAtLeast("SUPPLY_ADMIN", "PLANNER")).toBe(true);
    expect(roleAtLeast("SUPPLY_ADMIN", "SUPPLY_ADMIN")).toBe(true);

    expect(canPlanOrReceive("VIEWER")).toBe(false);
    expect(canPlanOrReceive("PLANNER")).toBe(true);
    expect(canPlanOrReceive("SUPPLY_ADMIN")).toBe(true);

    expect(canApproveOrAdmin("VIEWER")).toBe(false);
    expect(canApproveOrAdmin("PLANNER")).toBe(false);
    expect(canApproveOrAdmin("SUPPLY_ADMIN")).toBe(true);
    expect(roleAtLeast(null, "VIEWER")).toBe(false);
  });

  it("formats VND currency across billions, millions, and signed deltas", () => {
    expect(fmtVND(1_450_000_000)).toBe("1.45B ₫");
    expect(fmtVND(420_000_000)).toBe("420.0M ₫");
    expect(fmtVND(450_000)).toBe("450,000 ₫");
    expect(fmtVND(-12_500_000)).toBe("-12.5M ₫");
  });

  it("maps risk and PO lifecycle status badges cleanly", () => {
    expect(riskBadgeClass("STOCKOUT_IMMINENT")).toContain("rose");
    expect(riskBadgeClass("REORDER_NOW")).toContain("amber");
    expect(riskBadgeClass("DEAD_STOCK_TRAP")).toContain("violet");
    expect(riskBadgeClass("HEALTHY")).toContain("emerald");

    expect(poStatusBadgeClass("SUBMITTED")).toContain("amber");
    expect(poStatusBadgeClass("APPROVED")).toContain("sky");
    expect(poStatusBadgeClass("RECEIVED")).toContain("emerald");
    expect(poStatusBadgeClass("CANCELLED")).toContain("rose");
  });

  it("reads live events however the network splits them", () => {
    const text =
      'event: connected\ndata: {"a":1}\n\n: ping\n\nevent: stockpulse_event\ndata: {"b":2}\n\n';
    for (let cut = 0; cut <= text.length; cut++) {
      const first = parseSse(text.slice(0, cut));
      const second = parseSse(first.rest + text.slice(cut));
      expect([...first.messages, ...second.messages]).toEqual([
        { event: "connected", data: '{"a":1}' },
        { event: "stockpulse_event", data: '{"b":2}' },
      ]);
      expect(second.rest).toBe("");
    }
  });

  it("turns server errors into one readable line", () => {
    expect(errorText("Not enough stock.")).toBe("Not enough stock.");
    expect(
      errorText([
        { loc: ["body", "sale_date"], msg: "Value error, must not be after today (2026-12-30)" },
        { loc: ["body"], msg: "Field required" },
      ])
    ).toBe("sale_date: must not be after today (2026-12-30); Field required");
    expect(errorText({})).toBe("The request was rejected.");
  });

  it("says how the backtest went, or that there was none", () => {
    const run = {
      backtest_days: 14,
      backtest_forecast_units: 454.2,
      backtest_actual_units: 485,
      mae_units: 3.45,
      wape_pct: 10,
    };
    expect(backtestText(run)).toBe(
      "Backtest, last 14 days: forecast 454.2, sold 485 • MAE: 3.45 u/day • WAPE: 10%"
    );
    expect(backtestText({ ...run, wape_pct: null })).not.toContain("WAPE");
    expect(backtestText({ ...run, backtest_days: 0 })).toContain("not enough history");
  });

  it("tells whether the next delivery comes in time", () => {
    const sku = { on_order_qty: 40, overdue_qty: 0, arrivals: [], days_until_empty: 6 };
    const at = (days_ahead: number) => [{ date: "2027-01-05", days_ahead, units: 40 }];
    expect(deliveryNote({ ...sku, on_order_qty: 0 })).toBeNull();
    expect(deliveryNote(sku)).toEqual({ text: "On order, no arrival date before approval", bad: false });
    expect(deliveryNote({ ...sku, arrivals: at(5) })).toEqual({ text: "Next delivery 2027-01-05 (+40)", bad: false });
    expect(deliveryNote({ ...sku, arrivals: at(6) })).toMatchObject({ bad: true });
    expect(deliveryNote({ ...sku, days_until_empty: 0, arrivals: at(0) })).toMatchObject({ bad: false });
    expect(deliveryNote({ ...sku, overdue_qty: 40 })?.text).toContain("40 units are overdue");
  });

  it("lists what is still to come of an order", () => {
    const line = (sku_id: number, ordered_qty: number, received_qty: number) => ({
      sku_id, sku_code: `S${sku_id}`, ordered_qty, received_qty,
    });
    expect(stillToCome([line(1, 40, 15), line(2, 10, 10), line(3, 5, 0)])).toEqual([
      { sku_id: 1, sku_code: "S1", received_qty: 25, already_received_qty: 15 },
      { sku_id: 3, sku_code: "S3", received_qty: 5, already_received_qty: 0 },
    ]);
  });

  it("describes a month's budget and a stock movement", () => {
    const month = { limit_vnd: 100_000_000, approved_vnd: 60_000_000, remaining_vnd: 40_000_000 };
    expect(budgetText(month)).toBe("60.0M ₫ approved of 100.0M ₫, 40.0M ₫ left");
    expect(budgetText({ ...month, remaining_vnd: -5_000_000 })).toContain("5.0M ₫ over the limit");
    expect(budgetText({ ...month, limit_vnd: 0, remaining_vnd: 0 })).toContain("of 0 ₫, 0 ₫ left");
    expect(budgetText({ limit_vnd: null, approved_vnd: 0, remaining_vnd: null })).toBe("0 ₫ approved, no limit set");
    const months = ["2027-03", "2027-01", "2026-12", "2026-11", "2026-10", "2026-09"].map((month) => ({ month }));
    expect(budgetMonths({ current_month: "2026-12", months }).map((m) => m.month)).toEqual([
      "2026-12", "2027-01", "2027-03", "2026-11", "2026-10", "2026-09",
    ]);
    expect(movementText("STOCK_COUNT")).toBe("Counted");
    expect(movementText("SOMETHING_NEW")).toBe("SOMETHING_NEW");
  });

  it("makes a new key every time", () => {
    expect(newKey()).toMatch(/^[0-9a-f]{32}$/);
    expect(newKey()).not.toBe(newKey());
  });
});
