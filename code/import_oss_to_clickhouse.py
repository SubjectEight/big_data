from __future__ import annotations

import argparse
import os
import sys
from typing import Any


def load_dotenv_if_available() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def quote_identifier(identifier: str) -> str:
    return "`" + identifier.replace("`", "``") + "`"


def quote_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def mask_secret(value: str) -> str:
    if value.startswith("<") and value.endswith(">"):
        return value
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-4:]}"


def require_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ValueError(f"请在 .env 或环境变量中设置 {name}")
    return value


def get_clickhouse_client(database: str | None = None) -> Any:
    try:
        import clickhouse_connect
    except ImportError as exc:
        raise RuntimeError("缺少 clickhouse-connect，请先运行: pip install -r requirements.txt") from exc

    return clickhouse_connect.get_client(
        host=require_env("CLICKHOUSE_HOST"),
        port=int(os.getenv("CLICKHOUSE_PORT", "8443")),
        username=os.getenv("CLICKHOUSE_USER", "default"),
        password=os.getenv("CLICKHOUSE_PASSWORD", ""),
        database=database or os.getenv("CLICKHOUSE_CONNECT_DATABASE", "default"),
        secure=parse_bool(os.getenv("CLICKHOUSE_SECURE"), True),
        verify=parse_bool(os.getenv("CLICKHOUSE_VERIFY"), True),
        connect_timeout=int(os.getenv("CLICKHOUSE_CONNECT_TIMEOUT", "10")),
        send_receive_timeout=int(os.getenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", "600")),
    )


def env_or_placeholder(name: str, dry_run: bool) -> str:
    value = os.getenv(name)
    if value:
        return value
    if dry_run:
        return f"<{name}>"
    raise ValueError(f"请在 .env 或环境变量中设置 {name}")


def oss_url(object_path: str, dry_run: bool) -> str:
    endpoint = env_or_placeholder("OSS_ENDPOINT", dry_run).replace("https://", "").replace("http://", "").strip("/")
    bucket = env_or_placeholder("OSS_BUCKET", dry_run)
    prefix = os.getenv("OSS_PREFIX", "").strip("/")
    object_path = object_path.lstrip("/")
    key = f"{prefix}/{object_path}" if prefix else object_path
    return f"https://{bucket}.{endpoint}/{key}"


def run(client: Any, sql: str, dry_run: bool) -> None:
    if dry_run:
        print(sql.strip() + "\n")
        return
    client.command(sql)


def create_tables(client: Any, database: str, dry_run: bool) -> None:
    db = quote_identifier(database)
    statements = [
        f"CREATE DATABASE IF NOT EXISTS {db}",
        f"""
        CREATE TABLE IF NOT EXISTS {db}.products
        (
            product_id UInt64,
            category_id UInt64,
            weight Float64,
            price Float64,
            change_count UInt32
        )
        ENGINE = MergeTree
        ORDER BY product_id
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {db}.categories
        (
            category String,
            category_id UInt64,
            hierarchy UInt8,
            weight Float64,
            price Nullable(Float64),
            parent Nullable(UInt64)
        )
        ENGINE = MergeTree
        ORDER BY (hierarchy, category_id)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {db}.daily_prices
        (
            product_id UInt64,
            category_id UInt64,
            price Float64,
            change_date Date
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(change_date)
        ORDER BY (change_date, category_id, product_id)
        """,
    ]
    for statement in statements:
        run(client, statement, dry_run)


def truncate_tables(client: Any, database: str, dry_run: bool) -> None:
    db = quote_identifier(database)
    for table in ("products", "categories", "daily_prices"):
        run(client, f"TRUNCATE TABLE IF EXISTS {db}.{quote_identifier(table)}", dry_run)


def import_tables(client: Any, database: str, dry_run: bool) -> None:
    db = quote_identifier(database)
    raw_access_key_id = env_or_placeholder("OSS_ACCESS_KEY_ID", dry_run)
    raw_access_key_secret = env_or_placeholder("OSS_ACCESS_KEY_SECRET", dry_run)
    if dry_run:
        access_key_id = quote_string(mask_secret(raw_access_key_id))
        access_key_secret = quote_string(mask_secret(raw_access_key_secret))
    else:
        access_key_id = quote_string(raw_access_key_id)
        access_key_secret = quote_string(raw_access_key_secret)

    products_url = quote_string(oss_url("products.csv", dry_run))
    categories_url = quote_string(oss_url("categories.csv", dry_run))
    daily_url = quote_string(oss_url("daily_price/daily_prices_*.csv", dry_run))

    statements = [
        f"""
        INSERT INTO {db}.products
        SELECT product_id, category_id, weight, price, change_count
        FROM s3(
            {products_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, name String, weight Float64, price Float64, change_count UInt32'
        )
        """,
        f"""
        INSERT INTO {db}.categories
        SELECT category, category_id, hierarchy, weight, price, CAST(parent, 'Nullable(UInt64)') AS parent
        FROM s3(
            {categories_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'category String, category_id UInt64, hierarchy UInt8, weight Float64, price Nullable(Float64), parent Nullable(Float64)'
        )
        SETTINGS format_csv_null_representation = 'null'
        """,
        f"""
        INSERT INTO {db}.daily_prices
        SELECT product_id, category_id, price, change_date
        FROM s3(
            {daily_url},
            {access_key_id},
            {access_key_secret},
            'CSVWithNames',
            'product_id UInt64, category_id UInt64, name String, price Float64, change_date Date'
        )
        """,
    ]
    for statement in statements:
        run(client, statement, dry_run)


def validate_import(client: Any, database: str, dry_run: bool) -> None:
    if dry_run:
        return
    db = quote_identifier(database)
    print("\n===== ClickHouse 导入校验 =====")
    counts = client.query(f"""
        SELECT
            (SELECT count() FROM {db}.products) AS products,
            (SELECT count() FROM {db}.categories) AS categories,
            (SELECT count() FROM {db}.daily_prices) AS daily_prices,
            (SELECT min(change_date) FROM {db}.daily_prices) AS min_date,
            (SELECT max(change_date) FROM {db}.daily_prices) AS max_date
    """).first_row
    print(f"products: {counts[0]}")
    print(f"categories: {counts[1]}")
    print(f"daily_prices: {counts[2]}")
    print(f"日期范围: {counts[3]} 至 {counts[4]}")

    missing = client.query(f"""
        SELECT
            countIf(p.product_id IS NULL) AS missing_product_weight,
            countIf(c3.category_id IS NULL) AS missing_level3_category
        FROM {db}.daily_prices AS dp
        LEFT JOIN {db}.products AS p ON dp.product_id = p.product_id
        LEFT JOIN {db}.categories AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
        SETTINGS join_use_nulls = 1
    """).first_row
    print(f"缺失商品权重记录数: {missing[0]}")
    print(f"缺失三级分类记录数: {missing[1]}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="从阿里云 OSS 导入 CPI CSV 数据到 ClickHouse。")
    parser.add_argument("--reload", action="store_true", help="导入前清空 products、categories、daily_prices。")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的 SQL，不连接或写入 ClickHouse。")
    return parser


def main() -> int:
    load_dotenv_if_available()
    args = build_parser().parse_args()
    database = os.getenv("CLICKHOUSE_DATABASE", "cpi")
    client = None if args.dry_run else get_clickhouse_client()

    create_tables(client, database, args.dry_run)
    if args.reload:
        truncate_tables(client, database, args.dry_run)
    import_tables(client, database, args.dry_run)
    validate_import(client, database, args.dry_run)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1)
