-- One row per vidIQ item per observation, from derived/vidiq_items.jsonl (written by
-- bscode_radar.derived.build_vidiq_derived; always present, possibly empty).

select
    item_id,
    tool,
    platform,
    url,
    title,
    owner as owner_id,
    views,
    followers,
    outlier_score,
    views_per_hour,
    try_cast(published_at as timestamp) as published_at,
    language,
    coalesce(tags, []) as tags,
    {{ to_utc('observed_at') }} as observed_at
from read_json(
    '{{ var("derived_dir") }}/vidiq_items.jsonl',
    format = 'newline_delimited',
    columns = {
        item_id: 'VARCHAR',
        tool: 'VARCHAR',
        platform: 'VARCHAR',
        url: 'VARCHAR',
        title: 'VARCHAR',
        owner: 'VARCHAR',
        views: 'BIGINT',
        followers: 'BIGINT',
        outlier_score: 'DOUBLE',
        views_per_hour: 'DOUBLE',
        published_at: 'VARCHAR',
        language: 'VARCHAR',
        tags: 'VARCHAR[]',
        observed_at: 'VARCHAR'
    }
)
