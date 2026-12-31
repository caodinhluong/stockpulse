import { useState, type FormEvent } from "react";
import { CheckCircle2, PackageCheck, PackageOpen, XCircle } from "lucide-react";
import {
  approvePO,
  cancelPO,
  fmtVND,
  receivePO,
  rejectPO,
  setBudget,
  setExpectedArrival,
  type BudgetsResponse,
  type PurchaseOrderDTO,
} from "../lib/api";
import { budgetMonths, budgetText, poStatusBadgeClass, stillToCome } from "../lib/stockpulse-helpers";

/** Does something on the server, shows the sentence it returns, and loads what it changed. */
export type Run = (action: () => Promise<string>) => Promise<boolean>;

interface Shared {
  businessDate: string | undefined;
  busy: boolean;
  isAdmin: boolean;
  run: Run;
}

const quietButton =
  "inline-flex items-center gap-1 rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-50";
const dangerButton =
  "inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-50";
const field =
  "rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white [color-scheme:dark]";

export default function OrdersTab({
  orders,
  budgets,
  canPlan,
  ...shared
}: Shared & { orders: PurchaseOrderDTO[]; budgets: BudgetsResponse | null; canPlan: boolean }) {
  const thisMonth = budgets?.months.find((m) => m.month === budgets.current_month);
  return (
    <div className="space-y-4">
      {budgets && <BudgetPanel budgets={budgets} {...shared} />}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
        <h2 className="text-sm font-bold text-white">
          Persisted Purchase Order Pipeline (Row-Locked Approval &amp; Goods Receipt)
        </h2>
        <p className="mt-1 text-xs text-slate-400">
          Lifecycle: <strong>SUBMITTED</strong> → <strong>APPROVED</strong> within the month&apos;s budget, or{" "}
          <strong>REJECTED</strong> (CFO/Supply Admin) → <strong>RECEIVED</strong>, in one delivery or several
          (Planner). What does not come any more is cancelled; if part of it arrived, the order is{" "}
          <strong>CLOSED SHORT</strong>.
        </p>
        <div data-testid="po-pipeline-list" className="mt-4 space-y-3">
          {orders.map((po) => (
            <OrderCard key={po.id} po={po} left={thisMonth?.remaining_vnd ?? null} canPlan={canPlan} {...shared} />
          ))}
        </div>
      </div>
    </div>
  );
}

function BudgetPanel({ budgets, busy, isAdmin, run }: Shared & { budgets: BudgetsResponse }) {
  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const month = String(new FormData(form).get("month"));
    const millions = String(new FormData(form).get("millions"));
    const saved = await run(async () => {
      await setBudget(month, Math.round(Number(millions) * 1_000_000));
      return `The budget for ${month} is ${millions}M ₫.`;
    });
    if (saved) form.reset();
  };
  return (
    <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
      <h2 className="text-sm font-bold text-white">Monthly Purchasing Budget</h2>
      <ul data-testid="budget-months" className="mt-2 space-y-1 text-xs text-slate-300">
        {budgetMonths(budgets).map((m) => (
          <li key={m.month} data-testid={`budget-${m.month}`}>
            <strong className="font-mono text-emerald-300">{m.month}</strong>{" "}
            <span className={(m.remaining_vnd ?? 0) < 0 ? "text-rose-300" : ""}>{budgetText(m)}</span>
            {isAdmin && m.limit_vnd !== null && m.month >= budgets.current_month && (
              <button
                type="button"
                data-testid={`btn-remove-budget-${m.month}`}
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    await setBudget(m.month, null);
                    return `${m.month} has no budget limit any more.`;
                  })
                }
                className="ml-2 text-[11px] text-slate-400 underline hover:text-slate-200"
              >
                Remove limit
              </button>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-1 text-[11px] text-slate-400">
        Waiting for approval: {fmtVND(budgets.awaiting_approval_vnd)}. An order counts towards the month in which it
        is approved.
      </p>
      {isAdmin && (
        <form onSubmit={save} className="mt-3 flex flex-wrap items-center gap-2 text-[11px] text-slate-300">
          <input
            type="month"
            name="month"
            required
            pattern="\d{4}-\d{2}"
            aria-label="Budget month"
            data-testid="input-budget-month"
            min={budgets.current_month}
            defaultValue={budgets.current_month}
            className={field}
          />
          <input
            type="number"
            name="millions"
            required
            min={0}
            max={1_000_000}
            step="any"
            placeholder="Limit in million ₫"
            aria-label="Budget in million VND"
            data-testid="input-budget-millions"
            className={`${field} w-44`}
          />
          <button type="submit" data-testid="btn-set-budget" disabled={busy} className={quietButton}>
            Set Budget
          </button>
        </form>
      )}
    </div>
  );
}

function OrderCard({
  po,
  left,
  businessDate,
  busy,
  canPlan,
  isAdmin,
  run,
}: Shared & { po: PurchaseOrderDTO; left: number | null; canPlan: boolean }) {
  const [open, setOpen] = useState<"delivery" | "reject" | "cancel" | null>(null);
  const submitted = po.status === "SUBMITTED";
  const onItsWay = po.status === "APPROVED" || po.status === "PARTIALLY_RECEIVED";
  const rest = stillToCome(po.items);

  const receive = async (units: (skuId: number, rest: number) => number) => {
    const saved = await run(async () => {
      const lines = rest.map((l) => ({ ...l, received_qty: units(l.sku_id, l.received_qty) }));
      const arrived = lines.filter((l) => l.received_qty > 0);
      if (!arrived.length) throw new Error("Enter how many units arrived.");
      const res = await receivePO(po.id, arrived);
      return (
        `Received goods for ${res.po_code}: +${res.received_units} units moved from on-order to on-hand` +
        (res.open_units ? `, ${res.open_units} still to come.` : "!")
      );
    });
    if (saved) setOpen(null);
  };

  const receiveListed = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const entered = new FormData(e.currentTarget);
    receive((skuId) => Number(entered.get(String(skuId))));
  };

  const close = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const reason = String(new FormData(e.currentTarget).get("reason"));
    const saved = await run(async () => {
      if (open === "reject") return `Rejected ${(await rejectPO(po.id, reason)).po_code}.`;
      const res = await cancelPO(po.id, reason);
      return res.status === "CLOSED_SHORT"
        ? `Closed ${res.po_code} short: ${res.released_units} units are not coming.`
        : `Cancelled ${res.po_code} and released its ${res.released_units} units on order.`;
    });
    if (saved) setOpen(null);
  };

  const toggle = (what: "delivery" | "reject" | "cancel") => setOpen(open === what ? null : what);

  return (
    <div data-testid={`po-card-${po.po_code}`} className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-bold text-emerald-300">{po.po_code}</span>
            <span
              data-testid={`po-status-${po.po_code}`}
              className={`rounded border px-2 py-0.5 text-[10px] font-bold ${poStatusBadgeClass(po.status)}`}
            >
              {po.status.replace(/_/g, " ")}
            </span>
            <span className="text-xs font-semibold text-white">{po.supplier_name}</span>
          </div>
          <div className="mt-1 text-[11px] text-slate-400">
            {po.total_units} units • <strong>{fmtVND(po.total_cost_vnd)}</strong> • Created by {po.created_by}
            {po.approved_by ? ` • Approved by ${po.approved_by}` : ""}
          </div>
          {submitted && left !== null && po.total_cost_vnd > left && (
            <div className="mt-1 text-[11px] text-amber-300">
              Costs more than the {fmtVND(Math.max(0, left))} left in this month&apos;s budget
            </div>
          )}
          {onItsWay && (
            <form
              // A new date from the server replaces what the field holds
              key={po.expected_arrival_date}
              onSubmit={(e) => {
                e.preventDefault();
                const date = String(new FormData(e.currentTarget).get("date"));
                run(async () => {
                  const res = await setExpectedArrival(po.id, date);
                  return `${res.po_code} is now expected on ${res.expected_arrival_date}.`;
                });
              }}
              className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-300"
            >
              <span data-testid={`po-arrival-${po.po_code}`}>
                Expected <strong>{po.expected_arrival_date ?? "(no date)"}</strong>
                {po.expected_arrival_date && businessDate && po.expected_arrival_date < businessDate && (
                  <strong className="ml-1 text-rose-300">OVERDUE</strong>
                )}
              </span>
              {canPlan && (
                <>
                  <input
                    type="date"
                    name="date"
                    required
                    aria-label={`New arrival date of ${po.po_code}`}
                    data-testid={`input-arrival-${po.po_code}`}
                    min={businessDate}
                    defaultValue={po.expected_arrival_date ?? ""}
                    className={field}
                  />
                  <button
                    type="submit"
                    data-testid={`btn-arrival-${po.po_code}`}
                    disabled={busy}
                    className="rounded-lg border border-slate-700 px-2 py-1 font-semibold hover:bg-slate-800 disabled:opacity-50"
                  >
                    Change Date
                  </button>
                </>
              )}
            </form>
          )}
          {po.notes && <div className="mt-1 text-[11px] text-slate-500">{po.notes}</div>}
          {po.closed_by && (
            <div data-testid={`po-closed-${po.po_code}`} className="mt-1 text-[11px] text-rose-200">
              Closed by {po.closed_by}
              {po.close_reason && `: ${po.close_reason}`}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {submitted && isAdmin && (
            <>
              <button
                type="button"
                data-testid={`btn-approve-${po.po_code}`}
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    const res = await approvePO(po.id);
                    return `CFO/Admin approved ${res.po_code}. It is expected on ${res.expected_arrival_date}.`;
                  })
                }
                className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-sky-500 disabled:opacity-50"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                Approve PO
              </button>
              <button
                type="button"
                data-testid={`btn-reject-${po.po_code}`}
                aria-expanded={open === "reject"}
                onClick={() => toggle("reject")}
                className={dangerButton}
              >
                <XCircle className="h-3.5 w-3.5" />
                Reject…
              </button>
            </>
          )}
          {onItsWay && canPlan && (
            <>
              <button
                type="button"
                data-testid={`btn-receive-${po.po_code}`}
                disabled={busy}
                onClick={() => receive((_skuId, units) => units)}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                <PackageCheck className="h-3.5 w-3.5" />
                {po.received_units ? "Receive the Rest" : "Receive Goods (+On-Hand)"}
              </button>
              <button
                type="button"
                data-testid={`btn-partial-${po.po_code}`}
                aria-expanded={open === "delivery"}
                onClick={() => toggle("delivery")}
                className={quietButton}
              >
                <PackageOpen className="h-3.5 w-3.5" />
                Part of It…
              </button>
            </>
          )}
          {onItsWay && isAdmin && (
            <button
              type="button"
              data-testid={`btn-cancel-${po.po_code}`}
              aria-expanded={open === "cancel"}
              onClick={() => toggle("cancel")}
              className={dangerButton}
            >
              <XCircle className="h-3.5 w-3.5" />
              {po.received_units ? "Cancel the Rest…" : "Cancel…"}
            </button>
          )}
        </div>
      </div>

      {open === "delivery" && onItsWay && (
        <form
          // Another delivery recorded meanwhile: start again from what is still to come
          key={po.received_units}
          onSubmit={receiveListed}
          className="mt-3 flex flex-wrap items-end gap-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-[11px] text-slate-300"
        >
          {rest.map((line) => (
            <label key={line.sku_id} className="space-y-1">
              <span className="block font-mono text-emerald-300">
                {line.sku_code} (of {line.received_qty})
              </span>
              <input
                type="number"
                name={String(line.sku_id)}
                data-testid={`input-received-${line.sku_code}`}
                required
                min={0}
                max={line.received_qty}
                step={1}
                defaultValue={line.received_qty}
                className={`${field} w-24`}
              />
            </label>
          ))}
          <button type="submit" data-testid={`btn-save-delivery-${po.po_code}`} disabled={busy} className={quietButton}>
            Record This Delivery
          </button>
        </form>
      )}

      {((open === "reject" && submitted) || (open === "cancel" && onItsWay)) && (
        <form
          onSubmit={close}
          className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/5 p-3 text-[11px] text-slate-300"
        >
          <input
            type="text"
            name="reason"
            required
            autoFocus
            minLength={3}
            maxLength={500}
            placeholder="Reason, kept with the order"
            aria-label={`Reason to ${open} ${po.po_code}`}
            data-testid={`input-reason-${po.po_code}`}
            className={`${field} w-72`}
          />
          <button type="submit" data-testid={`btn-confirm-${po.po_code}`} disabled={busy} className={dangerButton}>
            {open === "reject" ? "Reject Order" : po.received_units ? "Cancel the Rest" : "Cancel Order"}
          </button>
        </form>
      )}

      <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-800 pt-2.5 text-[11px]">
        {po.items.map((it) => (
          <span
            key={it.id}
            data-testid={`po-line-${po.po_code}-${it.sku_code}`}
            className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 text-slate-300"
          >
            <strong className="font-mono text-emerald-300">{it.sku_code}</strong> × {it.ordered_qty} (
            {fmtVND(it.subtotal_vnd)})
            {it.received_qty > 0 && it.received_qty < it.ordered_qty && (
              <strong className="ml-1 text-teal-300">{it.received_qty} arrived</strong>
            )}
          </span>
        ))}
      </div>
    </div>
  );
}
