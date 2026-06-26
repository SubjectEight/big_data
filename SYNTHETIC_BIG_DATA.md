# 合成大数据扩容说明

目标：在不占用本地硬盘的前提下，生成更大的 CPI 测试数据集，用于验证 OSS + ClickHouse 在大数据量下的性能。

## 运行方式

先做 dry-run 估算：

```powershell
python code\generate_synthetic_dataset.py --dry-run
```

小批量验证，只生成一批：

```powershell
python code\generate_synthetic_dataset.py --batch-variants 1 --stop-after-batch
```

逐步扩到较大规模：

```powershell
python code\generate_synthetic_dataset.py --target-clickhouse-gb 60 --max-oss-estimate-gb 400 --batch-variants 5
```

当前数据规模下，1 个变体约新增 `76,440,000` 行价格记录，ClickHouse 压缩后估算约 `808MiB`。第一次建议只跑 1 个变体，确认耗时和容量增长后再扩大到 5 个变体一批。

## 生成逻辑

- 新增表：`products_big`、`daily_prices_big`
- 原始表 `products`、`daily_prices`、`categories` 不会被覆盖。
- 商品通过变体扩容：
  - `product_id = 原product_id * 100000 + variant_id`
  - 分类继承原商品
  - 权重和价格加入小幅扰动
- 日期范围保持原始数据范围，不用拉长几百年日期。
- 每批生成若干个 `variant_id`，每个变体覆盖所有商品和所有日期。

## 两种生成路径

脚本会优先尝试：

```text
ClickHouse 生成数据 -> 写入 OSS CSV -> 从 OSS CSV 导入 ClickHouse
```

如果当前 ClickHouse 实例不支持写 OSS，自动退回：

```text
ClickHouse 内部 INSERT SELECT 生成 products_big / daily_prices_big
```

备用方案仍然不会占用本地硬盘。汇报时可说明：原始数据链路已验证 OSS 导入，压力数据为避免本地磁盘瓶颈在 ClickHouse 内部生成。

## 跑大表 CPI

生成大表后，IDE 中直接运行：

```text
code/run_clickhouse_big.py
```

或在命令行运行：

```powershell
$env:CLICKHOUSE_PRODUCTS_TABLE="products_big"
$env:CLICKHOUSE_DAILY_PRICES_TABLE="daily_prices_big"
python code\calculate.py --mode clickhouse
```

性能分析会显示大表行数、Python 最终处理结果行数、压缩比例和各阶段耗时。

## 安全建议

- 不建议把 100GB ClickHouse 打满，默认目标是 60GB。
- 先跑 `--stop-after-batch`，确认一批成功后再扩大。
- 每批结束脚本都会输出 ClickHouse 当前占用。
- 如果查询变慢或容量接近上限，立即停止脚本即可。
