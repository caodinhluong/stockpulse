import { describe, expect, it } from "vitest";
import {
  canApproveOrAdmin,
  canPlanOrReceive,
  fmtVND,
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
});
