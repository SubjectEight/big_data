INSERT INTO {database:Identifier}.products
SELECT product_id, category_id, weight, price, change_count
FROM s3(
    {oss_products_url:String},
    {oss_access_key_id:String},
    {oss_access_key_secret:String},
    'CSVWithNames',
    'product_id UInt64, category_id UInt64, name String, weight Float64, price Float64, change_count UInt32'
);

INSERT INTO {database:Identifier}.categories
SELECT category, category_id, hierarchy, weight, price, CAST(parent, 'Nullable(UInt64)') AS parent
FROM s3(
    {oss_categories_url:String},
    {oss_access_key_id:String},
    {oss_access_key_secret:String},
    'CSVWithNames',
    'category String, category_id UInt64, hierarchy UInt8, weight Float64, price Nullable(Float64), parent Nullable(Float64)'
)
SETTINGS format_csv_null_representation = 'null';

INSERT INTO {database:Identifier}.daily_prices
SELECT product_id, category_id, price, change_date
FROM s3(
    {oss_daily_prices_url:String},
    {oss_access_key_id:String},
    {oss_access_key_secret:String},
    'CSVWithNames',
    'product_id UInt64, category_id UInt64, name String, price Float64, change_date Date'
);
