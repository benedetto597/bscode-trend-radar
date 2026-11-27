-- Hand-collected trends (CSV files in manual_dir); invalid rows are dropped here and
-- listed by stg_manual__rejected. `observed_at` is the publication date when known, else
-- today (UTC date): the CSV file's mtime is not reachable from SQL.

with rows as (
    {{ manual_csv() }}
)

select
    'manual:' || md5(url) as item_id,
    platform,
    url,
    nullif(title, '') as title,
    language,
    try_cast(views as bigint) as views,
    try_cast(followers as bigint) as followers,
    try_cast(nullif(trim(published_at), '') as timestamp) as published_at,
    coalesce(
        try_cast(nullif(trim(published_at), '') as timestamp),
        cast(current_date as timestamp)
    ) as observed_at
from rows
where row_valid
-- the same URL listed twice (or in two files): keep one row
qualify row_number() over (partition by url order by published_at desc nulls last) = 1
