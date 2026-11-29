-- One row per item at its latest observation; rules documented in _silver.yml.

with videos as (
    select * from {{ ref('stg_youtube__videos') }}
),

channels as (
    select * from {{ ref('stg_youtube__channels') }}
),

repos as (
    select * from {{ ref('stg_github__repos') }}
),

-- YouTube ------------------------------------------------------------------------------

latest_video as (
    select *
    from videos
    qualify row_number() over (
        partition by video_id order by observed_at desc, context_language desc nulls last
    ) = 1
),

-- Most recent known context language (greater code on ties, e.g. a video charting in
-- both an es and an en region in the same run).
video_context as (
    select
        video_id,
        arg_max(context_language, (observed_at, context_language)) as context_language
    from videos
    where context_language is not null
    group by video_id
),

latest_channel as (
    select channel_id, arg_max(subscriber_count, observed_at) as subscriber_count
    from channels
    group by channel_id
),

youtube_items as (
    select
        'youtube:' || v.video_id as item_id,
        'youtube' as source,
        'youtube' as platform,
        'https://www.youtube.com/watch?v=' || v.video_id as url,
        v.title,
        case
            when lower(split_part(v.default_audio_language, '-', 1)) in ('es', 'en')
                then lower(split_part(v.default_audio_language, '-', 1))
            when lower(split_part(v.default_language, '-', 1)) in ('es', 'en')
                then lower(split_part(v.default_language, '-', 1))
            else ctx.context_language
        end as language,
        v.published_at,
        v.observed_at,
        v.views,
        v.likes,
        v.comments,
        v.channel_id as owner_id,
        ch.subscriber_count as owner_followers,
        cast(null as bigint) as stars,
        v.views / greatest(epoch(v.observed_at - v.published_at) / 3600.0, 1.0) as velocity,
        -- NULL when the follower count is unknown (hidden subscribers, channel not fetched)
        -- (DuckDB's greatest() skips NULLs, so the guard must be explicit)
        case
            when ch.subscriber_count is not null
                then v.views / greatest(ch.subscriber_count, 1)
        end as outlier_raw,
        v.tags
    from latest_video as v
    left join video_context as ctx on ctx.video_id = v.video_id
    left join latest_channel as ch on ch.channel_id = v.channel_id
),

-- GitHub -------------------------------------------------------------------------------

-- Star history: one point per (repo, timestamp); a search item and a repo snapshot taken
-- in the same run share the timestamp, so keep the highest count.
star_points as (
    select full_name, observed_at, max(stargazers_count) as stars
    from repos
    where stargazers_count is not null
    group by full_name, observed_at
),

latest_point as (
    select full_name, observed_at, stars
    from star_points
    qualify row_number() over (partition by full_name order by observed_at desc) = 1
),

-- The most recent earlier point at least 20 h older than the latest one.
previous_point as (
    select
        p.full_name,
        arg_max(p.stars, p.observed_at) as stars,
        max(p.observed_at) as observed_at
    from star_points as p
    inner join latest_point as l on l.full_name = p.full_name
    where p.observed_at <= l.observed_at - interval 20 hours
    group by p.full_name
),

latest_repo as (
    select *
    from repos
    qualify row_number() over (
        partition by full_name
        order by observed_at desc, endpoint = 'repo' desc, stargazers_count desc nulls last
    ) = 1
),

github_items as (
    select
        'github:' || r.full_name as item_id,
        'github' as source,
        'github' as platform,
        r.html_url as url,
        -- repo name plus description: the owner is left out so it never becomes a term
        split_part(r.full_name, '/', 2) || coalesce(': ' || nullif(r.description, ''), '')
            as title,
        'en' as language,
        r.created_at as published_at,
        r.observed_at,
        cast(null as bigint) as views,
        cast(null as bigint) as likes,
        cast(null as bigint) as comments,
        r.owner_login as owner_id,
        cast(null as bigint) as owner_followers,
        lp.stars,
        case
            when pp.stars is not null
                then (lp.stars - pp.stars) / (epoch(lp.observed_at - pp.observed_at) / 86400.0)
            else lp.stars / greatest(epoch(lp.observed_at - r.created_at) / 86400.0, 1.0)
        end as velocity,
        cast(null as double) as outlier_raw,
        r.topics as tags
    from latest_repo as r
    left join latest_point as lp on lp.full_name = r.full_name
    left join previous_point as pp on pp.full_name = r.full_name
),

-- Manual CSV ---------------------------------------------------------------------------

manual_items as (
    select
        item_id,
        'manual' as source,
        platform,
        url,
        title,
        language,
        published_at,
        observed_at,
        views,
        cast(null as bigint) as likes,
        cast(null as bigint) as comments,
        cast(null as varchar) as owner_id,
        cast(null as bigint) as owner_followers,
        cast(null as bigint) as stars,
        -- hours since publication up to observed_at's reference day (today); NULL without both
        case
            when views is not null and published_at is not null
                then views / greatest(
                    epoch(cast(current_date as timestamp) - published_at) / 3600.0, 1.0
                )
        end as velocity,
        case when followers > 0 then views / followers end as outlier_raw,
        cast([] as varchar[]) as tags
    from {{ ref('stg_manual__items') }}
),

-- vidIQ --------------------------------------------------------------------------------

-- Latest observation per item; velocity is vidIQ's views/hour when given, else views per
-- hour since publication (floored at 1 h). Followers feed outlier_raw like manual items:
-- vidIQ's own breakout multiple (vs the creator's median) is the outlier signal.
vidiq_items as (
    select
        item_id,
        'vidiq' as source,
        platform,
        url,
        title,
        language,
        published_at,
        observed_at,
        views,
        cast(null as bigint) as likes,
        cast(null as bigint) as comments,
        owner_id,
        followers as owner_followers,
        cast(null as bigint) as stars,
        coalesce(
            views_per_hour,
            case
                when views is not null and published_at is not null
                    then views / greatest(epoch(observed_at - published_at) / 3600.0, 1.0)
            end
        ) as velocity,
        outlier_score as outlier_raw,
        tags
    from {{ ref('stg_vidiq__items') }}
    qualify row_number() over (partition by item_id order by observed_at desc) = 1
),

all_items as (
    select * from youtube_items
    union all by name
    select * from github_items
    union all by name
    select * from manual_items
    union all by name
    select * from vidiq_items
)

select
    item_id,
    source,
    platform,
    url,
    title,
    language,
    published_at,
    observed_at,
    strftime(observed_at, '%G-W%V') as iso_week,
    views,
    likes,
    comments,
    owner_id,
    owner_followers,
    stars,
    velocity,
    outlier_raw,
    tags
from all_items
