-- Topics per language and ISO week, assigned to a content line; rules in _silver.yml.

with items as (
    select item_id, source, platform, language, iso_week, owner_id, stars
    from {{ ref('items') }}
    where language is not null
),

terms as (
    select distinct item_id, term from {{ ref('item_terms') }}
),

keywords as (
    select content_line, language, {{ normalize_text('keyword') }} as keyword, weight
    from {{ ref('line_keywords') }}
),

-- Strongest keyword weight of each item for each line it matches (same language).
item_line_weights as (
    select items.item_id, keywords.content_line, max(keywords.weight) as weight
    from items
    inner join terms on terms.item_id = items.item_id
    inner join keywords
        on
            keywords.language = items.language
            and {{ contains_words('terms.term', 'keywords.keyword') }}
    -- Tiny GitHub repos may only steer the `repos` line.
    where
        items.source is distinct from 'github'
        or keywords.content_line = 'repos'
        or coalesce(items.stars, 0) >= {{ var('github_min_stars_non_repos', 50) }}
    group by items.item_id, keywords.content_line
),

item_lines as (
    select item_id, content_line
    from item_line_weights
    qualify row_number() over (partition by item_id order by weight desc, content_line) = 1
),

term_items as (
    select terms.term, items.language, items.iso_week, items.item_id, items.owner_id
    from terms
    inner join items on items.item_id = terms.item_id
),

-- One channel repeating its own tags is not a trend; an unknown owner counts as one channel.
term_candidates as (
    select term as topic_key, language, iso_week
    from term_items
    group by term, language, iso_week
    having count(distinct coalesce(owner_id, item_id)) >= 2
),

-- A candidate whose items are >= 80% covered by a longer candidate containing it.
subsumed as (
    select distinct short.topic_key, short.language, short.iso_week
    from term_candidates as short
    inner join term_candidates as long
        on
            long.language = short.language
            and long.iso_week = short.iso_week
            and long.topic_key <> short.topic_key
            and {{ contains_words('long.topic_key', 'short.topic_key') }}
    inner join term_items as short_items
        on
            short_items.term = short.topic_key
            and short_items.language = short.language
            and short_items.iso_week = short.iso_week
    left join term_items as long_items
        on
            long_items.term = long.topic_key
            and long_items.language = long.language
            and long_items.iso_week = long.iso_week
            and long_items.item_id = short_items.item_id
    group by short.topic_key, short.language, short.iso_week, long.topic_key
    having count(long_items.item_id) >= 0.8 * count(*)
),

topic_items as (
    select
        term_items.term as topic_key,
        term_items.language,
        term_items.iso_week,
        term_items.item_id,
        false as is_repo
    from term_items
    inner join term_candidates
        on
            term_candidates.topic_key = term_items.term
            and term_candidates.language = term_items.language
            and term_candidates.iso_week = term_items.iso_week
    anti join subsumed
        on
            subsumed.topic_key = term_items.term
            and subsumed.language = term_items.language
            and subsumed.iso_week = term_items.iso_week

    union all

    select
        regexp_replace(item_id, '^github:', 'repo:') as topic_key,
        language,
        iso_week,
        item_id,
        true as is_repo
    from items
    where source = 'github'
),

line_votes as (
    select
        topic_items.topic_key,
        topic_items.language,
        topic_items.iso_week,
        item_lines.content_line,
        count(*) as votes
    from topic_items
    inner join item_lines on item_lines.item_id = topic_items.item_id
    where not topic_items.is_repo
    group by all
),

-- Majority line of the topic's matched items; repo topics always belong to `repos`.
topic_lines as (
    select topic_key, language, iso_week, content_line
    from line_votes
    qualify row_number() over (
        partition by topic_key, language, iso_week order by votes desc, content_line
    ) = 1

    union all

    select distinct topic_key, language, iso_week, 'repos' as content_line
    from topic_items
    where is_repo
)

select
    topic_items.topic_key,
    topic_lines.content_line,
    topic_items.language,
    topic_items.iso_week,
    avg(coalesce(item_line_weights.weight, 0)) as fit,
    count(*) as n_items,
    count(distinct items.owner_id) as n_channels,
    list(distinct items.platform order by items.platform) as platforms
from topic_items
inner join topic_lines
    on
        topic_lines.topic_key = topic_items.topic_key
        and topic_lines.language = topic_items.language
        and topic_lines.iso_week = topic_items.iso_week
inner join items on items.item_id = topic_items.item_id
left join item_line_weights
    on
        item_line_weights.item_id = topic_items.item_id
        and item_line_weights.content_line = topic_lines.content_line
group by all
