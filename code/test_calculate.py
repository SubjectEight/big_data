from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import calculate


class CalculateUnitTests(unittest.TestCase):
    def test_weighted_mean_uses_effective_weight(self) -> None:
        data = pd.DataFrame(
            {
                "price": [10.0, 20.0, 40.0],
                "effective_weight": [1.0, 2.0, 1.0],
            }
        )
        self.assertAlmostEqual(calculate.weighted_mean(data), 22.5)

    def test_weighted_mean_returns_nan_when_weight_is_zero(self) -> None:
        data = pd.DataFrame(
            {
                "price": [10.0, 20.0],
                "effective_weight": [0.0, 0.0],
            }
        )
        self.assertTrue(math.isnan(calculate.weighted_mean(data)))

    def test_parse_bool_and_quote_identifier_are_strict(self) -> None:
        self.assertTrue(calculate.parse_bool("true"))
        self.assertTrue(calculate.parse_bool("YES"))
        self.assertFalse(calculate.parse_bool("0"))
        self.assertEqual(calculate.quote_identifier("products_big"), "`products_big`")
        with self.assertRaises(ValueError):
            calculate.quote_identifier("products;drop table")

    def test_calculate_from_local_minimal_dataset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "daily_price").mkdir()
            pd.DataFrame(
                [
                    {"category": "食品", "category_id": 10, "hierarchy": 2, "weight": 1.0, "price": "", "parent": ""},
                    {"category": "衣着", "category_id": 20, "hierarchy": 2, "weight": 1.0, "price": "", "parent": ""},
                    {"category": "粮油", "category_id": 100, "hierarchy": 3, "weight": 2.0, "price": "", "parent": 10},
                    {"category": "服装", "category_id": 200, "hierarchy": 3, "weight": 1.0, "price": "", "parent": 20},
                ]
            ).to_csv(root / "categories.csv", index=False, encoding="utf-8")
            pd.DataFrame(
                [
                    {"product_id": 1, "category_id": 100, "weight": 1.0, "price": 10.0, "change_count": 0},
                    {"product_id": 2, "category_id": 200, "weight": 3.0, "price": 20.0, "change_count": 0},
                ]
            ).to_csv(root / "products.csv", index=False, encoding="utf-8")
            pd.DataFrame(
                [
                    {"product_id": 1, "category_id": 100, "price": 10.0},
                    {"product_id": 2, "category_id": 200, "price": 20.0},
                ]
            ).to_csv(root / "daily_price" / "daily_prices_20250520.csv", index=False, encoding="utf-8")
            pd.DataFrame(
                [
                    {"product_id": 1, "category_id": 100, "price": 20.0},
                    {"product_id": 2, "category_id": 200, "price": 25.0},
                ]
            ).to_csv(root / "daily_price" / "daily_prices_20250521.csv", index=False, encoding="utf-8")

            metrics: dict[str, float] = {}
            weighted_prices, cat_cpi, top_cats, stats = calculate.calculate_from_local(
                str(root), "utf-8", top_n=1, metrics=metrics
            )

        self.assertEqual(stats["raw_price_rows"], 4)
        self.assertEqual(stats["product_rows"], 2)
        self.assertEqual(stats["category_rows"], 4)
        self.assertEqual(len(weighted_prices), 2)
        self.assertAlmostEqual(weighted_prices.iloc[0]["weighted_price"], 16.0)
        self.assertAlmostEqual(weighted_prices.iloc[0]["cpi"], 100.0)
        self.assertAlmostEqual(weighted_prices.iloc[1]["weighted_price"], 23.0)
        self.assertAlmostEqual(weighted_prices.iloc[1]["cpi"], 143.75)
        self.assertEqual(top_cats, ["衣着"])
        self.assertEqual(len(cat_cpi), 2)
        self.assertAlmostEqual(cat_cpi.iloc[0]["cpi"], 100.0)
        self.assertAlmostEqual(cat_cpi.iloc[1]["cpi"], 125.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
