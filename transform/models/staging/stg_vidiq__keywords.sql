-- One row per vidIQ keyword_research row per observation, from derived/vidiq_keywords.jsonl
-- (always present, possibly empty). `competition` and `volume` are vidIQ's 0-100 scores.

select
    keyword,
    language,
    volume,
    competition,
    growth_pct,
    tool,
    {{ to_utc('observed_at') }} as observed_at
from read_json(
    '{{ var("derived_dir") }}/vidiq_keywords.jsonl',
    format = 'newline_delimited',
    columns = {
        keyword: 'VARCHAR',
        language: 'VARCHAR',
        volume: 'BIGINT',
        competition: 'BIGINT',
        growth_pct: 'DOUBLE',
        tool: 'VARCHAR',
        observed_at: 'VARCHAR'
    }
)
