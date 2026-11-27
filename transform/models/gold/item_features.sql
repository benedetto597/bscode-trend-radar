-- Per-item score components in [0, 1]; rules documented in _gold.yml.

with items as (
    select item_id, source, language, iso_week, velocity, outlier_raw, published_at, observed_at
    from {{ ref('items') }}
)

select
    item_id,
    case
        when velocity is null then 0.0
        when count(*) over (partition by source, language, iso_week, velocity is null) = 1
            then 1.0
        else percent_rank() over (
            partition by source, language, iso_week, velocity is null order by velocity
        )
    end as velocity_pct,
    case
        when outlier_raw is null then 0.5
        when count(*) over (partition by source, language, iso_week, outlier_raw is null) = 1
            then 1.0
        else percent_rank() over (
            partition by source, language, iso_week, outlier_raw is null order by outlier_raw
        )
    end as outlier_pct,
    case
        when published_at is null then 0.5
        else exp(
            -greatest(0, date_diff('second', published_at, observed_at) / 86400.0) / 7
        )
    end as freshness
from items
