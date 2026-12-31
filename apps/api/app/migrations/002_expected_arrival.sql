-- When an approved order should arrive. Orders already on their way get the usual lead time from their approval.
ALTER TABLE purchase_orders ADD COLUMN expected_arrival_date DATE;

UPDATE purchase_orders po
SET expected_arrival_date = (po.approved_at AT TIME ZONE current_setting('stockpulse.timezone'))::date + lead.days
FROM (
    SELECT i.po_id, CEIL(MAX(s.lead_time_days))::int AS days
    FROM purchase_order_items i JOIN skus s ON s.id = i.sku_id
    GROUP BY i.po_id
) lead
WHERE lead.po_id = po.id AND po.status = 'APPROVED';
