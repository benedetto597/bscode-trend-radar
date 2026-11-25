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
