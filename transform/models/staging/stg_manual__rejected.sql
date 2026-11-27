-- Manual CSV rows dropped by stg_manual__items (unknown platform/language or empty url).
-- Watched by the warn-severity test assert_no_rejected_manual_rows.

with rows as (
    {{ manual_csv() }}
)

select platform, url, title, language
from rows
where not coalesce(row_valid, false)
