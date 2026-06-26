WITH daily_weighted AS
(
    SELECT
        dp.change_date AS date,
        sum(dp.price * ifNull(p.weight * c3.weight, c3.weight))
            / nullIf(sum(ifNull(p.weight * c3.weight, c3.weight)), 0) AS weighted_price
    FROM {database:Identifier}.daily_prices AS dp
    LEFT JOIN {database:Identifier}.products AS p ON dp.product_id = p.product_id
    INNER JOIN {database:Identifier}.categories AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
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
SETTINGS join_use_nulls = 1;

WITH joined AS
(
    SELECT
        dp.change_date AS date,
        l2.category AS category_2_name,
        dp.price AS price,
        ifNull(p.weight * c3.weight, c3.weight) AS effective_weight
    FROM {database:Identifier}.daily_prices AS dp
    LEFT JOIN {database:Identifier}.products AS p ON dp.product_id = p.product_id
    INNER JOIN {database:Identifier}.categories AS c3 ON dp.category_id = c3.category_id AND c3.hierarchy = 3
    INNER JOIN {database:Identifier}.categories AS l2 ON c3.parent = l2.category_id AND l2.hierarchy = 2
),
top_cats AS
(
    SELECT category_2_name
    FROM joined
    GROUP BY category_2_name
    ORDER BY sum(effective_weight) DESC
    LIMIT {top_categories:UInt32}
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
SETTINGS join_use_nulls = 1;
