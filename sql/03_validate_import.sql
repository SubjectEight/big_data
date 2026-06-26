SELECT
    (SELECT count() FROM {database:Identifier}.products) AS products,
    (SELECT count() FROM {database:Identifier}.categories) AS categories,
    (SELECT count() FROM {database:Identifier}.daily_prices) AS daily_prices,
    (SELECT min(change_date) FROM {database:Identifier}.daily_prices) AS min_date,
    (SELECT max(change_date) FROM {database:Identifier}.daily_prices) AS max_date;

SELECT
    countIf(p.product_id IS NULL) AS missing_product_weight,
    countIf(c3.category_id IS NULL) AS missing_level3_category
FROM {database:Identifier}.daily_prices AS dp
LEFT JOIN {database:Identifier}.products AS p ON dp.product_id = p.product_id
LEFT JOIN {database:Identifier}.categories AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
SETTINGS join_use_nulls = 1;
