from __future__ import annotations

import os
import secrets

import pytest

os.environ.setdefault("JWT_SECRET", secrets.token_hex(32))
os.environ.setdefault("AUTO_SEED", "true")

from app.db import get_conn, reset_and_reseed  # noqa: E402
from app.main import login_limiter  # noqa: E402


@pytest.fixture
def fresh_database():
    """
    Wipes and seeds the database named by DATABASE_URL, whose name has to end in _test. There is no
    way to skip: without a database these tests fail. Afterwards every SKU's ledger must add up to its stock.
    """
    reset_and_reseed()
    login_limiter.reset()
    yield
    with get_conn() as conn:
        off = conn.execute(
            """
            SELECT s.sku_code, s.on_hand_qty, s.on_order_qty,
                   COALESCE(SUM(m.delta_on_hand), 0) AS ledger_on_hand,
                   COALESCE(SUM(m.delta_on_order), 0) AS ledger_on_order
            FROM skus s LEFT JOIN inventory_movements m ON m.sku_id = s.id
            GROUP BY s.id
            HAVING s.on_hand_qty <> COALESCE(SUM(m.delta_on_hand), 0)
                OR s.on_order_qty <> COALESCE(SUM(m.delta_on_order), 0)
            """
        ).fetchall()
    assert off == []
