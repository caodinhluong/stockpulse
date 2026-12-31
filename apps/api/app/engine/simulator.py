from __future__ import annotations

from typing import Any, Dict, List

from app.engine.analytics import SERVICE_LEVEL_Z, optimize_purchase_orders, replenishment


def simulate_supply_shock(
    enriched_skus: List[Dict[str, Any]],
    lead_time_multiplier: float = 1.5,
    demand_multiplier: float = 1.3,
    cash_budget_vnd: int = 800_000_000,
) -> Dict[str, Any]:
    """
    What-If supply-chain stress simulator:
    Applies supplier lead-time expansion (e.g. port congestion 1.5x) and demand surge
    (e.g. peak campaign 1.3x) across all SKUs, orders on their way included, computing incremental safety stock,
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
        eff_d = round(float(sku["effective_daily_demand"]) * dm_mult, 2)
        lead = float(sku["lead_time_days"]) * lt_mult
        lead_std = float(sku["lead_time_std_days"]) * lt_mult
        plan = replenishment(
            z=SERVICE_LEVEL_Z[sku["abc_class"]],
            daily=eff_d,
            daily_std=float(sku["std_daily_demand"]) * dm_mult,
            units_30d=float(sku["units_30d"]) * dm_mult,
            lead=lead,
            lead_std=lead_std,
            on_hand=int(sku["on_hand_qty"]),
            on_order=int(sku["on_order_qty"]),
            moq=int(sku["moq"]),
            arrivals=[(a["days_ahead"] * lt_mult, a["units"]) for a in sku["arrivals"]],
        )
        shocked_risk = plan["risk_status"]
        unit_cost = int(sku["unit_cost_vnd"])
        shocked_po_cost = plan["suggested_order_qty"] * unit_cost

        updated = dict(sku)
        updated.update(
            {
                "lead_time_days": lead,
                "lead_time_std_days": lead_std,
                "effective_daily_demand": eff_d,
                **plan,
                "suggested_po_cost_vnd": shocked_po_cost,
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
                    "shocked_dos": plan["days_of_supply"],
                    "delta_safety_stock": plan["safety_stock"] - int(sku["safety_stock"]),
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
