from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math
from typing import Any, Dict, List, Sequence, Tuple

import duckdb
import polars as pl

from app.business_day import business_timezone, business_today

SERVICE_LEVEL_Z = {
    "A": 2.05,  # 98% target cycle service level for top revenue drivers
    "B": 1.65,  # 95% CSL
    "C": 1.28,  # 90% CSL
}


HISTORY_DAYS = 180
RECENT_DAYS = 30
# One or two days of sales say little about a rate, so a younger SKU is averaged over a full week.
MIN_HISTORY_DAYS = 7
# A SKU nobody has reported on for up to this long is taken as not reported yet, not as not selling:
# otherwise entering the first SKU of the day would add a day of nothing to all the others.
REPORTING_GRACE_DAYS = 7


def sales_as_of(sales_rows: Sequence[Dict[str, Any]], today: date) -> date:
    """Last day anything was reported, never later than today."""
    return max((r["sale_date"] for r in sales_rows if r["sale_date"] <= today), default=today)


def daily_series(
    sales_rows: Sequence[Dict[str, Any]],
    as_of: date,
    listed_on: date | None = None,
) -> Tuple[List[date], List[float]]:
    """
    One SKU's sales as consecutive days, where a day without a record counts as nothing sold. Ends on its
    own last report, or on as_of if that is too long ago. The query below draws the same limits.
    """
    sold = {r["sale_date"]: float(r["units_sold"]) for r in sales_rows if r["sale_date"] <= as_of}
    last = max(sold, default=as_of)
    if (as_of - last).days > REPORTING_GRACE_DAYS:
        last = as_of
    first = min([last, *sold, *([listed_on] if listed_on else [])])
    first = max(first, last - timedelta(days=HISTORY_DAYS - 1))
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    return days, [sold.get(d, 0.0) for d in days]


def replenishment(
    *,
    z: float,
    daily: float,
    daily_std: float,
    units_30d: float,
    lead: float,
    lead_std: float,
    on_hand: int,
    on_order: int,
    moq: int,
    arrivals: Sequence[Tuple[float, int]] = (),
) -> Dict[str, Any]:
    """
    Safety stock, reorder point, suggested order and risk of one SKU. The shock simulator uses it too.
    arrivals are the dated deliveries on their way, as (days from today, units), soonest first.
    """
    safety_stock = math.ceil(
        z * math.sqrt(max(0.0, lead * (daily_std ** 2) + (daily ** 2) * (lead_std ** 2)))
    )
    rop = math.ceil(daily * lead + safety_stock)
    net_position = on_hand + on_order
    selling = daily > 0.01
    days_of_supply = round(on_hand / daily, 1) if selling else 999.0

    # Order up to 30 days of cycle stock plus safety stock, counting what is already on its way.
    # The target is above both triggers, so an order for the full quantity is never suggested twice.
    need = math.ceil(daily * (lead + 30.0) + safety_stock) - net_position
    due = selling and (net_position <= rop or net_position / daily <= lead + 10)
    suggested = math.ceil(need / moq) * moq if due and need > 0 else 0

    # A delivery prolongs the cover only if it comes before the shelf is empty, or today.
    days_until_empty = on_hand / daily if selling else 999.0
    for day, units in arrivals:
        if not selling or (day > 0 and day >= days_until_empty):
            break
        days_until_empty += units / daily

    # An order placed now would come too late
    if selling and round(days_until_empty, 1) <= lead:
        risk = "STOCKOUT_IMMINENT"
    elif selling and net_position <= rop:
        risk = "REORDER_NOW"
    elif days_of_supply >= 120.0 and units_30d <= 15:
        risk = "DEAD_STOCK_TRAP"
    else:
        risk = "HEALTHY"

    return {
        "safety_stock": safety_stock,
        "reorder_point": rop,
        "days_of_supply": days_of_supply,
        "days_until_empty": round(min(days_until_empty, 999.0), 1),
        "suggested_order_qty": suggested,
        "risk_status": risk,
    }


def compute_abc_xyz_inventory_metrics(
    skus: List[Dict[str, Any]],
    sales_rows: List[Dict[str, Any]],
    as_of_date: date | None = None,
    deliveries: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """
    Vectorized Polars + DuckDB OLAP pipeline computing:
      - ABC Pareto revenue classification (a SKU is A while the SKUs before it make up < 80%, B while < 95%)
      - XYZ demand variability CV classification (X < 0.25, Y < 0.55, Z >= 0.55)
      - Lead-time + demand variance Safety Stock & Reorder Point (ROP)
      - Stockout ETA countdown & Dead-Stock capital trap flags

    Demand is measured over the 180 days up to the SKU's last report, or since it was listed or first
    sold if that is later. Days without a record count as nothing sold.

    deliveries are the lines of approved orders (sku_id, expected_arrival_date, ordered_qty). One that is
    overdue is not counted on until someone gives it a new date.
    """
    ref_date = as_of_date or business_today()
    last_day = sales_as_of(sales_rows, ref_date)
    sku_by_id = {int(s["id"]): s for s in skus}
    tz = business_timezone()
    sku_df = pl.DataFrame(
        [
            {
                "id": sku_id,
                "unit_price_vnd": int(s["unit_price_vnd"]),
                "listed_on": s["created_at"].astimezone(tz).date() if s.get("created_at") else None,
            }
            for sku_id, s in sku_by_id.items()
        ],
        schema={"id": pl.Int64, "unit_price_vnd": pl.Int64, "listed_on": pl.Date},
    )
    sales_df = pl.DataFrame(
        sales_rows, schema={"sale_date": pl.Date, "sku_id": pl.Int64, "units_sold": pl.Int64}
    )

    # Use DuckDB directly over Polars Arrow tables for multi-window OLAP aggregation!
    con = duckdb.connect(database=":memory:")
    con.register("skus_tbl", sku_df)
    con.register("sales_tbl", sales_df)

    # Summing and dividing by the number of days gives the mean and deviation of the
    # zero-filled series without generating the missing rows.
    agg_df = con.execute(
        """
        WITH known AS (
            SELECT * FROM sales_tbl WHERE sale_date <= $last_day
        ),
        reported AS (
            SELECT
                s.id AS sku_id,
                s.unit_price_vnd,
                COALESCE(LEAST(MIN(k.sale_date), s.listed_on), MIN(k.sale_date), s.listed_on, $last_day) AS first_day,
                CASE WHEN date_diff('day', MAX(k.sale_date), $last_day) <= $grace
                     THEN MAX(k.sale_date) ELSE $last_day END AS end_day
            FROM skus_tbl s
            LEFT JOIN known k ON k.sku_id = s.id
            GROUP BY s.id, s.unit_price_vnd, s.listed_on
        ),
        span AS (
            SELECT
                *,
                CAST(GREATEST($min_days, LEAST($days, 1 + date_diff('day', first_day, end_day))) AS DOUBLE)
                    AS days_observed
            FROM reported
        ),
        totals AS (
            SELECT
                sku_id,
                CAST(SUM(units_sold) AS DOUBLE) AS units,
                SUM(CAST(units_sold AS DOUBLE) * units_sold) AS units_sq,
                CAST(SUM(units_sold) FILTER (WHERE date_diff('day', sale_date, end_day) < $recent) AS DOUBLE) AS units_30d
            FROM known JOIN reported USING (sku_id)
            WHERE date_diff('day', sale_date, end_day) < $days
            GROUP BY sku_id
        )
        SELECT
            sp.sku_id,
            sp.days_observed,
            COALESCE(t.units, 0.0) / sp.days_observed AS avg_daily_demand,
            sqrt(GREATEST(0.0, COALESCE(t.units_sq, 0.0) / sp.days_observed
                 - (COALESCE(t.units, 0.0) / sp.days_observed) ** 2)) AS std_daily_demand,
            COALESCE(t.units_30d, 0.0) AS units_30d,
            COALESCE(t.units, 0.0) * sp.unit_price_vnd AS revenue_180d_vnd
        FROM span sp
        LEFT JOIN totals t USING (sku_id)
        ORDER BY revenue_180d_vnd DESC, sp.sku_id ASC
        """,
        {
            "last_day": last_day,
            "days": HISTORY_DAYS,
            "recent": RECENT_DAYS,
            "min_days": MIN_HISTORY_DAYS,
            "grace": REPORTING_GRACE_DAYS,
        },
    ).pl()
    con.close()

    total_rev = float(agg_df["revenue_180d_vnd"].sum()) or 1.0
    agg_df = agg_df.with_columns(
        [
            (pl.col("revenue_180d_vnd").cum_sum() / total_rev).alias("cum_rev_share"),
            (
                pl.when(pl.col("avg_daily_demand") > 0)
                .then(pl.col("std_daily_demand") / pl.col("avg_daily_demand"))
                .otherwise(9.99)
            ).alias("cv"),
        ]
    )

    arrivals: Dict[int, List[Tuple[int, int]]] = defaultdict(list)
    overdue: Dict[int, int] = defaultdict(int)
    for line in sorted(deliveries, key=lambda d: d["expected_arrival_date"]):
        days_ahead = (line["expected_arrival_date"] - ref_date).days
        if days_ahead < 0:
            overdue[line["sku_id"]] += line["ordered_qty"]
        else:
            arrivals[line["sku_id"]].append((days_ahead, line["ordered_qty"]))

    matrix_counts: Dict[str, int] = {
        f"{a}{x}": 0 for a in ("A", "B", "C") for x in ("X", "Y", "Z")
    }
    enriched: List[Dict[str, Any]] = []
    prev_cum = 0.0

    for stats in agg_df.iter_rows(named=True):
        row = {**sku_by_id[stats["sku_id"]], **stats}
        cum = float(row["cum_rev_share"])
        # Classic Pareto boundary: assign A if prior cumulative share < 0.80
        if row["revenue_180d_vnd"] <= 0:
            abc = "C"
        elif prev_cum < 0.80:
            abc = "A"
        elif prev_cum < 0.95:
            abc = "B"
        else:
            abc = "C"
        prev_cum = cum

        cv = float(row["cv"])
        if cv < 0.25:
            xyz = "X"
        elif cv < 0.55:
            xyz = "Y"
        else:
            xyz = "Z"

        cell = f"{abc}{xyz}"
        matrix_counts[cell] += 1

        avg_d = float(row["avg_daily_demand"])
        recent_d = float(row["units_30d"]) / min(RECENT_DAYS, float(row["days_observed"]))
        # Blend 180d baseline with recent 30d momentum so growing/declining trends react fast
        effective_daily = round(0.45 * avg_d + 0.55 * recent_d, 2)
        std_d = round(float(row["std_daily_demand"]), 4)
        lead = float(row["lead_time_days"])
        lead_std = float(row["lead_time_std_days"])
        on_hand = int(row["on_hand_qty"])
        on_order = int(row["on_order_qty"])
        moq = max(1, int(row["moq"]))

        plan = replenishment(
            z=SERVICE_LEVEL_Z[abc],
            daily=effective_daily,
            daily_std=std_d,
            units_30d=float(row["units_30d"]),
            lead=lead,
            lead_std=lead_std,
            on_hand=on_hand,
            on_order=on_order,
            moq=moq,
            arrivals=arrivals[int(row["id"])],
        )
        days_until_empty = plan["days_until_empty"]
        stockout_date = (
            (ref_date + timedelta(days=int(math.floor(days_until_empty)))).isoformat()
            if days_until_empty < 180
            else None
        )

        unit_cost = int(row["unit_cost_vnd"])
        unit_price = int(row["unit_price_vnd"])
        unit_margin = max(0, unit_price - unit_cost)
        inventory_value = on_hand * unit_cost

        enriched.append(
            {
                "id": int(row["id"]),
                "sku_code": row["sku_code"],
                "name": row["name"],
                "category": row["category"],
                "supplier_name": row["supplier_name"],
                "unit_cost_vnd": unit_cost,
                "unit_price_vnd": unit_price,
                "unit_margin_vnd": unit_margin,
                "margin_pct": round((unit_margin / unit_price) * 100.0, 1) if unit_price > 0 else 0.0,
                "on_hand_qty": on_hand,
                "on_order_qty": on_order,
                "moq": moq,
                "lead_time_days": lead,
                "lead_time_std_days": lead_std,
                "abc_class": abc,
                "xyz_class": xyz,
                "abc_xyz": cell,
                "revenue_180d_vnd": round(float(row["revenue_180d_vnd"])),
                "units_30d": int(row["units_30d"]),
                "avg_daily_demand": round(avg_d, 2),
                "effective_daily_demand": effective_daily,
                "std_daily_demand": std_d,
                "demand_cv": round(cv, 3),
                **plan,
                "projected_stockout_date": stockout_date,
                "arrivals": [
                    {"date": (ref_date + timedelta(days=day)).isoformat(), "days_ahead": day, "units": units}
                    for day, units in arrivals[int(row["id"])]
                ],
                "overdue_qty": overdue[int(row["id"])],
                "suggested_po_cost_vnd": plan["suggested_order_qty"] * unit_cost,
                "inventory_value_vnd": inventory_value,
            }
        )

    total_inv_value = sum(x["inventory_value_vnd"] for x in enriched)
    dead_stock_value = sum(x["inventory_value_vnd"] for x in enriched if x["risk_status"] == "DEAD_STOCK_TRAP")
    imminent_cnt = sum(1 for x in enriched if x["risk_status"] == "STOCKOUT_IMMINENT")
    reorder_cnt = sum(1 for x in enriched if x["risk_status"] == "REORDER_NOW")

    return {
        "summary": {
            "sales_as_of": last_day.isoformat(),
            "total_skus": len(enriched),
            "stockout_imminent_count": imminent_cnt,
            "reorder_now_count": reorder_cnt,
            "dead_stock_count": sum(1 for x in enriched if x["risk_status"] == "DEAD_STOCK_TRAP"),
            "total_inventory_value_vnd": total_inv_value,
            "dead_stock_value_vnd": dead_stock_value,
            "total_suggested_po_vnd": sum(x["suggested_po_cost_vnd"] for x in enriched),
        },
        "abc_xyz_matrix": matrix_counts,
        "skus": enriched,
    }


def optimize_purchase_orders(
    enriched_skus: List[Dict[str, Any]],
    cash_budget_vnd: int,
) -> Dict[str, Any]:
    """
    Working-capital constrained PO optimizer:
    Goes through the SKUs once by priority (urgency, ABC class, margin) and gives each its full suggestion,
    or as many MOQ lots as the rest of the budget allows. Another split can protect more margin.
    """
    budget = max(0, int(cash_budget_vnd))
    candidates = [s for s in enriched_skus if s["suggested_order_qty"] > 0]

    def priority_score(sku: Dict[str, Any]) -> float:
        urgency = 3.0 if sku["risk_status"] == "STOCKOUT_IMMINENT" else 1.8
        abc_weight = {"A": 1.5, "B": 1.15, "C": 0.85}[sku["abc_class"]]
        margin_roi = sku["unit_margin_vnd"] / max(1, sku["unit_cost_vnd"])
        return urgency * abc_weight * (1.0 + margin_roi)

    ranked = sorted(candidates, key=priority_score, reverse=True)

    remaining = budget
    approved: List[Dict[str, Any]] = []
    deferred: List[Dict[str, Any]] = []
    total_margin_protected = 0

    for sku in ranked:
        cost = sku["unit_cost_vnd"]
        moq = sku["moq"]
        desired = sku["suggested_order_qty"]
        full_cost = desired * cost

        if remaining >= full_cost:
            order_qty = desired
            allocation = "FULL"
        elif remaining >= moq * cost:
            lots = remaining // (moq * cost)
            order_qty = int(lots * moq)
            allocation = "PARTIAL_MOQ_FIT"
        else:
            deferred.append(
                {
                    "sku_code": sku["sku_code"],
                    "name": sku["name"],
                    "abc_xyz": sku["abc_xyz"],
                    "risk_status": sku["risk_status"],
                    "desired_qty": desired,
                    "required_vnd": full_cost,
                    "reason": "Insufficient remaining working-capital budget for MOQ",
                }
            )
            continue

        spend = order_qty * cost
        margin_protected = order_qty * sku["unit_margin_vnd"]
        remaining -= spend
        total_margin_protected += margin_protected

        approved.append(
            {
                "sku_id": sku["id"],
                "sku_code": sku["sku_code"],
                "name": sku["name"],
                "supplier_name": sku["supplier_name"],
                "abc_xyz": sku["abc_xyz"],
                "risk_status": sku["risk_status"],
                "on_order_qty": sku["on_order_qty"],
                "desired_qty": desired,
                "allocated_qty": order_qty,
                "allocation_type": allocation,
                "unit_cost_vnd": cost,
                "po_spend_vnd": spend,
                "gross_margin_protected_vnd": margin_protected,
                "roi_multiple": round(margin_protected / max(1, spend), 2),
                "priority_score": round(priority_score(sku), 2),
            }
        )

    spent = budget - remaining
    return {
        "cash_budget_vnd": budget,
        "allocated_spend_vnd": spent,
        "remaining_cash_vnd": remaining,
        "budget_utilization_pct": round((spent / budget) * 100.0, 1) if budget > 0 else 0.0,
        "total_gross_margin_protected_vnd": total_margin_protected,
        "approved_orders": approved,
        "deferred_skus": deferred,
    }
