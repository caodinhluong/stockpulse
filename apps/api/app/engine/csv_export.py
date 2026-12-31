from __future__ import annotations

from typing import Any, Dict, Iterable


def escape_csv_cell(raw: Any) -> str:
    """RFC 4180 CSV cell escaping with spreadsheet formula-injection neutralization."""
    s = "" if raw is None else str(raw)
    if s:
        first = s[0]
        formula_risk = first in ("=", "+", "@", "\t", "\r")
        if first == "-":
            try:
                float(s)
            except ValueError:
                formula_risk = True
        if formula_risk:
            s = "'" + s
    if any(ch in s for ch in (",", '"', "\n", "\r")):
        return '"' + s.replace('"', '""') + '"'
    return s


def export_skus_csv(enriched_skus: Iterable[Dict[str, Any]]) -> str:
    lines = [
        "sku_code,name,category,supplier_name,abc_xyz,risk_status,on_hand_qty,on_order_qty,reorder_point,safety_stock,days_of_supply,unit_cost_vnd,unit_price_vnd,suggested_order_qty,suggested_po_cost_vnd"
    ]
    for s in enriched_skus:
        cols = [
            escape_csv_cell(s.get("sku_code")),
            escape_csv_cell(s.get("name")),
            escape_csv_cell(s.get("category")),
            escape_csv_cell(s.get("supplier_name")),
            escape_csv_cell(s.get("abc_xyz")),
            escape_csv_cell(s.get("risk_status")),
            escape_csv_cell(s.get("on_hand_qty")),
            escape_csv_cell(s.get("on_order_qty")),
            escape_csv_cell(s.get("reorder_point")),
            escape_csv_cell(s.get("safety_stock")),
            escape_csv_cell(s.get("days_of_supply")),
            escape_csv_cell(s.get("unit_cost_vnd")),
            escape_csv_cell(s.get("unit_price_vnd")),
            escape_csv_cell(s.get("suggested_order_qty")),
            escape_csv_cell(s.get("suggested_po_cost_vnd")),
        ]
        lines.append(",".join(cols))
    return "\r\n".join(lines) + "\r\n"


def export_purchase_orders_csv(orders: Iterable[Dict[str, Any]]) -> str:
    lines = [
        "po_code,supplier_name,status,total_units,total_cost_vnd,created_by,approved_by,created_at,received_at,expected_arrival_date,received_units,closed_by,close_reason"
    ]
    for po in orders:
        cols = [
            escape_csv_cell(po.get("po_code")),
            escape_csv_cell(po.get("supplier_name")),
            escape_csv_cell(po.get("status")),
            escape_csv_cell(po.get("total_units")),
            escape_csv_cell(po.get("total_cost_vnd")),
            escape_csv_cell(po.get("created_by")),
            escape_csv_cell(po.get("approved_by") or ""),
            escape_csv_cell(po.get("created_at")),
            escape_csv_cell(po.get("received_at") or ""),
            escape_csv_cell(po.get("expected_arrival_date") or ""),
            escape_csv_cell(po.get("received_units")),
            escape_csv_cell(po.get("closed_by") or ""),
            escape_csv_cell(po.get("close_reason")),
        ]
        lines.append(",".join(cols))
    return "\r\n".join(lines) + "\r\n"
