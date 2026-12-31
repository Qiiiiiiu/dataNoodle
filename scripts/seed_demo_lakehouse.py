"""Seed a local DuckDB mock Lakehouse with realistic e-commerce tables and fault scenarios.

Scenarios:
- healthy: Fresh data (within 1h), clean PKs, valid amounts.
- stale: Data stops 48 hours ago (triggers Freshness SLA WARNING).
- duplicate_pk: Injects duplicate order_id rows (triggers Trust Gate BLOCKED).
- null_spike: Injects null & negative pay_amount anomalies (triggers WARNING/BLOCKED).
- business_drop: Clean data quality, but East China + Digital Electronics drops sharply
  in the latest 2 days (prepares realistic signal for Phase 4 RCA).
"""

from __future__ import annotations

import argparse
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

SCENARIOS = ("healthy", "stale", "duplicate_pk", "null_spike", "business_drop")

REGIONS = [
    (1, "EAST_CHINA", "华东", "一线"),
    (2, "SOUTH_CHINA", "华南", "一线"),
    (3, "NORTH_CHINA", "华北", "新一线"),
    (4, "SOUTHWEST", "西南", "二线"),
]

PRODUCTS = [
    (101, "SKU-DIG-01", "无线降噪耳机 Pro", "数码电子", "AeroSound", 1499.0),
    (102, "SKU-DIG-02", "轻薄平板电脑 11寸", "数码电子", "NovaTech", 2899.0),
    (103, "SKU-DIG-03", "机械键盘 75%", "数码电子", "KeyCraft", 599.0),
    (201, "SKU-APP-01", "智能扫拖机器人", "家用电器", "CleanBot", 2199.0),
    (202, "SKU-APP-02", "高速吹风机", "家用电器", "WindFlow", 499.0),
    (203, "SKU-APP-03", "空气炸锅 5L", "家用电器", "ChefLite", 369.0),
    (301, "SKU-FAS-01", "防风冲锋衣", "服饰鞋包", "PeakWear", 689.0),
    (302, "SKU-FAS-02", "轻量慢跑鞋", "服饰鞋包", "StrideX", 459.0),
    (401, "SKU-BEA-01", "修护精华液 50ml", "美妆个护", "LumiSkin", 329.0),
    (402, "SKU-BEA-02", "温和洁面乳", "美妆个护", "LumiSkin", 129.0),
    (501, "SKU-FOO-01", "精品手冲咖啡豆", "食品生鲜", "RoastLab", 118.0),
    (502, "SKU-FOO-02", "有机坚果礼盒", "食品生鲜", "NutriBox", 168.0),
]

CHANNELS = ["微信小程序", "App", "H5", "抖音小店"]
CHANNEL_WEIGHTS = [0.42, 0.30, 0.13, 0.15]

ORDER_STATUSES = ["COMPLETED", "PAID", "REFUNDED", "CANCELLED"]
STATUS_WEIGHTS = [0.68, 0.17, 0.09, 0.06]

USER_SEGMENTS = ["VIP", "高活跃", "普通", "新客"]
SEGMENT_WEIGHTS = [0.12, 0.28, 0.40, 0.20]


def seed_lakehouse(
    output_path: Path,
    scenario: str = "healthy",
    days: int = 30,
    orders_per_day: int = 200,
    seed: int = 42,
    reference_time: datetime | None = None,
) -> dict[str, int | str]:
    """Generate the demo DuckDB database file for the specified scenario."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unsupported scenario '{scenario}'. Choose from {SCENARIOS}.")

    rng = random.Random(seed)
    now = reference_time or datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    latest_ts = now - timedelta(hours=48 if scenario == "stale" else 1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()

    wal_path = Path(f"{output_path}.wal")
    if wal_path.exists():
        wal_path.unlink()

    con = duckdb.connect(str(output_path))
    try:
        con.execute(
            """
            CREATE TABLE dim_regions (
                region_id INTEGER PRIMARY KEY,
                region_code VARCHAR NOT NULL,
                region_name VARCHAR NOT NULL,
                city_tier VARCHAR NOT NULL,
                updated_at TIMESTAMP NOT NULL
            );

            CREATE TABLE dim_products (
                product_id INTEGER PRIMARY KEY,
                sku_code VARCHAR NOT NULL,
                product_name VARCHAR NOT NULL,
                product_category VARCHAR NOT NULL,
                brand VARCHAR NOT NULL,
                unit_price DOUBLE NOT NULL,
                updated_at TIMESTAMP NOT NULL
            );

            CREATE TABLE dim_users (
                user_id INTEGER PRIMARY KEY,
                user_segment VARCHAR NOT NULL,
                customer_phone VARCHAR NOT NULL,
                customer_email VARCHAR NOT NULL,
                is_test_user BOOLEAN NOT NULL,
                registered_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL
            );

            CREATE TABLE dwd_orders (
                order_id VARCHAR NOT NULL,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                region_id INTEGER NOT NULL,
                channel VARCHAR NOT NULL,
                order_status VARCHAR NOT NULL,
                quantity INTEGER NOT NULL,
                pay_amount DOUBLE,
                discount_amount DOUBLE NOT NULL,
                is_test_user BOOLEAN NOT NULL,
                created_at TIMESTAMP NOT NULL,
                order_date DATE NOT NULL
            );
            """
        )

        # Seed dim_regions
        region_rows = [(*row, latest_ts) for row in REGIONS]
        con.executemany(
            "INSERT INTO dim_regions VALUES (?, ?, ?, ?, ?)",
            region_rows,
        )

        # Seed dim_products
        product_rows = [(*row, latest_ts) for row in PRODUCTS]
        con.executemany(
            "INSERT INTO dim_products VALUES (?, ?, ?, ?, ?, ?, ?)",
            product_rows,
        )

        # Seed dim_users (600 users, 3% internal test accounts)
        user_rows = []
        test_user_ids: set[int] = set()
        for uid in range(1001, 1601):
            segment = rng.choices(USER_SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0]
            is_test = uid <= 1018
            if is_test:
                test_user_ids.add(uid)
            phone = f"138{rng.randint(1000, 9999)}{rng.randint(1000, 9999)}"
            email = f"user_{uid}@example.com"
            reg_at = latest_ts - timedelta(days=rng.randint(31, 365))
            user_rows.append((uid, segment, phone, email, is_test, reg_at, latest_ts))
        con.executemany(
            "INSERT INTO dim_users VALUES (?, ?, ?, ?, ?, ?, ?)",
            user_rows,
        )

        # Seed dwd_orders
        product_by_id = {p[0]: p for p in PRODUCTS}
        product_ids = [p[0] for p in PRODUCTS]
        region_ids = [r[0] for r in REGIONS]
        region_weights = [0.38, 0.27, 0.21, 0.14]

        order_rows = []
        seq = 1
        for day_offset in range(days - 1, -1, -1):
            day_end = latest_ts - timedelta(days=day_offset)
            for _ in range(orders_per_day):
                region_id = rng.choices(region_ids, weights=region_weights, k=1)[0]
                product_id = rng.choice(product_ids)
                channel = rng.choices(CHANNELS, weights=CHANNEL_WEIGHTS, k=1)[0]

                # In business_drop scenario, sharply suppress East China + Digital + MiniProgram
                if (
                    scenario == "business_drop"
                    and day_offset < 2
                    and region_id == 1
                    and product_by_id[product_id][3] == "数码电子"
                    and channel == "微信小程序"
                    and rng.random() < 0.70
                ):
                    continue

                uid = rng.randint(1001, 1600)
                status = rng.choices(ORDER_STATUSES, weights=STATUS_WEIGHTS, k=1)[0]
                qty = rng.choices([1, 2, 3], weights=[0.75, 0.20, 0.05], k=1)[0]
                unit_price = product_by_id[product_id][5]
                discount = round(unit_price * qty * rng.choice([0.0, 0.05, 0.10, 0.15]), 2)
                pay_amount: float | None = round(max(unit_price * qty - discount, 1.0), 2)

                created_at = day_end - timedelta(
                    seconds=rng.randint(0, 86399 if day_offset > 0 else 43200)
                )
                order_date = created_at.date()
                order_id = f"ORD{order_date.strftime('%Y%m%d')}{seq:06d}"
                seq += 1

                if scenario == "null_spike" and day_offset == 0:
                    r_val = rng.random()
                    if r_val < 0.25:
                        pay_amount = None
                    elif r_val < 0.35:
                        pay_amount = -abs(pay_amount or 100.0)

                order_rows.append(
                    (
                        order_id,
                        uid,
                        product_id,
                        region_id,
                        channel,
                        status,
                        qty,
                        pay_amount,
                        discount,
                        uid in test_user_ids,
                        created_at,
                        order_date,
                    )
                )

        if scenario == "duplicate_pk" and len(order_rows) >= 25:
            # Duplicate 25 recent orders to simulate CDC replay without deduplication
            order_rows.extend(order_rows[-25:])

        con.executemany(
            "INSERT INTO dwd_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            order_rows,
        )

        counts = {
            "scenario": scenario,
            "dim_regions": con.execute("SELECT COUNT(*) FROM dim_regions").fetchone()[0],
            "dim_products": con.execute("SELECT COUNT(*) FROM dim_products").fetchone()[0],
            "dim_users": con.execute("SELECT COUNT(*) FROM dim_users").fetchone()[0],
            "dwd_orders": con.execute("SELECT COUNT(*) FROM dwd_orders").fetchone()[0],
        }
        return counts
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed dataNoodle demo DuckDB Lakehouse")
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default="healthy",
        help="Data scenario to seed (default: healthy)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "data" / "demo_lakehouse.duckdb",
        help="Target DuckDB file path",
    )
    parser.add_argument("--days", type=int, default=30, help="Days of order history")
    parser.add_argument("--orders-per-day", type=int, default=200, help="Approx orders per day")
    args = parser.parse_args()

    summary = seed_lakehouse(
        output_path=args.output,
        scenario=args.scenario,
        days=args.days,
        orders_per_day=args.orders_per_day,
    )
    print(f"Seeded {args.output} successfully: {summary}")


if __name__ == "__main__":
    main()
