from __future__ import annotations

from datetime import date, timedelta
import math
from typing import Any, Dict, List

import duckdb
import polars as pl

SERVICE_LEVEL_Z = {
    "A": 2.05,  # 98% target cycle service level for top revenue drivers
    "B": 1.65,  # 95% CSL
    "C": 1.28,  # 90% CSL
}


def compute_abc_xyz_inventory_metrics(
    skus: List[Dict[str, Any]],
    sales_rows: List[Dict[str, Any]],
    as_of_date: date | None = None,
) -> Dict[str, Any]:
    """
    Vectorized Polars + DuckDB OLAP pipeline computing:
      - ABC Pareto revenue classification (A <= 80%, B <= 95%, C > 95%)
      - XYZ demand variability CV classification (X < 0.25, Y < 0.55, Z >= 0.55)
      - Lead-time + demand variance Safety Stock & Reorder Point (ROP)
      - Stockout ETA countdown & Dead-Stock capital trap flags
    """
    ref_date = as_of_date or date.today()
    sku_df = pl.DataFrame(skus)
    sales_df = pl.DataFrame(sales_rows)

    # Use DuckDB directly over Polars Arrow tables for multi-window OLAP aggregation!
    con = duckdb.connect(database=":memory:")
    con.register("skus_tbl", sku_df)
    con.register("sales_tbl", sales_df)

    agg_df = con.execute(
        """
        WITH max_dt AS (
            SELECT MAX(sale_date) AS last_day FROM sales_tbl
        ),
        sku_stats AS (
            SELECT
                s.id AS sku_id,
                COUNT(d.sale_date) AS days_observed,
                COALESCE(SUM(d.units_sold), 0.0) AS total_units_180d,
                COALESCE(AVG(d.units_sold), 0.0) AS avg_daily_demand,
                COALESCE(STDDEV_POP(d.units_sold), 0.0) AS std_daily_demand,
                COALESCE(SUM(CASE WHEN d.sale_date > (m.last_day - INTERVAL 30 DAY) THEN d.units_sold ELSE 0 END), 0.0) AS units_30d,
                COALESCE(SUM(CASE WHEN d.sale_date > (m.last_day - INTERVAL 90 DAY) THEN d.units_sold ELSE 0 END), 0.0) AS units_90d,
                COALESCE(SUM(d.units_sold * s.unit_price_vnd), 0.0) AS revenue_180d_vnd
            FROM skus_tbl s
            CROSS JOIN max_dt m
            LEFT JOIN sales_tbl d ON d.sku_id = s.id
            GROUP BY s.id
        )
        SELECT
            s.*,
            st.days_observed,
            st.total_units_180d,
            st.avg_daily_demand,
            st.std_daily_demand,
            st.units_30d,
            st.units_90d,
            st.revenue_180d_vnd
        FROM skus_tbl s
        JOIN sku_stats st ON st.sku_id = s.id
        ORDER BY st.revenue_180d_vnd DESC, s.id ASC
        """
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

    matrix_counts: Dict[str, int] = {
        f"{a}{x}": 0 for a in ("A", "B", "C") for x in ("X", "Y", "Z")
    }
    enriched: List[Dict[str, Any]] = []
    prev_cum = 0.0

    for row in agg_df.iter_rows(named=True):
        cum = float(row["cum_rev_share"])
        # Classic Pareto boundary: assign A if prior cumulative share < 0.80
        if prev_cum < 0.80:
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
        recent_d = float(row["units_30d"]) / 30.0
        # Blend 180d baseline with recent 30d momentum so growing/declining trends react fast
        effective_daily = round(0.45 * avg_d + 0.55 * recent_d, 2) if recent_d > 0 else round(avg_d, 2)
        std_d = float(row["std_daily_demand"])
        lead = float(row["lead_time_days"])
        lead_std = float(row["lead_time_std_days"])

        z = SERVICE_LEVEL_Z[abc]
        safety_stock = math.ceil(
            z * math.sqrt(max(0.0, lead * (std_d ** 2) + (effective_daily ** 2) * (lead_std ** 2)))
        )
        rop = math.ceil(effective_daily * lead + safety_stock)

        on_hand = int(row["on_hand_qty"])
        on_order = int(row["on_order_qty"])
        net_position = on_hand + on_order

        days_of_supply = round(on_hand / effective_daily, 1) if effective_daily > 0.01 else 999.0
        stockout_date = (
            (ref_date + timedelta(days=int(math.floor(days_of_supply)))).isoformat()
            if days_of_supply < 180
            else None
        )

        # Target 30-day cycle stock + safety stock
        target_stock = math.ceil(effective_daily * (lead + 30.0) + safety_stock)
        raw_need = max(0, target_stock - net_position)
        moq = max(1, int(row["moq"]))
        suggested_qty = 0
        if net_position <= rop or days_of_supply <= (lead + 10):
            suggested_qty = max(moq, int(math.ceil(raw_need / moq) * moq)) if raw_need > 0 else moq

        unit_cost = int(row["unit_cost_vnd"])
        unit_price = int(row["unit_price_vnd"])
        unit_margin = max(0, unit_price - unit_cost)
        inventory_value = on_hand * unit_cost

        is_dead_stock = days_of_supply >= 120.0 and int(row["units_30d"]) <= 15
        if days_of_supply <= lead:
            risk_status = "STOCKOUT_IMMINENT"
        elif net_position <= rop:
            risk_status = "REORDER_NOW"
        elif is_dead_stock:
            risk_status = "DEAD_STOCK_TRAP"
        else:
            risk_status = "HEALTHY"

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
                "demand_cv": round(cv, 3),
                "safety_stock": safety_stock,
                "reorder_point": rop,
                "days_of_supply": days_of_supply,
                "projected_stockout_date": stockout_date,
                "suggested_order_qty": suggested_qty,
                "suggested_po_cost_vnd": suggested_qty * unit_cost,
                "inventory_value_vnd": inventory_value,
                "risk_status": risk_status,
            }
        )

    total_inv_value = sum(x["inventory_value_vnd"] for x in enriched)
    dead_stock_value = sum(x["inventory_value_vnd"] for x in enriched if x["risk_status"] == "DEAD_STOCK_TRAP")
    imminent_cnt = sum(1 for x in enriched if x["risk_status"] == "STOCKOUT_IMMINENT")
    reorder_cnt = sum(1 for x in enriched if x["risk_status"] == "REORDER_NOW")

    return {
        "summary": {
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
    Prioritizes urgent SKUs by urgency multiplier * gross-margin-ROI per VND of working capital,
    fitting full or MOQ-aligned partial replenishment lots inside the CFO's cash ceiling.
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
