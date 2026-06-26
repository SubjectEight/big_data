CREATE DATABASE IF NOT EXISTS {database:Identifier};

CREATE TABLE IF NOT EXISTS {database:Identifier}.products
(
    product_id UInt64,
    category_id UInt64,
    weight Float64,
    price Float64,
    change_count UInt32
)
ENGINE = MergeTree
ORDER BY product_id;

CREATE TABLE IF NOT EXISTS {database:Identifier}.categories
(
    category String,
    category_id UInt64,
    hierarchy UInt8,
    weight Float64,
    price Nullable(Float64),
    parent Nullable(UInt64)
)
ENGINE = MergeTree
ORDER BY (hierarchy, category_id);

CREATE TABLE IF NOT EXISTS {database:Identifier}.daily_prices
(
    product_id UInt64,
    category_id UInt64,
    price Float64,
    change_date Date
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(change_date)
ORDER BY (change_date, category_id, product_id);
