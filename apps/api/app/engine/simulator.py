from __future__ import annotations

import math
from typing import Any, Dict, List

from app.engine.analytics import SERVICE_LEVEL_Z, optimize_purchase_orders


def simulate_supply_shock(
    enriched_skus: List[Dict[str, Any]],
    lead_time_multiplier: float = 1.5,
    demand_multiplier: float = 1.3,
    cash_budget_vnd: int = 800_000_000,
) -> Dict[str, Any]:
    """
    What-If supply-chain stress simulator:
    Applies supplier lead-time expansion (e.g. port congestion 1.5x) and demand surge
    (e.g. peak campaign 1.3x) across all SKUs, computing incremental safety stock,
    newly endangered SKUs, and CFO working-capital shock.
    """
    lt_mult = max(0.5, min(3.0, float(lead_time_multiplier)))
    dm_mult = max(0.5, min(3.0, float(demand_multiplier)))

    baseline_imminent = sum(1 for s in enriched_skus if s["risk_status"] == "STOCKOUT_IMMINENT")
    baseline_safety_units = sum(int(s["safety_stock"]) for s in enriched_skus)
    baseline_po_need = sum(int(s["suggested_po_cost_vnd"]) for s in enriched_skus)

    shocked_skus: List[Dict[str, Any]] = []
    escalations: List[Dict[str, Any]] = []

    for sku in enriched_skus:
        abc = sku["abc_class"]
        z = SERVICE_LEVEL_Z.get(abc, 1.65)

        eff_d = round(float(sku["effective_daily_demand"]) * dm_mult, 2)
        std_d = float(sku["demand_cv"]) * eff_d if float(sku["demand_cv"]) < 9.0 else 0.0
        lead = round(float(sku["lead_time_days"]) * lt_mult, 1)
        lead_std = round(float(sku["lead_time_std_days"]) * lt_mult, 2)

        safety_stock = math.ceil(
            z * math.sqrt(max(0.0, lead * (std_d ** 2) + (eff_d ** 2) * (lead_std ** 2)))
        )
        rop = math.ceil(eff_d * lead + safety_stock)
        on_hand = int(sku["on_hand_qty"])
        on_order = int(sku["on_order_qty"])
        net_pos = on_hand + on_order
        dos = round(on_hand / eff_d, 1) if eff_d > 0.01 else 999.0

        target_stock = math.ceil(eff_d * (lead + 30.0) + safety_stock)
        raw_need = max(0, target_stock - net_pos)
        moq = max(1, int(sku["moq"]))
        suggested_qty = 0
        if net_pos <= rop or dos <= (lead + 10):
            suggested_qty = max(moq, int(math.ceil(raw_need / moq) * moq)) if raw_need > 0 else moq

        if dos <= lead:
            shocked_risk = "STOCKOUT_IMMINENT"
        elif net_pos <= rop:
            shocked_risk = "REORDER_NOW"
        elif sku["risk_status"] == "DEAD_STOCK_TRAP" and dos >= 120.0:
            shocked_risk = "DEAD_STOCK_TRAP"
        else:
            shocked_risk = "HEALTHY"

        unit_cost = int(sku["unit_cost_vnd"])
        shocked_po_cost = suggested_qty * unit_cost

        updated = dict(sku)
        updated.update(
            {
                "lead_time_days": lead,
                "lead_time_std_days": lead_std,
                "effective_daily_demand": eff_d,
                "safety_stock": safety_stock,
                "reorder_point": rop,
                "days_of_supply": dos,
                "suggested_order_qty": suggested_qty,
                "suggested_po_cost_vnd": shocked_po_cost,
                "risk_status": shocked_risk,
            }
        )
        shocked_skus.append(updated)

        if shocked_risk != sku["risk_status"] or shocked_po_cost > int(sku["suggested_po_cost_vnd"]):
            escalations.append(
                {
                    "sku_id": int(sku["id"]),
                    "sku_code": sku["sku_code"],
                    "name": sku["name"],
                    "abc_xyz": sku["abc_xyz"],
                    "baseline_risk": sku["risk_status"],
                    "shocked_risk": shocked_risk,
                    "baseline_dos": sku["days_of_supply"],
                    "shocked_dos": dos,
                    "delta_safety_stock": safety_stock - int(sku["safety_stock"]),
                    "delta_po_cost_vnd": shocked_po_cost - int(sku["suggested_po_cost_vnd"]),
                }
            )

    shocked_imminent = sum(1 for s in shocked_skus if s["risk_status"] == "STOCKOUT_IMMINENT")
    shocked_safety_units = sum(int(s["safety_stock"]) for s in shocked_skus)
    shocked_po_need = sum(int(s["suggested_po_cost_vnd"]) for s in shocked_skus)
    shocked_po_plan = optimize_purchase_orders(shocked_skus, cash_budget_vnd)

    escalations.sort(key=lambda x: (-x["delta_po_cost_vnd"], x["sku_code"]))

    return {
        "scenario": {
            "lead_time_multiplier": lt_mult,
            "demand_multiplier": dm_mult,
            "cash_budget_vnd": int(cash_budget_vnd),
        },
        "impact": {
            "baseline_stockout_imminent": baseline_imminent,
            "shocked_stockout_imminent": shocked_imminent,
            "delta_stockout_imminent": shocked_imminent - baseline_imminent,
            "baseline_safety_stock_units": baseline_safety_units,
            "shocked_safety_stock_units": shocked_safety_units,
            "delta_safety_stock_units": shocked_safety_units - baseline_safety_units,
            "baseline_po_need_vnd": baseline_po_need,
            "shocked_po_need_vnd": shocked_po_need,
            "delta_cash_shock_vnd": shocked_po_need - baseline_po_need,
            "shocked_deferred_count": len(shocked_po_plan["deferred_skus"]),
        },
        "affected_skus": escalations,
    }
