{#- Shared SQL expressions for timestamps and text normalization. -#}

{#- A TIMESTAMPTZ (or ISO-8601 string with offset) as a naive UTC TIMESTAMP. -#}
{% macro to_utc(expr) -%}
    timezone('UTC', cast({{ expr }} as timestamptz))
{%- endmacro %}

{#- lower(strip_accents(text)) with every run of non [a-z0-9] characters turned into a
    single space, trimmed: "¿Cómo funciona la Red Neuronal?" -> "como funciona la red neuronal". -#}
{% macro normalize_text(expr) -%}
    trim(regexp_replace(lower(strip_accents({{ expr }})), '[^a-z0-9]+', ' ', 'g'))
{%- endmacro %}

{#- True when `phrase` appears in `text` as whole words (both already normalized). -#}
{% macro contains_words(text, phrase) -%}
    contains(' ' || {{ text }} || ' ', ' ' || {{ phrase }} || ' ')
{%- endmacro %}
