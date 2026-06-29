from __future__ import annotations

import argparse
from contextlib import contextmanager
import glob
import os
import sys
import time
from typing import Any

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MPLCONFIGDIR", os.path.join(PROJECT_DIR, ".matplotlib"))

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use(os.getenv("MPLBACKEND", "Agg"))
import matplotlib.pyplot as plt


matplotlib.rcParams["font.sans-serif"] = ["SimHei", "Arial Unicode MS", "Noto Sans CJK SC", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False


@contextmanager
def timed_step(label: str, metrics: dict[str, float]):
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        metrics[label] = elapsed
        print(f"[计时] {label}: {elapsed:.2f} 秒")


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


def find_data_dir(start_dir: str) -> str | None:
    current = start_dir
    for _ in range(5):
        if os.path.exists(os.path.join(current, "categories.csv")):
            return current
        data_sub = os.path.join(current, "data")
        if os.path.exists(os.path.join(data_sub, "categories.csv")):
            return data_sub
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return None


def weighted_mean(group: pd.DataFrame, value_col: str = "price", weight_col: str = "effective_weight") -> float:
    total_weight = group[weight_col].sum()
    if total_weight == 0:
        return np.nan
    return (group[value_col] * group[weight_col]).sum() / total_weight


def read_local_source(data_dir: str, encoding: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    daily_price_dir = os.path.join(data_dir, "daily_price")
    if not os.path.exists(daily_price_dir):
        for name in os.listdir(data_dir):
            candidate = os.path.join(data_dir, name)
            if os.path.isdir(candidate) and (name.startswith("daily_price") or name == "daily_prices"):
                daily_price_dir = candidate
                break
    if not os.path.exists(daily_price_dir):
        raise FileNotFoundError("找不到 daily_price 目录，请确认文件夹名称。")

    print("正在读取分类和商品信息...")
    categories = pd.read_csv(os.path.join(data_dir, "categories.csv"), encoding=encoding)
    products = pd.read_csv(os.path.join(data_dir, "products.csv"), encoding=encoding)
    categories.columns = categories.columns.str.strip()
    products.columns = products.columns.str.strip()

    print("正在读取日价格文件...")
    daily_files = sorted(glob.glob(os.path.join(daily_price_dir, "daily_prices_*.csv")))
    if not daily_files:
        raise FileNotFoundError(f"在 {daily_price_dir} 下未找到 daily_prices_*.csv 文件")

    daily_dfs: list[pd.DataFrame] = []
    for file_path in daily_files:
        date_str = os.path.basename(file_path).split("_")[-1].split(".")[0]
        df = pd.read_csv(file_path, encoding=encoding)
        df.columns = df.columns.str.strip()
        df["date"] = pd.to_datetime(date_str, format="%Y%m%d")
        daily_dfs.append(df)

    daily_prices_all = pd.concat(daily_dfs, ignore_index=True)
    print(
        f"合并后共 {len(daily_prices_all)} 条价格记录，日期范围: "
        f"{daily_prices_all['date'].min()} 至 {daily_prices_all['date'].max()}"
    )
    return categories, products, daily_prices_all


def calculate_from_local(
    data_dir: str, encoding: str, top_n: int, metrics: dict[str, float]
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict[str, int]]:
    with timed_step("本地CSV读取", metrics):
        categories, products, daily_prices_all = read_local_source(data_dir, encoding)

    required_daily = {"category_id", "product_id", "price"}
    required_products = {"product_id", "weight"}
    missing_daily = required_daily - set(daily_prices_all.columns)
    missing_products = required_products - set(products.columns)
    if missing_daily:
        raise ValueError(f"daily_prices 缺少字段: {sorted(missing_daily)}")
    if missing_products:
        raise ValueError(f"products 缺少字段: {sorted(missing_products)}")

    print("合并商品权重和三级分类权重...")
    with timed_step("本地join与整体CPI聚合", metrics):
        daily_merged = daily_prices_all.merge(products[["product_id", "weight"]], on="product_id", how="left")
        category_level3 = categories[categories["hierarchy"] == 3][["category_id", "category", "weight", "parent"]]
        category_level3 = category_level3.rename(columns={"weight": "category_weight"})
        daily_merged = daily_merged.merge(category_level3, on="category_id", how="left")
        daily_merged = daily_merged.dropna(subset=["category_weight"])

        daily_merged["effective_weight"] = daily_merged["weight"] * daily_merged["category_weight"]
        daily_merged["effective_weight"] = daily_merged["effective_weight"].fillna(daily_merged["category_weight"])

        weighted_prices = (
            daily_merged.groupby("date")
            .apply(lambda x: weighted_mean(x, "price", "effective_weight"))
            .reset_index(name="weighted_price")
            .sort_values("date")
            .reset_index(drop=True)
        )

    if weighted_prices.empty:
        raise ValueError("没有可用于计算 CPI 的本地价格数据。")

    base_date = weighted_prices["date"].min()
    base_price = weighted_prices.loc[weighted_prices["date"] == base_date, "weighted_price"].iloc[0]
    weighted_prices["cpi"] = (weighted_prices["weighted_price"] / base_price) * 100

    with timed_step("本地分类CPI聚合", metrics):
        category_level2 = categories[categories["hierarchy"] == 2][["category_id", "category", "weight"]]
        category_level2 = category_level2.rename(columns={"category": "category_2_name", "weight": "category_2_weight"})
        daily_with_l2 = daily_merged.merge(
            category_level2[["category_id", "category_2_name", "category_2_weight"]],
            left_on="parent",
            right_on="category_id",
            how="left",
        )

        top_cats = (
            daily_with_l2.groupby("category_2_name")["effective_weight"].sum().nlargest(top_n).index.dropna().tolist()
        )
        cat_cpi = daily_with_l2[daily_with_l2["category_2_name"].isin(top_cats)].copy()
        if cat_cpi.empty:
            cat_cpi = pd.DataFrame(columns=["date", "category_2_name", "weighted_price", "base_price", "cpi"])
        else:
            daily_cat_price = (
                cat_cpi.groupby(["date", "category_2_name"])
                .apply(lambda x: weighted_mean(x, "price", "effective_weight"))
                .reset_index(name="weighted_price")
            )
            base_prices = daily_cat_price[daily_cat_price["date"] == base_date].set_index("category_2_name")[
                "weighted_price"
            ]
            daily_cat_price["base_price"] = daily_cat_price["category_2_name"].map(base_prices)
            daily_cat_price["cpi"] = (daily_cat_price["weighted_price"] / daily_cat_price["base_price"]) * 100
            cat_cpi = daily_cat_price

    print(f"基期: {base_date.strftime('%Y-%m-%d')}, 基期加权平均价格: {base_price:.4f}")
    stats = {
        "raw_price_rows": int(len(daily_prices_all)),
        "product_rows": int(len(products)),
        "category_rows": int(len(categories)),
    }
    return weighted_prices, cat_cpi, top_cats, stats


def get_clickhouse_client() -> Any:
    try:
        import clickhouse_connect
    except ImportError as exc:
        raise RuntimeError("缺少 clickhouse-connect，请先运行: pip install -r requirements.txt") from exc

    host = os.getenv("CLICKHOUSE_HOST")
    if not host:
        raise ValueError("请在 .env 或环境变量中设置 CLICKHOUSE_HOST")

    return clickhouse_connect.get_client(
        host=host,
        port=int(os.getenv("CLICKHOUSE_PORT", "8443")),
        username=os.getenv("CLICKHOUSE_USER", "default"),
        password=os.getenv("CLICKHOUSE_PASSWORD", ""),
        database=os.getenv("CLICKHOUSE_DATABASE", "cpi"),
        secure=parse_bool(os.getenv("CLICKHOUSE_SECURE"), True),
        verify=parse_bool(os.getenv("CLICKHOUSE_VERIFY"), True),
        connect_timeout=int(os.getenv("CLICKHOUSE_CONNECT_TIMEOUT", "10")),
        send_receive_timeout=int(os.getenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", "300")),
    )


def query_clickhouse_cpi(
    top_n: int, metrics: dict[str, float]
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict[str, int]]:
    with timed_step("ClickHouse连接", metrics):
        client = get_clickhouse_client()

    products_table = quote_identifier(os.getenv("CLICKHOUSE_PRODUCTS_TABLE", "products"))
    daily_prices_table = quote_identifier(os.getenv("CLICKHOUSE_DAILY_PRICES_TABLE", "daily_prices"))
    categories_table = quote_identifier(os.getenv("CLICKHOUSE_CATEGORIES_TABLE", "categories"))
    print(f"ClickHouse表: products={products_table}, daily_prices={daily_prices_table}, categories={categories_table}")

    print("正在从 ClickHouse 查询整体 CPI...")
    overall_sql = f"""
        WITH daily_weighted AS
        (
            SELECT
                dp.change_date AS date,
                sum(dp.price * ifNull(p.weight * c3.weight, c3.weight))
                    / nullIf(sum(ifNull(p.weight * c3.weight, c3.weight)), 0) AS weighted_price
            FROM {daily_prices_table} AS dp
            LEFT JOIN {products_table} AS p ON dp.product_id = p.product_id
            INNER JOIN {categories_table} AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
            GROUP BY dp.change_date
        ),
        base AS
        (
            SELECT weighted_price AS base_price
            FROM daily_weighted
            ORDER BY date
            LIMIT 1
        )
        SELECT
            date,
            weighted_price,
            weighted_price / base_price * 100 AS cpi
        FROM daily_weighted
        CROSS JOIN base
        ORDER BY date
        SETTINGS join_use_nulls = 1
    """
    with timed_step("ClickHouse整体CPI查询", metrics):
        weighted_prices = client.query_df(overall_sql)
    if weighted_prices.empty:
        raise ValueError("ClickHouse 查询结果为空，请先导入 OSS 数据。")
    weighted_prices["date"] = pd.to_datetime(weighted_prices["date"])

    safe_top_n = max(1, int(top_n))
    print("正在从 ClickHouse 查询主要二级分类 CPI...")
    category_sql = f"""
        WITH joined AS
        (
            SELECT
                dp.change_date AS date,
                l2.category AS category_2_name,
                dp.price AS price,
                ifNull(p.weight * c3.weight, c3.weight) AS effective_weight
            FROM {daily_prices_table} AS dp
            LEFT JOIN {products_table} AS p ON dp.product_id = p.product_id
            INNER JOIN {categories_table} AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
            INNER JOIN {categories_table} AS l2 ON c3.parent = l2.category_id AND l2.hierarchy = 2
        ),
        top_cats AS
        (
            SELECT category_2_name
            FROM joined
            GROUP BY category_2_name
            ORDER BY sum(effective_weight) DESC
            LIMIT {safe_top_n}
        ),
        daily_cat AS
        (
            SELECT
                date,
                category_2_name,
                sum(price * effective_weight) / nullIf(sum(effective_weight), 0) AS weighted_price
            FROM joined
            INNER JOIN top_cats USING (category_2_name)
            GROUP BY date, category_2_name
        ),
        base AS
        (
            SELECT min(date) AS base_date
            FROM daily_cat
        ),
        base_prices AS
        (
            SELECT
                category_2_name,
                weighted_price AS base_price
            FROM daily_cat
            WHERE date = (SELECT base_date FROM base)
        )
        SELECT
            d.date,
            d.category_2_name,
            d.weighted_price,
            b.base_price,
            d.weighted_price / b.base_price * 100 AS cpi
        FROM daily_cat AS d
        INNER JOIN base_prices AS b USING (category_2_name)
        ORDER BY d.category_2_name, d.date
        SETTINGS join_use_nulls = 1
    """
    with timed_step("ClickHouse分类CPI查询", metrics):
        cat_cpi = client.query_df(category_sql)
    if not cat_cpi.empty:
        cat_cpi["date"] = pd.to_datetime(cat_cpi["date"])
    top_cats = cat_cpi["category_2_name"].drop_duplicates().tolist() if not cat_cpi.empty else []

    base_date = weighted_prices["date"].min()
    base_price = weighted_prices.loc[weighted_prices["date"] == base_date, "weighted_price"].iloc[0]
    print(f"基期: {base_date.strftime('%Y-%m-%d')}, 基期加权平均价格: {base_price:.4f}")
    with timed_step("ClickHouse数据规模统计", metrics):
        stats_row = client.query(f"""
            SELECT
                (SELECT count() FROM {daily_prices_table}) AS raw_price_rows,
                (SELECT count() FROM {products_table}) AS product_rows,
                (SELECT count() FROM {categories_table}) AS category_rows
        """).first_row
    stats = {
        "raw_price_rows": int(stats_row[0]),
        "product_rows": int(stats_row[1]),
        "category_rows": int(stats_row[2]),
    }
    return weighted_prices, cat_cpi, top_cats, stats


def plot_overall(weighted_prices: pd.DataFrame, output_dir: str, show: bool) -> None:
    fig, ax = plt.subplots(figsize=(14, 6))
    ax.plot(
        weighted_prices["date"],
        weighted_prices["cpi"],
        marker="o",
        linestyle="-",
        linewidth=1.5,
        markersize=3,
        color="#2E86AB",
    )
    ax.axhline(y=100, color="red", linestyle="--", alpha=0.5, label="基期=100")
    ax.set_title("整体CPI价格指数趋势", fontsize=16, fontweight="bold")
    ax.set_xlabel("日期")
    ax.set_ylabel("CPI指数 (基期=100)")
    ax.grid(True, alpha=0.3)
    ax.legend()
    plt.xticks(rotation=45)
    plt.tight_layout()
    output_path = os.path.join(output_dir, "CPI_trend_overall.png")
    plt.savefig(output_path, dpi=300)
    if show:
        plt.show()
    plt.close(fig)
    print("整体 CPI 图已保存至", output_path)


def plot_categories(cat_cpi: pd.DataFrame, top_cats: list[str], output_dir: str, show: bool) -> None:
    if cat_cpi.empty or not top_cats:
        print("没有可绘制的二级分类 CPI 数据，跳过分类图。")
        return

    fig, ax = plt.subplots(figsize=(14, 6))
    for category_name in top_cats:
        data = cat_cpi[cat_cpi["category_2_name"] == category_name]
        ax.plot(data["date"], data["cpi"], marker="o", linestyle="-", linewidth=1.2, markersize=3, label=category_name)

    ax.axhline(y=100, color="red", linestyle="--", alpha=0.5)
    ax.set_title("主要二级分类CPI趋势对比", fontsize=16, fontweight="bold")
    ax.set_xlabel("日期")
    ax.set_ylabel("CPI指数 (基期=100)")
    ax.legend(loc="best")
    ax.grid(True, alpha=0.3)
    plt.xticks(rotation=45)
    plt.tight_layout()
    output_path = os.path.join(output_dir, "CPI_trend_categories.png")
    plt.savefig(output_path, dpi=300)
    if show:
        plt.show()
    plt.close(fig)
    print("分类 CPI 图已保存至", output_path)


def write_outputs(
    weighted_prices: pd.DataFrame,
    cat_cpi: pd.DataFrame,
    top_cats: list[str],
    output_dir: str,
    show: bool,
    metrics: dict[str, float],
) -> None:
    os.makedirs(output_dir, exist_ok=True)
    with timed_step("绘制整体CPI图", metrics):
        plot_overall(weighted_prices, output_dir, show)
    with timed_step("绘制分类CPI图", metrics):
        plot_categories(cat_cpi, top_cats, output_dir, show)

    csv_path = os.path.join(output_dir, "cpi_daily.csv")
    with timed_step("导出CPI CSV", metrics):
        weighted_prices[["date", "cpi"]].to_csv(csv_path, index=False)
    print("CPI日度数据已保存至", csv_path)

    print("\n===== CPI统计摘要 =====")
    print(f"总天数: {len(weighted_prices)}")
    max_row = weighted_prices.loc[weighted_prices["cpi"].idxmax()]
    min_row = weighted_prices.loc[weighted_prices["cpi"].idxmin()]
    latest_row = weighted_prices.iloc[-1]
    print(f"CPI最大值: {max_row['cpi']:.2f} (日期: {max_row['date'].strftime('%Y-%m-%d')})")
    print(f"CPI最小值: {min_row['cpi']:.2f} (日期: {min_row['date'].strftime('%Y-%m-%d')})")
    print(f"最新CPI: {latest_row['cpi']:.2f} (日期: {latest_row['date'].strftime('%Y-%m-%d')})")
    print(f"基期至今累计变化: {latest_row['cpi'] - 100:.2f}%")


def print_performance_summary(
    mode: str,
    weighted_prices: pd.DataFrame,
    cat_cpi: pd.DataFrame,
    stats: dict[str, int],
    metrics: dict[str, float],
) -> None:
    total_elapsed = metrics.get("端到端总耗时", sum(metrics.values()))
    returned_rows = len(weighted_prices) + len(cat_cpi)
    raw_rows = stats.get("raw_price_rows", 0)
    print("\n===== 性能分析 =====")
    print(f"运行模式: {mode}")
    print(f"原始价格记录数: {raw_rows:,}")
    print(f"商品表记录数: {stats.get('product_rows', 0):,}")
    print(f"分类表记录数: {stats.get('category_rows', 0):,}")
    print(f"Python最终处理结果行数: {returned_rows:,} (整体{len(weighted_prices):,}行 + 分类{len(cat_cpi):,}行)")
    if raw_rows and returned_rows:
        print(f"原始数据到绘图数据压缩比例: {raw_rows / returned_rows:,.1f}:1")
    print(f"本次跑图总耗时: {total_elapsed:.2f} 秒")
    for label, elapsed in metrics.items():
        if label == "端到端总耗时":
            continue
        print(f"- {label}: {elapsed:.2f} 秒")
    if mode == "clickhouse":
        print("结论: Join、加权聚合和CPI计算主要在ClickHouse完成，Python只接收按日期/分类聚合后的少量结果，适合扩展到更大数据量。")
    else:
        print("结论: 本地模式会把所有CSV读入Python内存，适合小样本校验，不适合上百GB数据。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="计算 CPI 并生成趋势图，支持本地 CSV 和 ClickHouse 两种模式。")
    parser.add_argument(
        "--mode",
        choices=["local", "clickhouse"],
        default=os.getenv("CPI_MODE", "local"),
        help="local 读取本地 CSV；clickhouse 从 ClickHouse 聚合结果读取。",
    )
    parser.add_argument("--data-dir", default=None, help="本地 CSV 数据目录；默认自动从脚本目录向上查找。")
    parser.add_argument("--output-dir", default=None, help="输出图片和 cpi_daily.csv 的目录；默认使用数据目录。")
    parser.add_argument("--encoding", default=os.getenv("CSV_ENCODING", "gbk"), help="本地 CSV 文件编码。")
    parser.add_argument("--top-categories", type=int, default=int(os.getenv("TOP_CATEGORIES", "5")), help="绘制前 N 个二级分类。")
    parser.add_argument("--show", action="store_true", help="保存图片后尝试显示 Matplotlib 窗口。")
    return parser


def main() -> int:
    load_dotenv_if_available()
    args = build_parser().parse_args()
    metrics: dict[str, float] = {}
    total_start = time.perf_counter()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    auto_data_dir = find_data_dir(script_dir)
    data_dir = os.path.abspath(args.data_dir or auto_data_dir or os.path.dirname(script_dir))
    output_dir = os.path.abspath(args.output_dir or data_dir)
    print(f"运行模式: {args.mode}")
    print(f"输出目录: {output_dir}")

    if args.mode == "local":
        if auto_data_dir is None and args.data_dir is None:
            print("错误：找不到 categories.csv 文件，请用 --data-dir 指定本地数据目录。")
            return 1
        print(f"数据目录: {data_dir}")
        weighted_prices, cat_cpi, top_cats, stats = calculate_from_local(
            data_dir, args.encoding, args.top_categories, metrics
        )
    else:
        weighted_prices, cat_cpi, top_cats, stats = query_clickhouse_cpi(args.top_categories, metrics)

    write_outputs(weighted_prices, cat_cpi, top_cats, output_dir, args.show, metrics)
    metrics["端到端总耗时"] = time.perf_counter() - total_start
    print_performance_summary(args.mode, weighted_prices, cat_cpi, stats, metrics)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1)
