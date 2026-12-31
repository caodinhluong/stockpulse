from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from functools import lru_cache
import math
import os
from pathlib import Path
import random
import time
from typing import Any, Dict, Iterator, List

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from app.business_day import business_timezone, business_today
from app.engine.auth import hash_password

# Published in the README, so they only ever work while demo data is switched on.
DEMO_USERS = {
    "admin@stockpulse.dev": ("Nguyen Hoang Nam (Supply Director / CFO)", "SUPPLY_ADMIN", "Admin@2026"),
    "planner@stockpulse.dev": ("Tran Minh Anh (Demand Planner)", "PLANNER", "Planner@2026"),
    "viewer@stockpulse.dev": ("Le Gia Khanh (Executive Auditor)", "VIEWER", "Viewer@2026"),
}


@lru_cache
def _demo_password_hash(email: str) -> str:
    return hash_password(DEMO_USERS[email][2])


def get_database_url() -> str:
    return os.getenv(
        "DATABASE_URL",
        "postgresql://stockpulse:stockpulse_dev@localhost:5441/stockpulse",
    )


def auto_seed_enabled() -> bool:
    return os.getenv("AUTO_SEED", "false").lower() == "true"


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(get_database_url(), row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


MIGRATIONS = Path(__file__).with_name("migrations")


def _one_process_at_a_time(conn: psycopg.Connection) -> None:
    """Until the transaction ends. Several API processes may be starting together."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('stockpulse-schema'))")


def migrate(conn: psycopg.Connection) -> None:
    """Runs the numbered files that this database has not had yet. All of them take effect, or none."""
    _one_process_at_a_time(conn)
    # For files that need to know which day a moment belongs to
    conn.execute("SELECT set_config('stockpulse.timezone', %s, true)", (str(business_timezone()),))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
    )
    applied = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
    for file in sorted(MIGRATIONS.glob("*.sql")):
        if file.name not in applied:
            conn.execute(file.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (file.name,))


def init_db(retries: int = 20, delay_sec: float = 1.0) -> None:
    last_err: Exception | None = None
    db_url = get_database_url()
    for _ in range(retries):
        try:
            with psycopg.connect(db_url, autocommit=True) as conn:
                conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
            break
        except Exception as exc:
            last_err = exc
            time.sleep(delay_sec)
    else:
        raise RuntimeError(f"Could not connect to TimescaleDB: {last_err}")

    with get_conn() as conn:
        migrate(conn)


SEED_SKUS: List[Dict[str, Any]] = [
    {
        "sku_code": "SKU-EL-001",
        "name": "GaN 100W 4-Port USB-C Charger Pro",
        "category": "Electronics",
        "supplier_name": "Shenzhen PowerCore Co.",
        "unit_cost_vnd": 420000,
        "unit_price_vnd": 790000,
        "on_hand_qty": 165,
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
        "on_hand_qty": 195,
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
        "on_hand_qty": 48,
        "on_order_qty": 20,  # Linked to seeded SUBMITTED PO-2026-0002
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
        "on_hand_qty": 320,
        "on_order_qty": 40,  # Linked to seeded APPROVED PO-2026-0001
        "moq": 25,
        "lead_time_days": 9.0,
        "lead_time_std_days": 1.5,
        "profile": ("steady_grow", 8.5, 0.01, 1.4),
    },
    {
        "sku_code": "SKU-AC-005",
        "name": "Thunderbolt 4 Braided Cable 2m",
        "category": "Accessories",
        "supplier_name": "Shenzhen PowerCore Co.",
        "unit_cost_vnd": 145000,
        "unit_price_vnd": 340000,
        "on_hand_qty": 95,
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
        "on_hand_qty": 92,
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
    {
        "sku_code": "SKU-SP-009",
        "name": "4K Capture Card PCIe Internal (Pro)",
        "category": "Specialty",
        "supplier_name": "StreamGear SG",
        "unit_cost_vnd": 1480000,
        "unit_price_vnd": 2150000,
        "on_hand_qty": 85,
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
        "on_hand_qty": 54,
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
        "on_hand_qty": 120,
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
        "on_hand_qty": 110,
        "on_order_qty": 0,
        "moq": 20,
        "lead_time_days": 7.0,
        "lead_time_std_days": 1.0,
        "profile": ("intermittent", 1.2, 0.0, 0.84),
    },
]


def seed_demo_data(force: bool = False) -> None:
    if not force and not auto_seed_enabled():
        return

    with get_conn() as conn:
        _one_process_at_a_time(conn)
        # 1. Seed 3-tier supply chain RBAC accounts idempotently
        u_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        if not u_cnt or int(u_cnt["cnt"]) == 0:
            demo_users = [
                (email, full_name, role, _demo_password_hash(email))
                for email, (full_name, role, _password) in DEMO_USERS.items()
            ]
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO users (email, full_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                    demo_users,
                )

        cnt = conn.execute("SELECT COUNT(*) AS cnt FROM skus").fetchone()
        if cnt and int(cnt["cnt"]) > 0:
            return

        rng = random.Random(20261222)
        today = business_today()
        start_day = today - timedelta(days=179)

        sku_ids_by_code: Dict[str, int] = {}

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
            sku_ids_by_code[sku["sku_code"]] = sku_id
            conn.execute(
                """
                INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
                VALUES (%s, 'OPENING_BALANCE', %s, %s, 'system', 'Demo data')
                """,
                (sku_id, sku["on_hand_qty"], sku["on_order_qty"]),
            )

            kind, base_d, slope, param = sku["profile"]
            batch = []
            for d_idx in range(180):
                dt = start_day + timedelta(days=d_idx)
                dow = dt.weekday()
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
                else:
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

        # 2. Seed 2 initial Purchase Orders (1 APPROVED ready to receive, 1 SUBMITTED awaiting CFO approval)
        po1 = conn.execute(
            """
            INSERT INTO purchase_orders (
                po_code, supplier_name, status, total_units, total_cost_vnd,
                notes, created_by, approved_by, approved_at, expected_arrival_date
            )
            VALUES ('PO-2026-0001', 'KeyCraft Taiwan', 'APPROVED', 40, 44800000,
                    'Scheduled Q4 keyboard restock — ready for warehouse receipt.',
                    'planner@stockpulse.dev', 'admin@stockpulse.dev', NOW(), %s)
            RETURNING id
            """,
            (today + timedelta(days=9),),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO purchase_order_items (po_id, sku_id, sku_code, sku_name, ordered_qty, unit_cost_vnd, subtotal_vnd)
            VALUES (%s, %s, 'SKU-PC-004', 'Mechanical Low-Profile Keyboard 75%%', 40, 1120000, 44800000)
            """,
            (po1["id"], sku_ids_by_code["SKU-PC-004"]),
        )

        po2 = conn.execute(
            """
            INSERT INTO purchase_orders (
                po_code, supplier_name, status, total_units, total_cost_vnd,
                notes, created_by
            )
            VALUES ('PO-2026-0002', 'AeroPure Korea', 'SUBMITTED', 20, 33000000,
                    'Urgent HEPA-13 purifier replenishment awaiting CFO budget approval.',
                    'planner@stockpulse.dev')
            RETURNING id
            """
        ).fetchone()
        conn.execute(
            """
            INSERT INTO purchase_order_items (po_id, sku_id, sku_code, sku_name, ordered_qty, unit_cost_vnd, subtotal_vnd)
            VALUES (%s, %s, 'SKU-HM-003', 'HEPA-13 Smart Air Purifier S5', 20, 1650000, 33000000)
            """,
            (po2["id"], sku_ids_by_code["SKU-HM-003"]),
        )

        conn.execute(
            """
            INSERT INTO audit_logs (actor_email, actor_role, action, entity_id, summary)
            VALUES ('admin@stockpulse.dev', 'SUPPLY_ADMIN', 'SYSTEM_SEED', 'STOCKPULSE-V2',
                    'Seeded 12 SKUs, 2,160 TimescaleDB daily sales points, and 2 active purchase orders.')
            """
        )


def reset_and_reseed() -> None:
    """Wipe everything and seed again. For tests, so it refuses any database not named for them."""
    name = str(conninfo_to_dict(get_database_url()).get("dbname", ""))
    if not name.endswith("_test"):
        raise RuntimeError(f"Refusing to wipe database '{name}': its name does not end in '_test'.")
    init_db(retries=5, delay_sec=0.5)
    with get_conn() as conn:
        conn.execute(
            """
            TRUNCATE TABLE
                audit_logs,
                budgets,
                idempotency_keys,
                inventory_movements,
                purchase_order_items,
                purchase_orders,
                sales_daily,
                skus,
                users
            RESTART IDENTITY CASCADE;
            ALTER SEQUENCE po_code_seq RESTART WITH 1000;
            """
        )
    seed_demo_data(force=True)
