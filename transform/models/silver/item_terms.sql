-- Candidate terms per item: title 2-3-grams and tags/topics; rules documented in _silver.yml.

with items as (
    select item_id, title, tags from {{ ref('items') }}
),

stopwords as (
    select distinct {{ normalize_text('word') }} as word
    from {{ ref('stopwords') }}
),

blocklist as (
    select distinct {{ normalize_text('term') }} as term
    from {{ ref('tag_blocklist') }}
),

-- Single-word entries block every term containing the word; multi-word ones only the exact term.
blocked_words as (
    select list(term) as words from blocklist where term not like '% %'
),

title_words as (
    select item_id, string_split({{ normalize_text('title') }}, ' ') as words
    from items
    where title is not null
),

ngrams as (
    select
        title_words.item_id,
        title_words.words[i : i + sizes.n - 1] as gram
    from title_words
    cross join (values (2), (3)) as sizes (n)
    cross join unnest(generate_series(1, len(title_words.words) - sizes.n + 1)) as positions (i)
),

ngram_terms as (
    select item_id, array_to_string(gram, ' ') as term, 'ngram' as term_kind
    from ngrams
    where
        gram[1] not in (select word from stopwords)
        and gram[-1] not in (select word from stopwords)
),

tag_terms as (
    select item_id, {{ normalize_text('tag') }} as term, 'tag' as term_kind
    from items
    cross join unnest(items.tags) as t (tag)
),

meaningful_tags as (
    select item_id, term, term_kind
    from tag_terms
    where
        term <> ''
        and not list_has_all(
            (select list(word) from stopwords), string_split(term, ' ')
        )
)

select distinct item_id, term, term_kind from ngram_terms
where
    term not in (select term from blocklist)
    and not coalesce(list_has_any(string_split(term, ' '), (select words from blocked_words)), false)
union
select distinct item_id, term, term_kind from meaningful_tags
where
    term not in (select term from blocklist)
    and not coalesce(list_has_any(string_split(term, ' '), (select words from blocked_words)), false)
