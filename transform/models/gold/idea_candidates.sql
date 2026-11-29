-- One scored idea candidate per topic; rules documented in _gold.yml.

{%- set w = var('weights') %}

with topics as (
    select * from {{ ref('topics') }}
),

topic_items as (
    select topic_key, language, iso_week, item_id from {{ ref('topic_items') }}
),

features as (
    select * from {{ ref('item_features') }}
),

tags as (
    select distinct item_id, term as tag
    from {{ ref('item_terms') }}
    where term_kind = 'tag'
),

-- Item components: for each one, the mean of the topic's 3 highest item values.
item_components as (
    select
        topic_items.topic_key,
        topic_items.language,
        topic_items.iso_week,
        list_avg(list(features.velocity_pct order by features.velocity_pct desc)[1:3])
            as velocity,
        list_avg(list(features.outlier_pct order by features.outlier_pct desc)[1:3])
            as outlier,
        list_avg(list(features.freshness order by features.freshness desc)[1:3])
            as freshness
    from topic_items
    inner join features on features.item_id = topic_items.item_id
    group by all
),

-- Proxy: fewer distinct channels/owners on the topic than its peers = less competition.
-- A topic alone in its partition has percent_rank 0, hence 1.0.
channel_competition as (
    select
        topic_key,
        language,
        iso_week,
        1 - percent_rank() over (
            partition by content_line, language, iso_week order by n_channels
        ) as competition
    from topics
),

-- vidIQ keyword_research competition (0-100): the most recent row whose normalized keyword
-- equals the topic_key (same normalization as item_terms) in the same language.
vidiq_competition as (
    select
        {{ normalize_text('keyword') }} as topic_key,
        language,
        arg_max(competition, observed_at) as competition
    from {{ ref('stg_vidiq__keywords') }}
    where competition is not null and keyword is not null
    group by 1, 2
),

competition as (
    select
        p.topic_key,
        p.language,
        p.iso_week,
        -- (DuckDB's greatest() skips NULLs, so the unmatched-row case is explicit)
        case
            when v.competition is not null
                then 1 - least(greatest(v.competition, 0), 100) / 100.0
            else p.competition
        end as competition
    from channel_competition as p
    left join vidiq_competition as v
        on
            v.topic_key = p.topic_key
            and v.language = p.language
),

-- Keywords: the topic's own words (repo topics: the repo name split on - and _) ...
topic_words as (
    select
        topic_key,
        language,
        iso_week,
        case
            when topic_key like 'repo:%'
                then regexp_split_to_array(
                    lower(split_part(topic_key, '/', -1)), '[-_]+'
                )
            else string_split(topic_key, ' ')
        end as words
    from topics
),

word_rows as (
    select topic_key, language, iso_week, word, min(pos) as pos
    from (
        select
            topic_key,
            language,
            iso_week,
            unnest(words) as word,
            generate_subscripts(words, 1) as pos
        from topic_words
    )
    where word <> ''
    group by all
),

-- ... then up to 3 tags of its items, most frequent first, ties alphabetical.
tag_rows as (
    select topic_key, language, iso_week, tag, n
    from (
        select topic_items.topic_key, topic_items.language, topic_items.iso_week, tags.tag,
            count(*) as n
        from topic_items
        inner join tags on tags.item_id = topic_items.item_id
        where tags.tag <> topic_items.topic_key
        group by all
    ) as counted
    anti join word_rows
        on
            word_rows.topic_key = counted.topic_key
            and word_rows.language = counted.language
            and word_rows.iso_week = counted.iso_week
            and word_rows.word = counted.tag
    qualify row_number() over (
        partition by topic_key, language, iso_week order by n desc, tag
    ) <= 3
),

keywords as (
    select topic_key, language, iso_week, list(keyword order by grp, ord, keyword) as keywords
    from (
        select topic_key, language, iso_week, word as keyword, 0 as grp, pos as ord
        from word_rows
        union all
        select topic_key, language, iso_week, tag, 1, -n
        from tag_rows
    )
    group by all
),

components as (
    select
        topics.content_line,
        topics.language,
        topics.topic_key,
        topics.iso_week,
        case when len(topics.platforms) > 1 then 'multi' else topics.platforms[1] end
            as platform,
        coalesce(item_components.velocity, 0) as velocity,
        coalesce(item_components.outlier, 0) as outlier,
        coalesce(item_components.freshness, 0) as freshness,
        topics.fit,
        competition.competition,
        len(topics.platforms) > 1 as is_multi,
        coalesce(keywords.keywords, []) as keywords
    from topics
    left join item_components
        on
            item_components.topic_key = topics.topic_key
            and item_components.language = topics.language
            and item_components.iso_week = topics.iso_week
    inner join competition
        on
            competition.topic_key = topics.topic_key
            and competition.language = topics.language
            and competition.iso_week = topics.iso_week
    left join keywords
        on
            keywords.topic_key = topics.topic_key
            and keywords.language = topics.language
            and keywords.iso_week = topics.iso_week
)

select
    content_line,
    language,
    topic_key,
    iso_week,
    platform,
    round(velocity, 6) as velocity,
    round(outlier, 6) as outlier,
    round(freshness, 6) as freshness,
    round(fit, 6) as fit,
    round(competition, 6) as competition,
    round(
        least(
            100.0,
            100.0 * (
                cast({{ w['velocity'] }} as double) * velocity
                + cast({{ w['outlier'] }} as double) * outlier
                + cast({{ w['fit'] }} as double) * fit
                + cast({{ w['competition'] }} as double) * competition
                + cast({{ w['freshness'] }} as double) * freshness
            )
            + cast({{ w['multi_bonus'] }} as double) * cast(is_multi as integer)
        ),
        4
    ) as score,
    keywords
from components
