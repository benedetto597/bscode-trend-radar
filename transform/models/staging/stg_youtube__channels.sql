-- One row per channel per channels.list observation. subscriberCount is absent when the
-- channel hides it (hiddenSubscriberCount) and stays NULL here.

with envelopes as (
    {{ bronze('youtube') }}
),

channel_observations as (
    select envelopes.observed_at, channel
    from envelopes, unnest(cast(envelopes.payload -> 'items' as json[])) as t (channel)
    where envelopes.endpoint = 'channels.list'
)

select
    channel ->> 'id' as channel_id,
    try_cast(channel -> 'statistics' ->> 'subscriberCount' as bigint) as subscriber_count,
    observed_at
from channel_observations
where channel ->> 'id' is not null
