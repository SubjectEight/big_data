from __future__ import annotations

import argparse
import os
import sys

import pandas as pd


def find_data_dir(start_dir: str) -> str | None:
    current = start_dir
    for _ in range(5):
        if os.path.exists(os.path.join(current, "categories.csv")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="将 products.csv 和 categories.csv 从 GBK 转为 UTF-8。")
    parser.add_argument("--data-dir", default=None, help="原始数据目录，默认自动查找。")
    parser.add_argument("--output-dir", default="oss_utf8_static", help="输出目录。")
    parser.add_argument("--source-encoding", default="gbk", help="原始 CSV 编码。")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.abspath(args.data_dir or find_data_dir(script_dir) or os.path.dirname(script_dir))
    output_dir = os.path.abspath(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)

    for filename in ("products.csv", "categories.csv"):
        source_path = os.path.join(data_dir, filename)
        if not os.path.exists(source_path):
            raise FileNotFoundError(f"找不到 {source_path}")
        df = pd.read_csv(source_path, encoding=args.source_encoding)
        df.columns = df.columns.str.strip()
        output_path = os.path.join(output_dir, filename)
        df.to_csv(output_path, index=False, encoding="utf-8")
        print(f"已生成 UTF-8 文件: {output_path}")

    print("请把输出目录中的两个文件上传到 OSS 对应位置，覆盖原 products.csv 和 categories.csv。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1)
