import { useEffect, useState, type FormEvent } from "react";
import {
  checkStock,
  countStock,
  fetchMovements,
  type MovementDTO,
  type SkuMetric,
  type StockCheckResponse,
} from "../lib/api";
import { movementText, plus } from "../lib/stockpulse-helpers";
import type { Run } from "./OrdersTab";

/** What moved a SKU's stock, and a form to correct it. Loads again whenever sku is a new object. */
export default function StockLedger({
  sku,
  busy,
  canPlan,
  run,
}: {
  sku: SkuMetric;
  busy: boolean;
  canPlan: boolean;
  run: Run;
}) {
  const [moves, setMoves] = useState<MovementDTO[]>([]);
  const [older, setOlder] = useState<number | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    fetchMovements(sku.id)
      .then((page) => {
        if (!current) return;
        setMoves(page.movements);
        setOlder(page.next_before_id);
        setError("");
      })
      .catch((e) => current && setError(e instanceof Error ? e.message : "The ledger could not be loaded."));
    return () => {
      current = false;
    };
  }, [sku]);

  const loadOlder = async () => {
    if (older === null) return;
    try {
      const page = await fetchMovements(sku.id, older);
      // Unless the list has been loaded anew meanwhile
      setMoves((shown) => (shown[shown.length - 1]?.id === older ? [...shown, ...page.movements] : shown));
      setOlder((now) => (now === older ? page.next_before_id : now));
    } catch (e) {
      setError(e instanceof Error ? e.message : "The ledger could not be loaded.");
    }
  };

  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const entered = new FormData(form);
    const saved = await run(async () => {
      const res = await countStock(sku.id, {
        counted_qty: Number(entered.get("counted")),
        on_hand_qty: sku.on_hand_qty,
        reason: String(entered.get("reason")),
      });
      return `${res.sku_code} has ${res.on_hand_qty} on hand (${plus(res.change)}${res.change}).`;
    });
    if (saved) form.reset();
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
      <div className="text-xs font-bold uppercase tracking-wider text-slate-400">Stock Ledger</div>
      {canPlan && (
        <form
          // The count belongs to the stock it was compared with
          key={`${sku.id}-${sku.on_hand_qty}`}
          onSubmit={save}
          className="mt-2.5 flex flex-wrap items-center gap-2 text-xs text-slate-300"
        >
          <span>Counted on the shelf:</span>
          <input
            type="number"
            name="counted"
            required
            min={0}
            step={1}
            placeholder={String(sku.on_hand_qty)}
            aria-label={`Units of ${sku.sku_code} counted`}
            data-testid="input-counted"
            className="w-24 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
          />
          <input
            type="text"
            name="reason"
            required
            minLength={3}
            maxLength={500}
            placeholder="Reason, e.g. damaged, yearly count"
            aria-label="Reason for the count"
            data-testid="input-count-reason"
            className="w-60 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
          />
          <button
            type="submit"
            data-testid="btn-count"
            disabled={busy}
            className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            Save Count
          </button>
          <p className="w-full text-[11px] text-amber-200/80">
            First enter what has been sold today so far. Sales entered after a count are deducted from it.
          </p>
        </form>
      )}
      {error && <p className="mt-2 text-xs text-rose-300">{error}</p>}
      <div className="mt-3 overflow-x-auto">
        <table data-testid="ledger-table" className="w-full text-left text-[11px]">
          <thead className="border-b border-slate-800 text-slate-400">
            <tr>
              <th className="py-1.5 pr-3">When</th>
              <th className="py-1.5 pr-3">What</th>
              <th className="py-1.5 pr-3 text-right">On hand</th>
              <th className="py-1.5 pr-3 text-right">On order</th>
              <th className="py-1.5">By</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70 text-slate-300">
            {moves.map((m) => (
              <tr key={m.id}>
                <td className="whitespace-nowrap py-1.5 pr-3 text-slate-400">
                  {new Date(m.created_at).toLocaleString()}
                </td>
                <td className="py-1.5 pr-3">
                  <strong>{movementText(m.movement_type)}</strong> <span className="text-slate-400">{m.po_code ?? m.notes}</span>
                </td>
                <Quantity delta={m.delta_on_hand} after={m.on_hand_after} />
                <Quantity delta={m.delta_on_order} after={m.on_order_after} />
                <td className="py-1.5 text-slate-400">{m.actor_email}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {older !== null && (
        <button type="button" onClick={loadOlder} className="mt-2 text-[11px] font-semibold text-emerald-400 hover:underline">
          Show older
        </button>
      )}
    </div>
  );
}

function Quantity({ delta, after }: { delta: number; after: number }) {
  return (
    <td className="whitespace-nowrap py-1.5 pr-3 text-right font-mono">
      {delta !== 0 && (
        <span className={delta > 0 ? "text-emerald-300" : "text-amber-300"}>
          {plus(delta)}
          {delta}
        </span>
      )}{" "}
      → {after}
    </td>
  );
}

/** One line on whether stock, ledger and open orders agree. Checks again whenever version changes. */
export function StockCheck({ version }: { version: unknown }) {
  const [result, setResult] = useState<StockCheckResponse | null>(null);
  useEffect(() => {
    let current = true;
    checkStock()
      .then((r) => current && setResult(r))
      .catch(() => current && setResult(null));
    return () => {
      current = false;
    };
  }, [version]);
  if (!result) return null;
  const off = result.differences;
  return (
    <p data-testid="stock-check" className={`mt-2 text-xs ${off.length ? "text-rose-300" : "text-emerald-300"}`}>
      {off.length
        ? `Stock does not match the ledger or the open orders: ${off.map((d) => d.sku_code).join(", ")}`
        : `Stock, ledger and open orders agree for all ${result.skus_checked} SKUs.`}
    </p>
  );
}
