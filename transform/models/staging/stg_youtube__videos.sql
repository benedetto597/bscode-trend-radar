-- One row per video per videos.list observation (mostPopular charts and id batches).
-- search.list only returns ids: it is used here solely to recover the context language of
-- id-batch observations, whose envelopes carry no `context_language` param.

with envelopes as (
    {{ bronze('youtube') }}
),

video_observations as (
    select
        envelopes.observed_at,
        envelopes.params ->> 'context_language' as envelope_language,
        video
    from envelopes, unnest(cast(envelopes.payload -> 'items' as json[])) as t (video)
    where envelopes.endpoint = 'videos.list'
),

search_hits as (
    select
        hit -> 'id' ->> 'videoId' as video_id,
        envelopes.params ->> 'context_language' as search_language,
        envelopes.observed_at
    from envelopes, unnest(cast(envelopes.payload -> 'items' as json[])) as t (hit)
    where envelopes.endpoint = 'search.list'
),

-- A video found by several searches takes the language of the most recent one
-- (the greater language code on ties, for determinism).
search_language as (
    select
        video_id,
        arg_max(search_language, (observed_at, search_language)) as search_language
    from search_hits
    where video_id is not null and search_language is not null
    group by video_id
)

select
    video ->> 'id' as video_id,
    video -> 'snippet' ->> 'channelId' as channel_id,
    video -> 'snippet' ->> 'title' as title,
    coalesce(cast(video -> 'snippet' -> 'tags' as varchar[]), []) as tags,
    video -> 'snippet' ->> 'defaultAudioLanguage' as default_audio_language,
    video -> 'snippet' ->> 'defaultLanguage' as default_language,
    coalesce(video_observations.envelope_language, search_language.search_language)
        as context_language,
    {{ to_utc("video -> 'snippet' ->> 'publishedAt'") }} as published_at,
    video_observations.observed_at,
    try_cast(video -> 'statistics' ->> 'viewCount' as bigint) as views,
    try_cast(video -> 'statistics' ->> 'likeCount' as bigint) as likes,
    try_cast(video -> 'statistics' ->> 'commentCount' as bigint) as comments
from video_observations
left join search_language
    on search_language.video_id = video_observations.video ->> 'id'
where video ->> 'id' is not null
