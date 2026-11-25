-- One row per repository per observation: every search_repositories item and every
-- single-repo snapshot (endpoint `repo`, whose payload is the repository itself).

with envelopes as (
    {{ bronze('github') }}
),

repo_observations as (
    select envelopes.endpoint, envelopes.observed_at, repo
    from envelopes, unnest(cast(envelopes.payload -> 'items' as json[])) as t (repo)
    where envelopes.endpoint = 'search_repositories'

    union all

    select endpoint, observed_at, payload as repo
    from envelopes
    where endpoint = 'repo'
)

select
    repo ->> 'full_name' as full_name,
    split_part(repo ->> 'full_name', '/', 1) as owner_login,
    repo ->> 'html_url' as html_url,
    repo ->> 'description' as description,
    coalesce(cast(repo -> 'topics' as varchar[]), []) as topics,
    try_cast(repo ->> 'stargazers_count' as bigint) as stargazers_count,
    {{ to_utc("repo ->> 'created_at'") }} as created_at,
    endpoint,
    observed_at
from repo_observations
where repo ->> 'full_name' is not null
