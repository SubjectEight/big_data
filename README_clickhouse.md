# OSS + ClickHouse CPI 运行说明

这个项目现在支持两条路径：

- `local`：保留原来的 Pandas 本地 CSV 计算方式，适合小样本检查。
- `clickhouse`：从 ClickHouse 查询已经聚合好的结果，适合 OSS + 上百 GB 数据。

## 1. 安装依赖

建议先建虚拟环境，然后安装依赖：

```powershell
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
```

## 2. 配置云端连接

复制 `.env.example` 为 `.env`，填写：

- `CLICKHOUSE_HOST`、`CLICKHOUSE_PORT`、`CLICKHOUSE_USER`、`CLICKHOUSE_PASSWORD`
- `CLICKHOUSE_DATABASE`
- `OSS_ENDPOINT`、`OSS_BUCKET`、`OSS_PREFIX`
- `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`

不要把 `.env` 提交或发给别人。

OSS 默认目录结构：

```text
products.csv
categories.csv
daily_price/daily_prices_YYYYMMDD.csv
```

如果 `categories.csv` 里的中文分类名需要在图中正确显示，建议先把 `products.csv` 和 `categories.csv` 转为 UTF-8 后再上传 OSS；大体量日价格文件只用数字和日期字段，`name` 字段不会参与计算。

```powershell
python .\\code\\prepare_static_utf8.py
```

脚本会在 `oss_utf8_static/` 里生成两个 UTF-8 文件，把它们上传到 OSS 对应位置，覆盖原来的 `products.csv` 和 `categories.csv`。

## 3. 从 OSS 导入 ClickHouse

填好 `.env` 后运行：

```powershell
python .\\code\\import_oss_to_clickhouse.py --reload
```

`--reload` 会清空并重新导入三张表。首次导入后，脚本会输出：

- `products` 行数
- `categories` 行数
- `daily_prices` 行数
- 日期范围
- 缺失商品权重和缺失三级分类记录数

如果只想看将执行的 SQL：

```powershell
python .\\code\\import_oss_to_clickhouse.py --dry-run
```

## 4. 计算并绘图

ClickHouse 模式：

```powershell
python .\\code\\calculate.py --mode clickhouse
```

本地 CSV 备用模式：

```powershell
python .\\code\\calculate.py --mode local
```

输出文件保持兼容：

- `CPI_trend_overall.png`
- `CPI_trend_categories.png`
- `cpi_daily.csv`

## 5. SQL 脚本

`sql/` 目录提供了可以在 ClickHouse 控制台或 `clickhouse-client` 中执行的脚本：

- `01_create_tables.sql`：建库建表
- `02_import_from_oss.sql`：从 OSS 导入
- `03_validate_import.sql`：导入校验
- `04_cpi_queries.sql`：CPI 聚合查询

这些 SQL 使用 ClickHouse 参数占位符，例如 `{database:Identifier}`、`{oss_products_url:String}`。如果你的执行环境不支持参数，请把占位符替换成实际值后再运行。

## 6. 性能记录建议

课程报告里可以记录三组耗时：

- 原 Pandas 全量读取 CSV 并计算的耗时。
- ClickHouse 从 OSS 首次导入耗时。
- ClickHouse 已导入表上的 CPI 查询耗时。

核心优化点是：Python 不再读取上百 GB 原始 CSV，只读取 ClickHouse 返回的按天/分类聚合结果。
