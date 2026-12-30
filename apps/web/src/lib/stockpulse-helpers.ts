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
    case "RECEIVED":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    default:
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  }
}
