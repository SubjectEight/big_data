# CPI 大数据分析项目复现与汇报说明

本文档用于两件事：

1. 在 IDE 中重现代码运行并生成 CPI 折线图。
2. 在项目汇报中证明已经成功连接 OSS 和 ClickHouse，并说明性能优化效果。

## 1. 在 IDE 中重现代码跑图

### 1.1 打开项目

用 VS Code、PyCharm 或其他 IDE 打开项目根目录：

```text
C:\Users\asus\Desktop\项目实践\big_data\data
```

项目关键文件：

```text
code/calculate.py                    # CPI计算和绘图主程序
code/import_oss_to_clickhouse.py      # 从OSS导入ClickHouse
code/prepare_static_utf8.py           # 转换静态CSV为UTF-8
requirements.txt                      # Python依赖
.env                                  # 本地私密配置，不要提交或截图公开
```

### 1.2 选择 Python 解释器

在 IDE 中选择项目虚拟环境：

```text
C:\Users\asus\Desktop\项目实践\big_data\data\.venv\Scripts\python.exe
```

如果虚拟环境不存在，在 IDE 终端或 PowerShell 中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 1.3 本地 CSV 模式跑图

本地模式用于验证代码逻辑，会读取 `daily_price/` 下所有 CSV。适合小样本检查，但不适合上百 GB 数据。

在 IDE 终端运行：

```powershell
python code\calculate.py --mode local
```

成功后会生成：

```text
CPI_trend_overall.png
CPI_trend_categories.png
cpi_daily.csv
```

### 1.4 ClickHouse 模式跑图

ClickHouse 模式用于正式大数据方案。Python 不再读取全部原始 CSV，只从 ClickHouse 获取按日期和分类聚合后的结果。

确认 `.env` 已配置：

```env
CLICKHOUSE_HOST=你的ClickHouse公网地址
CLICKHOUSE_PORT=8443
CLICKHOUSE_USER=你的ClickHouse账号
CLICKHOUSE_PASSWORD=你的ClickHouse密码
CLICKHOUSE_DATABASE=cpi
CLICKHOUSE_SECURE=true
CLICKHOUSE_VERIFY=false

OSS_ENDPOINT=oss-cn-hangzhou-internal.aliyuncs.com
OSS_BUCKET=你的OSS Bucket
OSS_PREFIX=data
OSS_ACCESS_KEY_ID=你的AccessKeyId
OSS_ACCESS_KEY_SECRET=你的AccessKeySecret
```

如果数据已经导入 ClickHouse，直接运行：

```powershell
python code\calculate.py --mode clickhouse
```

在 IDE 中也可以直接右键运行：

```text
code/run_clickhouse.py
```

性能分析会直接显示在 IDE 的 Run/Console 控制台中。

如果已经生成大数据测试表，可以在 IDE 中直接运行：

```text
code/run_clickhouse_big.py
```

该入口会自动使用 `products_big` 和 `daily_prices_big`。

如果重新上传了 OSS 数据，先重新导入：

```powershell
python code\import_oss_to_clickhouse.py --reload
python code\calculate.py --mode clickhouse
```

如果只是想在 IDE 里验证本地 CSV 版本，可以直接运行：

```text
code/run_local.py
```

## 2. 如何证明成功连接 OSS 和 ClickHouse

### 2.1 证明成功连接 ClickHouse

运行：

```powershell
python -c "import os; from dotenv import load_dotenv; import clickhouse_connect; load_dotenv(); client=clickhouse_connect.get_client(host=os.environ['CLICKHOUSE_HOST'], port=int(os.getenv('CLICKHOUSE_PORT','8443')), username=os.getenv('CLICKHOUSE_USER','default'), password=os.getenv('CLICKHOUSE_PASSWORD',''), secure=os.getenv('CLICKHOUSE_SECURE','true').lower()=='true', verify=os.getenv('CLICKHOUSE_VERIFY','false').lower()=='true'); print(client.query('SELECT 1').first_row[0])"
```

输出：

```text
1
```

即可说明本机程序已经能连接 ClickHouse。

也可以在汇报中展示端口连通性：

```powershell
Test-NetConnection -ComputerName 你的ClickHouse公网地址 -Port 8443
```

看到：

```text
TcpTestSucceeded : True
```

说明公网地址、端口和白名单配置可用。

### 2.2 证明 ClickHouse 成功读取 OSS

运行 OSS 导入脚本：

```powershell
python code\import_oss_to_clickhouse.py --reload
```

成功时会输出类似：

```text
===== ClickHouse 导入校验 =====
products: 70000
categories: 272
daily_prices: 29484000
日期范围: 2025-05-20 至 2028-05-15
缺失商品权重记录数: 0
缺失三级分类记录数: 0
```

这些结果可以作为汇报证据：

- `products`、`categories`、`daily_prices` 三张表已经写入 ClickHouse。
- `daily_prices` 行数为 `29484000`，说明大批量价格数据已经从 OSS 导入。
- 日期范围正确，说明导入的数据覆盖了完整时间区间。
- 缺失权重和缺失三级分类均为 `0`，说明商品表、分类表、价格表关联成功。

### 2.3 在 ClickHouse 中直接查询证明

也可以使用 Python 执行一条 ClickHouse 查询：

```powershell
python -c "import os; from dotenv import load_dotenv; import clickhouse_connect; load_dotenv(); client=clickhouse_connect.get_client(host=os.environ['CLICKHOUSE_HOST'], port=int(os.getenv('CLICKHOUSE_PORT','8443')), username=os.getenv('CLICKHOUSE_USER','default'), password=os.getenv('CLICKHOUSE_PASSWORD',''), database=os.getenv('CLICKHOUSE_DATABASE','cpi'), secure=os.getenv('CLICKHOUSE_SECURE','true').lower()=='true', verify=os.getenv('CLICKHOUSE_VERIFY','false').lower()=='true'); print(client.query('SELECT count(), min(change_date), max(change_date) FROM daily_prices').first_row)"
```

预期输出类似：

```text
(29484000, datetime.date(2025, 5, 20), datetime.date(2028, 5, 15))
```

这说明 ClickHouse 表内已经有完整价格数据。

## 3. 性能分析与汇报口径

`code/calculate.py` 已增加计时输出。运行：

```powershell
python code\calculate.py --mode clickhouse
```

程序会输出：

```text
[计时] ClickHouse连接: ...
[计时] ClickHouse整体CPI查询: ...
[计时] ClickHouse分类CPI查询: ...
[计时] 绘制整体CPI图: ...
[计时] 绘制分类CPI图: ...
[计时] 导出CPI CSV: ...

===== 性能分析 =====
运行模式: clickhouse
原始价格记录数: 29,484,000
Python最终处理结果行数: ...
原始数据到绘图数据压缩比例: ...
本次跑图总耗时: ...
```

汇报时可以这样解释：

- 本地 Pandas 模式需要把所有日价格 CSV 读入内存，数据量上百 GB 时会受到本机内存和 I/O 限制。
- ClickHouse 模式中，原始数据保存在 OSS，导入到 ClickHouse MergeTree 表。
- Join、加权平均、CPI 聚合都由 ClickHouse 执行。
- Python 只接收最终按日期和分类聚合后的少量数据，用于绘图和导出 CSV。
- 因此，数据量扩大后，主要压力由本机转移到 ClickHouse 集群，计算方式更适合大数据场景。

### 3.1 可放入汇报的运行结果

当前一次成功运行结果：

```text
products: 70000
categories: 272
daily_prices: 29484000
日期范围: 2025-05-20 至 2028-05-15
缺失商品权重记录数: 0
缺失三级分类记录数: 0

总天数: 1092
CPI最大值: 142.68 (日期: 2027-12-15)
CPI最小值: 91.13 (日期: 2025-06-17)
最新CPI: 105.78 (日期: 2028-05-15)
基期至今累计变化: 5.78%
```

### 3.2 建议截图

汇报 PPT 中建议放以下截图：

- 阿里云 OSS Bucket 中的项目目录，展示 `products.csv`、`categories.csv`、`daily_price/`。
- 阿里云 ClickHouse 集群信息页，展示公网地址和端口。
- ClickHouse 白名单页面，展示本机公网 IP 已加入。
- `python code\import_oss_to_clickhouse.py --reload` 的导入校验输出。
- `python code\calculate.py --mode clickhouse` 的性能分析输出。
- 生成的 `CPI_trend_overall.png` 和 `CPI_trend_categories.png`。

注意：截图时遮挡 `.env`、密码、AccessKey、SecretKey 等敏感信息。
