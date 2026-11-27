-- Members of each topic: the items carrying the topic's term in the same language and
-- week, or the repository itself for `repo:<full_name>` topics. Mirrors the candidate
-- rule of `topics` restricted to the topics that survived it.

with topics as (
    select topic_key, language, iso_week from {{ ref('topics') }}
),

items as (
    select item_id, language, iso_week from {{ ref('items') }}
),

terms as (
    select distinct item_id, term from {{ ref('item_terms') }}
)

select topics.topic_key, topics.language, topics.iso_week, items.item_id
from topics
inner join terms on terms.term = topics.topic_key
inner join items
    on
        items.item_id = terms.item_id
        and items.language = topics.language
        and items.iso_week = topics.iso_week

union all

select topics.topic_key, topics.language, topics.iso_week, items.item_id
from topics
inner join items
    on
        items.item_id = regexp_replace(topics.topic_key, '^repo:', 'github:')
        and items.language = topics.language
        and items.iso_week = topics.iso_week
where topics.topic_key like 'repo:%'
