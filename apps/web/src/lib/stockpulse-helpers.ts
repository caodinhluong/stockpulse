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
    case "RECEIVED":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    default:
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  }
}
