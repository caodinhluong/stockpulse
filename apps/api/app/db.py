from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
import math
import os
import random
import time
from typing import Any, Dict, Iterator, List

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://stockpulse:stockpulse_dev@localhost:5441/stockpulse",
)
AUTO_SEED = os.getenv("AUTO_SEED", "true").lower() == "true"


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(retries: int = 20, delay_sec: float = 1.0) -> None:
    last_err: Exception | None = None
    for _ in range(retries):
        try:
            with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
                conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
            break
        except Exception as exc:
            last_err = exc
            time.sleep(delay_sec)
    else:
        raise RuntimeError(f"Could not connect to TimescaleDB: {last_err}")

    ddl = """
    CREATE TABLE IF NOT EXISTS skus (
        id SERIAL PRIMARY KEY,
        sku_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        supplier_name TEXT NOT NULL,
        unit_cost_vnd BIGINT NOT NULL,
        unit_price_vnd BIGINT NOT NULL,
        on_hand_qty INT NOT NULL DEFAULT 0,
        on_order_qty INT NOT NULL DEFAULT 0,
        moq INT NOT NULL DEFAULT 10,
        lead_time_days REAL NOT NULL DEFAULT 7.0,
        lead_time_std_days REAL NOT NULL DEFAULT 1.5,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS sales_daily (
        sale_date DATE NOT NULL,
        sku_id INT NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
        units_sold INT NOT NULL CHECK (units_sold >= 0),
        PRIMARY KEY (sale_date, sku_id)
    );

    SELECT create_hypertable('sales_daily', 'sale_date', if_not_exists => TRUE);
    CREATE INDEX IF NOT EXISTS idx_sales_daily_sku_date ON sales_daily (sku_id, sale_date DESC);
    """

    with get_conn() as conn:
        conn.execute(ddl)


SEED_SKUS: List[Dict[str, Any]] = [
    # Class A — High revenue drivers (some imminent stockout!)
    {
        "sku_code": "SKU-EL-001",
        "name": "GaN 100W 4-Port USB-C Charger Pro",
        "category": "Electronics",
        "supplier_name": "Shenzhen PowerCore Co.",
        "unit_cost_vnd": 420000,
        "unit_price_vnd": 790000,
        "on_hand_qty": 165,  # ~5.5 days left vs 10d lead -> STOCKOUT_IMMINENT!
        "on_order_qty": 0,
        "moq": 50,
        "lead_time_days": 10.0,
        "lead_time_std_days": 2.0,
        "profile": ("steady_grow", 26.0, 0.04, 3.0),
    },
    {
        "sku_code": "SKU-EL-002",
        "name": "ANC Wireless Earbuds Studio X2",
        "category": "Electronics",
        "supplier_name": "AcoustiTech VN",
        "unit_cost_vnd": 890000,
        "unit_price_vnd": 1590000,
        "on_hand_qty": 195,  # ~12 days left -> REORDER_NOW
        "on_order_qty": 0,
        "moq": 30,
        "lead_time_days": 12.0,
        "lead_time_std_days": 2.5,
        "profile": ("seasonal_med", 14.0, 0.02, 4.0),
    },
    {
        "sku_code": "SKU-HM-003",
        "name": "HEPA-13 Smart Air Purifier S5",
        "category": "Smart Home",
        "supplier_name": "AeroPure Korea",
        "unit_cost_vnd": 1650000,
        "unit_price_vnd": 2750000,
        "on_hand_qty": 48,  # ~6 days left vs 14d lead -> STOCKOUT_IMMINENT!
        "on_order_qty": 0,
        "moq": 20,
        "lead_time_days": 14.0,
        "lead_time_std_days": 3.0,
        "profile": ("seasonal_med", 7.5, 0.015, 2.2),
    },
    {
        "sku_code": "SKU-PC-004",
        "name": "Mechanical Low-Profile Keyboard 75%",
        "category": "Peripherals",
        "supplier_name": "KeyCraft Taiwan",
        "unit_cost_vnd": 1120000,
        "unit_price_vnd": 1950000,
        "on_hand_qty": 320,  # Healthy stock
        "on_order_qty": 40,
        "moq": 25,
        "lead_time_days": 9.0,
        "lead_time_std_days": 1.5,
        "profile": ("steady_grow", 8.5, 0.01, 1.4),
    },
    # Class B — Mid revenue, mixed volatility
    {
        "sku_code": "SKU-AC-005",
        "name": "Thunderbolt 4 Braided Cable 2m",
        "category": "Accessories",
        "supplier_name": "Shenzhen PowerCore Co.",
        "unit_cost_vnd": 145000,
        "unit_price_vnd": 340000,
        "on_hand_qty": 95,  # ~5 days left -> STOCKOUT_IMMINENT!
        "on_order_qty": 0,
        "moq": 100,
        "lead_time_days": 8.0,
        "lead_time_std_days": 1.5,
        "profile": ("steady_grow", 17.0, 0.02, 2.2),
    },
    {
        "sku_code": "SKU-HM-006",
        "name": "Replacement HEPA-13 Filter Twin Pack",
        "category": "Smart Home",
        "supplier_name": "AeroPure Korea",
        "unit_cost_vnd": 260000,
        "unit_price_vnd": 520000,
        "on_hand_qty": 420,
        "on_order_qty": 0,
        "moq": 40,
        "lead_time_days": 10.0,
        "lead_time_std_days": 2.0,
        "profile": ("steady_grow", 11.0, 0.01, 1.6),
    },
    {
        "sku_code": "SKU-PC-007",
        "name": "Ergonomic Vertical Wireless Mouse M4",
        "category": "Peripherals",
        "supplier_name": "KeyCraft Taiwan",
        "unit_cost_vnd": 380000,
        "unit_price_vnd": 720000,
        "on_hand_qty": 92,  # REORDER_NOW
        "on_order_qty": 0,
        "moq": 30,
        "lead_time_days": 10.0,
        "lead_time_std_days": 2.0,
        "profile": ("volatile", 7.2, 0.0, 4.5),
    },
    {
        "sku_code": "SKU-AC-008",
        "name": "Aluminum Magnetic Laptop Stand Pro",
        "category": "Accessories",
        "supplier_name": "VinaMetal CNC",
        "unit_cost_vnd": 240000,
        "unit_price_vnd": 490000,
        "on_hand_qty": 310,
        "on_order_qty": 0,
        "moq": 25,
        "lead_time_days": 5.0,
        "lead_time_std_days": 1.0,
        "profile": ("seasonal_med", 6.0, 0.0, 2.1),
    },
    # Class C — Low velocity / intermittent / Dead-Stock Capital Traps!
    {
        "sku_code": "SKU-SP-009",
        "name": "4K Capture Card PCIe Internal (Pro)",
        "category": "Specialty",
        "supplier_name": "StreamGear SG",
        "unit_cost_vnd": 1480000,
        "unit_price_vnd": 2150000,
        "on_hand_qty": 85,  # ~200+ days of supply -> DEAD_STOCK_TRAP (125M VND tied up!)
        "on_order_qty": 0,
        "moq": 10,
        "lead_time_days": 14.0,
        "lead_time_std_days": 3.0,
        "profile": ("intermittent", 2.2, 0.0, 0.72),
    },
    {
        "sku_code": "SKU-SP-010",
        "name": "Colorimeter Display Calibration Puck",
        "category": "Specialty",
        "supplier_name": "StreamGear SG",
        "unit_cost_vnd": 1150000,
        "unit_price_vnd": 1680000,
        "on_hand_qty": 54,  # DEAD_STOCK_TRAP
        "on_order_qty": 0,
        "moq": 5,
        "lead_time_days": 14.0,
        "lead_time_std_days": 2.5,
        "profile": ("intermittent", 1.5, 0.0, 0.80),
    },
    {
        "sku_code": "SKU-AC-011",
        "name": "Screen Cleaning Microfiber Kit",
        "category": "Accessories",
        "supplier_name": "VinaMetal CNC",
        "unit_cost_vnd": 35000,
        "unit_price_vnd": 95000,
        "on_hand_qty": 120,  # REORDER_NOW (low cost, fast C-class)
        "on_order_qty": 0,
        "moq": 100,
        "lead_time_days": 5.0,
        "lead_time_std_days": 1.0,
        "profile": ("steady_grow", 13.0, 0.01, 1.9),
    },
    {
        "sku_code": "SKU-AC-012",
        "name": "Vintage Leather Sleeve 13-inch (Discontinued)",
        "category": "Accessories",
        "supplier_name": "Saigon Craft Goods",
        "unit_cost_vnd": 390000,
        "unit_price_vnd": 690000,
        "on_hand_qty": 110,  # DEAD_STOCK_TRAP
        "on_order_qty": 0,
        "moq": 20,
        "lead_time_days": 7.0,
        "lead_time_std_days": 1.0,
        "profile": ("intermittent", 1.2, 0.0, 0.84),
    },
]


def seed_demo_data() -> None:
    if not AUTO_SEED:
        return

    with get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) AS cnt FROM skus").fetchone()
        if cnt and int(cnt["cnt"]) > 0:
            return

        rng = random.Random(20261222)
        today = date.today()
        start_day = today - timedelta(days=179)

        for sku in SEED_SKUS:
            row = conn.execute(
                """
                INSERT INTO skus (
                    sku_code, name, category, supplier_name,
                    unit_cost_vnd, unit_price_vnd, on_hand_qty, on_order_qty,
                    moq, lead_time_days, lead_time_std_days
                )
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id
                """,
                (
                    sku["sku_code"],
                    sku["name"],
                    sku["category"],
                    sku["supplier_name"],
                    sku["unit_cost_vnd"],
                    sku["unit_price_vnd"],
                    sku["on_hand_qty"],
                    sku["on_order_qty"],
                    sku["moq"],
                    sku["lead_time_days"],
                    sku["lead_time_std_days"],
                ),
            ).fetchone()
            sku_id = int(row["id"])

            kind, base_d, slope, param = sku["profile"]
            batch = []
            for d_idx in range(180):
                dt = start_day + timedelta(days=d_idx)
                dow = dt.weekday()  # 0=Mon..6=Sun
                weekend_boost = 1.22 if dow in (5, 6) else (0.88 if dow == 0 else 1.0)

                if kind == "steady_grow":
                    mu = (base_d + slope * d_idx) * weekend_boost
                    qty = max(0, int(round(rng.gauss(mu, param))))
                elif kind == "seasonal_med":
                    wave = 1.0 + 0.18 * math.sin(2.0 * math.pi * d_idx / 30.0)
                    mu = (base_d + slope * d_idx) * weekend_boost * wave
                    qty = max(0, int(round(rng.gauss(mu, param))))
                elif kind == "volatile":
                    spike = 2.4 if rng.random() < 0.08 else 1.0
                    mu = base_d * weekend_boost * spike
                    qty = max(0, int(round(rng.gauss(mu, param))))
                else:  # intermittent (zero_prob = param)
                    if rng.random() < param:
                        qty = 0
                    else:
                        qty = max(1, int(round(rng.expovariate(1.0 / base_d))))

                batch.append((dt, sku_id, qty))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO sales_daily (sale_date, sku_id, units_sold) VALUES (%s, %s, %s)",
                    batch,
                )
