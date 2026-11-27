{{ config(severity='warn') }}

-- Warns (never fails the build) when a manual CSV row was dropped: platform must be one of
-- youtube/tiktok/instagram/facebook/github, language es/en, url not empty.
select * from {{ ref('stg_manual__rejected') }}
