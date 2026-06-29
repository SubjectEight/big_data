# 大数据 CPI 分析项目

本项目是《大数据应用项目实践》课程作业：基于消费品商品、分类和每日价格数据计算 CPI，并将原始本地 Pandas 方案扩展为 OSS + ClickHouse + Python 的大数据处理链路。

## 项目结构

```text
code/                    Python 计算、导入、测试脚本
sql/                     ClickHouse 建表、导入、校验和 CPI 查询 SQL
daily_price/             本地每日价格 CSV
oss_utf8_static/         转换为 UTF-8 的静态商品/分类表
word/                    最终课程报告文档
img/                     架构图、表关系图和历史跑图素材
categories.csv           分类原始数据
products.csv             商品原始数据
requirements.txt         Python 依赖
```

## 本地复现

克隆仓库后，在项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python code\run_local.py
```

运行成功后会在项目根目录生成：

```text
CPI_trend_overall.png
CPI_trend_categories.png
cpi_daily.csv
```

本地模式会读取 `products.csv`、`categories.csv` 和 `daily_price/` 下的 CSV 文件，适合在 GitHub 克隆后直接验证算法和图表输出。

## 单元测试

```powershell
.\.venv\Scripts\python.exe code\test_calculate.py
```

测试覆盖加权平均、零权重边界、ClickHouse 表名安全检查，以及最小本地 CPI 数据集端到端计算。

## ClickHouse 模式

如果需要连接云端 ClickHouse 和 OSS，请复制 `.env.example` 为 `.env`，填写自己的连接信息后运行：

```powershell
python code\import_oss_to_clickhouse.py --dry-run
python code\import_oss_to_clickhouse.py --reload
python code\run_clickhouse.py
```

大表压力测试入口：

```powershell
python code\run_clickhouse_big.py
```

注意：`.env`、真实密码、AccessKey 和 SecretKey 不应提交到 GitHub。
