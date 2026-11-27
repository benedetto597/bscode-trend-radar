-- Every topic has exactly n_items members in topic_items.
select topics.topic_key, topics.language, topics.iso_week, topics.n_items, count(ti.item_id)
from {{ ref('topics') }} as topics
left join {{ ref('topic_items') }} as ti
    on
        ti.topic_key = topics.topic_key
        and ti.language = topics.language
        and ti.iso_week = topics.iso_week
group by all
having count(ti.item_id) <> topics.n_items
