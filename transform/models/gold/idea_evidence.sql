-- Metric evidence of each candidate from its top 5 items; rules documented in _gold.yml.

with topics as (
    select topic_key, content_line, language, iso_week from {{ ref('topics') }}
),

topic_items as (
    select topic_key, language, iso_week, item_id from {{ ref('topic_items') }}
),

features as (
    select item_id, velocity_pct from {{ ref('item_features') }}
),

items as (
    select item_id, platform, url, observed_at, views, stars, velocity, outlier_raw
    from {{ ref('items') }}
),

ranked as (
    select
        topics.topic_key,
        topics.content_line,
        topics.language,
        topics.iso_week,
        items.*,
        row_number() over (
            partition by topics.topic_key, topics.language, topics.iso_week
            order by
                features.velocity_pct desc nulls last,
                items.velocity desc nulls last,
                items.item_id
        ) as rank
    from topics
    inner join topic_items
        on
            topic_items.topic_key = topics.topic_key
            and topic_items.language = topics.language
            and topic_items.iso_week = topics.iso_week
    inner join items on items.item_id = topic_items.item_id
    left join features on features.item_id = topic_items.item_id
    qualify rank <= 5
),

metrics as (
    select ranked.*, m.metric_name, m.metric_value
    from ranked
    cross join unnest(
        case ranked.platform
            when 'youtube' then [
                {'metric_name': 'views_per_hour', 'metric_value': ranked.velocity},
                {'metric_name': 'views', 'metric_value': cast(ranked.views as double)},
                {'metric_name': 'outlier_ratio', 'metric_value': ranked.outlier_raw}
            ]
            when 'github' then [
                {'metric_name': 'stars', 'metric_value': cast(ranked.stars as double)},
                {'metric_name': 'stars_per_day', 'metric_value': ranked.velocity}
            ]
        end
    ) as u (m)
)

select
    topic_key,
    content_line,
    language,
    iso_week,
    rank,
    platform,
    url,
    metric_name,
    metric_value,
    observed_at
from metrics
where metric_value is not null
