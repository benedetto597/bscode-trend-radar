{#-
  Read every bronze envelope of one source: <bronze_dir>/<source>/<day>/*.json.

  The `_sentinel/sentinel.json` written by `ensure_sentinels` guarantees the glob always
  matches (a first run with no data yields zero rows instead of an error); it is filtered
  out by its source value.

  `observed_at` is read as TIMESTAMPTZ and converted to a UTC TIMESTAMP: reading it
  straight as TIMESTAMP would silently drop a non-zero offset (e.g. "-06:00").
-#}
{% macro bronze(source) -%}
    select
        source,
        endpoint,
        params,
        {{ to_utc('observed_at') }} as observed_at,
        payload
    from read_json(
        '{{ var("bronze_dir") }}/{{ source }}/*/*.json',
        columns = {
            source: 'VARCHAR',
            endpoint: 'VARCHAR',
            params: 'JSON',
            observed_at: 'TIMESTAMPTZ',
            payload: 'JSON'
        }
    )
    where source <> '__sentinel__'
{%- endmacro %}


{#-
  Read every hand-made CSV in <manual_dir> (all columns as text, header required).
  `_sentinel.csv` (written by `ensure_sentinels`) keeps the glob matching on a first run;
  its row is filtered out by its `__sentinel__` platform. Platform and language are
  trimmed and lower-cased; `row_valid` marks rows with an allowed platform and language.
-#}
{% macro manual_csv() -%}
    select
        lower(trim(platform)) as platform,
        trim(url) as url,
        trim(title) as title,
        lower(trim(language)) as language,
        views,
        followers,
        published_at,
        lower(trim(platform)) in ('youtube', 'tiktok', 'instagram', 'facebook', 'github')
        and lower(trim(language)) in ('es', 'en')
        and nullif(trim(url), '') is not null as row_valid
    from read_csv('{{ var("manual_dir") }}/*.csv', header = true, all_varchar = true)
    where lower(trim(platform)) is distinct from '__sentinel__'
{%- endmacro %}
