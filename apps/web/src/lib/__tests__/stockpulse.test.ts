import { describe, expect, it } from "vitest";
import {
  canApproveOrAdmin,
  canPlanOrReceive,
  errorText,
  fmtVND,
  newKey,
  parseSse,
  poStatusBadgeClass,
  riskBadgeClass,
  roleAtLeast,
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

  it("makes a new key every time", () => {
    expect(newKey()).toMatch(/^[0-9a-f]{32}$/);
    expect(newKey()).not.toBe(newKey());
  });
});
