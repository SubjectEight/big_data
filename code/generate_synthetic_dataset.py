from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any


PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv_if_available() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(os.path.join(PROJECT_DIR, ".env"))


def parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def quote_identifier(identifier: str) -> str:
    if not identifier or not identifier.replace("_", "").isalnum():
        raise ValueError(f"非法ClickHouse标识符: {identifier!r}")
    return "`" + identifier.replace("`", "``") + "`"


def quote_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def get_clickhouse_client() -> Any:
    try:
        import clickhouse_connect
    except ImportError as exc:
        raise RuntimeError("缺少 clickhouse-connect，请先运行: pip install -r requirements.txt") from exc

    return clickhouse_connect.get_client(
        host=os.environ["CLICKHOUSE_HOST"],
        port=int(os.getenv("CLICKHOUSE_PORT", "8443")),
        username=os.getenv("CLICKHOUSE_USER", "default"),
        password=os.getenv("CLICKHOUSE_PASSWORD", ""),
        database=os.getenv("CLICKHOUSE_DATABASE", "cpi"),
        secure=parse_bool(os.getenv("CLICKHOUSE_SECURE"), True),
        verify=parse_bool(os.getenv("CLICKHOUSE_VERIFY"), False),
        connect_timeout=int(os.getenv("CLICKHOUSE_CONNECT_TIMEOUT", "10")),
        send_receive_timeout=int(os.getenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", "900")),
    )


def oss_url(object_path: str) -> str:
    endpoint = os.environ["OSS_ENDPOINT"].replace("https://", "").replace("http://", "").strip("/")
    bucket = os.environ["OSS_BUCKET"]
    prefix = os.getenv("OSS_PREFIX", "").strip("/")
    object_path = object_path.lstrip("/")
    key = f"{prefix}/{object_path}" if prefix else object_path
    return f"https://{bucket}.{endpoint}/{key}"


def oss_credentials() -> tuple[str, str]:
    return quote_string(os.environ["OSS_ACCESS_KEY_ID"]), quote_string(os.environ["OSS_ACCESS_KEY_SECRET"])


def get_table_size(client: Any, tables: list[str]) -> tuple[int, int]:
    quoted = ", ".join(quote_string(table) for table in tables)
    row = client.query(f"""
        SELECT sum(rows), sum(bytes_on_disk)
        FROM system.parts
        WHERE active
          AND database = currentDatabase()
          AND table IN ({quoted})
    """).first_row
    return int(row[0] or 0), int(row[1] or 0)


def get_source_stats(client: Any) -> dict[str, int | str]:
    row = client.query("""
        SELECT
            (SELECT count() FROM products) AS product_rows,
            (SELECT count() FROM daily_prices) AS daily_rows,
            (SELECT min(change_date) FROM daily_prices) AS min_date,
            (SELECT max(change_date) FROM daily_prices) AS max_date,
            (SELECT countDistinct(change_date) FROM daily_prices) AS day_count,
            (
                SELECT sum(bytes_on_disk)
                FROM system.parts
                WHERE active AND database = currentDatabase() AND table = 'daily_prices'
            ) AS daily_bytes
    """).first_row
    return {
        "product_rows": int(row[0]),
        "daily_rows": int(row[1]),
        "min_date": str(row[2]),
        "max_date": str(row[3]),
        "day_count": int(row[4]),
        "daily_bytes": int(row[5] or 0),
    }


def create_big_tables(client: Any) -> None:
    client.command("""
        CREATE TABLE IF NOT EXISTS products_big
        (
            product_id UInt64,
            category_id UInt64,
            weight Float64,
            price Float64,
            change_count UInt32
        )
        ENGINE = MergeTree
        ORDER BY product_id
    """)
    client.command("""
        CREATE TABLE IF NOT EXISTS daily_prices_big
        (
            product_id UInt64,
            category_id UInt64,
            price Float64,
            change_date Date
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(change_date)
        ORDER BY (change_date, category_id, product_id)
    """)


def probe_write_to_oss(client: Any, synthetic_prefix: str) -> bool:
    access_key_id, access_key_secret = oss_credentials()
    probe_url = quote_string(oss_url(f"{synthetic_prefix}/_probe/probe.csv"))
    try:
        client.command(f"""
            INSERT INTO FUNCTION s3(
                {probe_url},
                {access_key_id},
                {access_key_secret},
                'CSVWithNames',
                'probe UInt8'
            )
            SELECT 1 AS probe
        """)
        return True
    except Exception as exc:
        print(f"OSS写入探针失败，将使用ClickHouse内部生成备用方案: {exc}")
        return False


def variant_products_select(start_variant: int, end_variant: int) -> str:
    return f"""
        SELECT
            toUInt64(p.product_id * 100000 + v.variant_id) AS product_id,
            p.category_id AS category_id,
            p.weight * (0.90 + (cityHash64(p.product_id, v.variant_id) % 2001) / 10000.0) AS weight,
            round(p.price * (0.85 + (cityHash64(v.variant_id, p.product_id) % 3001) / 10000.0), 2) AS price,
            toUInt32(p.change_count + (v.variant_id % 7)) AS change_count
        FROM products AS p
        CROSS JOIN
        (
            SELECT number + {start_variant} AS variant_id
            FROM numbers({end_variant - start_variant + 1})
        ) AS v
    """


def variant_prices_select(start_variant: int, end_variant: int) -> str:
    return f"""
        WITH source_daily AS
        (
            SELECT
                change_date,
                row_number() OVER (ORDER BY change_date) - 1 AS day_index,
                count() OVER () AS day_count,
                avg(price) AS market_avg_price
            FROM daily_prices
            GROUP BY change_date
        ),
        source_daily_enriched AS
        (
            SELECT
                change_date,
                day_index,
                day_count,
                market_avg_price,
                1.000
                    + 0.105 * sin(day_index / 61.0)
                    + 0.035 * sin(day_index / 22.0)
                    + 0.014 * sin(day_index / 9.0)
                    + 0.070 * pow(day_index / nullIf(day_count - 1, 0), 2)
                    + 0.095 * (1 - exp(-day_index / 45.0))
                    AS trend_factor,
                multiIf(
                    (toMonth(change_date) = 1 AND toDayOfMonth(change_date) >= 20)
                        OR (toMonth(change_date) = 2 AND toDayOfMonth(change_date) <= 12),
                    0.032 * sin((toDayOfYear(change_date) - 20) / 4.8),
                    (toMonth(change_date) = 5 AND toDayOfMonth(change_date) BETWEEN 1 AND 5)
                        OR (toMonth(change_date) = 10 AND toDayOfMonth(change_date) BETWEEN 1 AND 7),
                    0.018,
                    toMonth(change_date) = 11 AND toDayOfMonth(change_date) BETWEEN 8 AND 15,
                    -0.014,
                    0
                ) AS holiday_factor,
                1
                    + (((day_index % 11) - 5) / 5200.0)
                    + (((day_index % 29) - 14) / 8200.0)
                    + (((cityHash64(change_date) % 1001) - 500) / 125000.0)
                    AS jagged_factor
            FROM source_daily
        ),
        category_daily AS
        (
            SELECT
                category_id,
                change_date,
                avg(price) AS category_avg_price
            FROM daily_prices
            GROUP BY category_id, change_date
        ),
        category_daily_enriched AS
        (
            SELECT
                category_id,
                change_date,
                category_avg_price
                    / avg(category_avg_price)
                        OVER (PARTITION BY category_id ORDER BY change_date ROWS BETWEEN 30 PRECEDING AND 30 FOLLOWING)
                    AS raw_category_ratio
            FROM category_daily
        ),
        product_base AS
        (
            SELECT
                product_id,
                category_id,
                price,
                (cityHash64(product_id) % 2001 - 1000) / 100000.0 AS product_bias
            FROM
            (
                SELECT product_id, category_id, price
                FROM products
            )
        )
        SELECT
            toUInt64(p.product_id * 100000 + v.variant_id) AS product_id,
            p.category_id AS category_id,
            round(
                greatest(
                    0.01,
                    p.price
                    * (0.90 + (cityHash64(p.product_id, v.variant_id) % 2001) / 10000.0)
                    * d.trend_factor
                    * (1 + d.holiday_factor)
                    * d.jagged_factor
                    * (1 + least(0.004, greatest(-0.004, (cd.raw_category_ratio - 1) * 0.18)))
                    * (1 + if(dayOfWeek(d.change_date) IN (6, 7), 0.0015, -0.0005))
                    * (1 + p.product_bias)
                    * (1 + ((cityHash64(p.product_id, d.change_date, v.variant_id) % 2001) - 1000) / 95000.0)
                    * (1 + if(cityHash64(p.product_id, toYYYYMM(d.change_date), v.variant_id) % 97 = 0, 0.0065, 0))
                    * (1 - if(cityHash64(p.product_id, toYYYYMM(d.change_date), v.variant_id) % 89 = 0, 0.0052, 0))
                ),
                2
            ) AS price,
            d.change_date AS change_date
        FROM product_base AS p
        CROSS JOIN
        (
            SELECT number + {start_variant} AS variant_id
            FROM numbers({end_variant - start_variant + 1})
        ) AS v
        CROSS JOIN source_daily_enriched AS d
        INNER JOIN category_daily_enriched AS cd
            ON p.category_id = cd.category_id
           AND d.change_date = cd.change_date
    """


def write_batch_to_oss(client: Any, synthetic_prefix: str, batch_no: int, start_variant: int, end_variant: int) -> None:
    access_key_id, access_key_secret = oss_credentials()
    products_url = quote_string(oss_url(f"{synthetic_prefix}/batch_{batch_no:05d}/products_big.csv"))
    prices_url = quote_string(oss_url(f"{synthetic_prefix}/batch_{batch_no:05d}/daily_prices_big.csv"))
    client.command(f"""
        INSERT INTO FUNCTION s3(
            {products_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, weight Float64, price Float64, change_count UInt32'
        )
        {variant_products_select(start_variant, end_variant)}
    """)
    client.command(f"""
        INSERT INTO FUNCTION s3(
            {prices_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, price Float64, change_date Date'
        )
        {variant_prices_select(start_variant, end_variant)}
    """)


def import_batch_from_oss(client: Any, synthetic_prefix: str, batch_no: int) -> None:
    access_key_id, access_key_secret = oss_credentials()
    products_url = quote_string(oss_url(f"{synthetic_prefix}/batch_{batch_no:05d}/products_big.csv"))
    prices_url = quote_string(oss_url(f"{synthetic_prefix}/batch_{batch_no:05d}/daily_prices_big.csv"))
    client.command(f"""
        INSERT INTO products_big
        SELECT product_id, category_id, weight, price, change_count
        FROM s3(
            {products_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, weight Float64, price Float64, change_count UInt32'
        )
    """)
    client.command(f"""
        INSERT INTO daily_prices_big
        SELECT product_id, category_id, price, change_date
        FROM s3(
            {prices_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, price Float64, change_date Date'
        )
    """)


def insert_batch_direct(client: Any, start_variant: int, end_variant: int) -> None:
    client.command(f"INSERT INTO products_big {variant_products_select(start_variant, end_variant)}")
    client.command(f"INSERT INTO daily_prices_big {variant_prices_select(start_variant, end_variant)}")


def print_capacity(rows: int, bytes_on_disk: int, estimated_oss_bytes: int) -> None:
    print(f"ClickHouse大表行数: {rows:,}")
    print(f"ClickHouse大表占用: {bytes_on_disk / 1024 ** 3:.2f} GiB")
    print(f"OSS CSV估算占用: {estimated_oss_bytes / 1024 ** 3:.2f} GiB")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="分批生成大规模合成CPI数据，优先写OSS再导入ClickHouse。")
    parser.add_argument("--target-clickhouse-gb", type=float, default=60.0, help="ClickHouse大表目标占用，默认60GB。")
    parser.add_argument("--max-oss-estimate-gb", type=float, default=400.0, help="OSS CSV估算上限，默认400GB。")
    parser.add_argument("--batch-variants", type=int, default=5, help="每批生成多少个商品变体，默认5。")
    parser.add_argument("--start-variant", type=int, default=1, help="起始变体编号，默认1。")
    parser.add_argument("--max-batches", type=int, default=10000, help="最多批次数，防止无限循环。")
    parser.add_argument("--synthetic-prefix", default="data_synthetic", help="OSS合成数据目录前缀。")
    parser.add_argument("--dry-run", action="store_true", help="只估算容量和批次，不写OSS或ClickHouse。")
    parser.add_argument("--stop-after-batch", action="store_true", help="只执行一批，用于小规模验证。")
    parser.add_argument("--force-direct", action="store_true", help="跳过OSS写入探针，直接在ClickHouse内部生成大表。")
    return parser


def main() -> int:
    load_dotenv_if_available()
    args = build_parser().parse_args()
    if args.batch_variants < 1:
        raise ValueError("--batch-variants 必须大于0")

    client = get_clickhouse_client()
    source_stats = get_source_stats(client)
    base_products = int(source_stats["product_rows"])
    base_days = int(source_stats["day_count"])
    rows_per_variant = base_products * base_days
    estimated_csv_bytes_per_price_row = 54
    estimated_csv_bytes_per_product_row = 60
    target_bytes = int(args.target_clickhouse_gb * 1024 ** 3)
    max_oss_bytes = int(args.max_oss_estimate_gb * 1024 ** 3)

    print("===== 合成数据计划 =====")
    print(f"源商品数: {base_products:,}")
    print(f"源日期数: {base_days:,} ({source_stats['min_date']} 至 {source_stats['max_date']})")
    print(f"每个变体新增价格行数: {rows_per_variant:,}")
    print(f"每批变体数: {args.batch_variants}")
    print(f"每批预计价格行数: {rows_per_variant * args.batch_variants:,}")

    if args.dry_run:
        _, current_bytes = get_table_size(client, ["products_big", "daily_prices_big"])
        print(f"当前大表占用: {current_bytes / 1024 ** 3:.2f} GiB")
        bytes_per_source_daily_row = int(source_stats["daily_bytes"]) / max(1, int(source_stats["daily_rows"]))
        estimated_bytes_per_variant = int(rows_per_variant * bytes_per_source_daily_row)
        remaining_target = max(0, target_bytes - current_bytes)
        variants_for_target = max(1, int(remaining_target / max(1, estimated_bytes_per_variant)))
        batches_for_target = (variants_for_target + args.batch_variants - 1) // args.batch_variants
        print(f"按现有daily_prices压缩比估算: {bytes_per_source_daily_row:.2f} bytes/行")
        print(f"每个变体预计ClickHouse占用: {estimated_bytes_per_variant / 1024 ** 2:.2f} MiB")
        print(f"达到目标约需变体数: {variants_for_target:,}")
        print(f"按当前每批{args.batch_variants}个变体，约需批次数: {batches_for_target:,}")
        print(f"粗略建议: 先用 --stop-after-batch 跑1批，再按实际容量增长继续扩容。")
        return 0

    create_big_tables(client)
    use_oss_roundtrip = False if args.force_direct else probe_write_to_oss(client, args.synthetic_prefix)
    if use_oss_roundtrip:
        print("生成路径: ClickHouse -> OSS CSV -> ClickHouse")
    else:
        print("生成路径: ClickHouse内部INSERT SELECT备用方案")

    start_variant = args.start_variant
    estimated_oss_bytes = 0
    for batch_index in range(args.max_batches):
        rows, bytes_on_disk = get_table_size(client, ["products_big", "daily_prices_big"])
        if bytes_on_disk >= target_bytes:
            print("已达到ClickHouse目标容量，停止。")
            print_capacity(rows, bytes_on_disk, estimated_oss_bytes)
            break
        if estimated_oss_bytes >= max_oss_bytes:
            print("已达到OSS估算上限，停止。")
            print_capacity(rows, bytes_on_disk, estimated_oss_bytes)
            break

        end_variant = start_variant + args.batch_variants - 1
        batch_rows = rows_per_variant * args.batch_variants
        batch_oss_bytes = (
            batch_rows * estimated_csv_bytes_per_price_row
            + base_products * args.batch_variants * estimated_csv_bytes_per_product_row
        )
        print(f"\n===== batch {batch_index + 1} / variant {start_variant}-{end_variant} =====")
        print(f"本批预计价格行数: {batch_rows:,}")
        print(f"本批OSS CSV估算: {batch_oss_bytes / 1024 ** 3:.2f} GiB")
        batch_start = time.perf_counter()

        if use_oss_roundtrip:
            write_batch_to_oss(client, args.synthetic_prefix, batch_index + 1, start_variant, end_variant)
            import_batch_from_oss(client, args.synthetic_prefix, batch_index + 1)
            estimated_oss_bytes += batch_oss_bytes
        else:
            insert_batch_direct(client, start_variant, end_variant)

        elapsed = time.perf_counter() - batch_start
        rows, bytes_on_disk = get_table_size(client, ["products_big", "daily_prices_big"])
        print(f"本批耗时: {elapsed:.2f} 秒")
        print_capacity(rows, bytes_on_disk, estimated_oss_bytes)

        start_variant = end_variant + 1
        if args.stop_after_batch:
            print("已按 --stop-after-batch 执行一批，停止。")
            break

    print("\n完成。性能测试时请设置 .env:")
    print("CLICKHOUSE_PRODUCTS_TABLE=products_big")
    print("CLICKHOUSE_DAILY_PRICES_TABLE=daily_prices_big")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1)
