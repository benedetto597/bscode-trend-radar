# Data sources

Which platform data the radar can use, how, with what limits, and why. Facts verified on 2026-11-23 against the official pages linked in each section. Limits change; check the linked page before relying on a number.

| Platform | Access path | What it gives | Limits / ToS | Status |
|---|---|---|---|---|
| YouTube Data API v3 | Official REST API, API key | Most popular videos, search results, video and channel statistics | 10,000 units/day default; `search.list` = 100 units; public data kept at most 30 days | Used |
| YouTube search suggestions | Unofficial `suggestqueries` endpoint | Autocomplete queries | Not an official API | Excluded |
| YouTube Analytics API | Official, OAuth (own channel) | Own-channel performance | Authorized data; 30-day re-authorization check | Phase 5 |
| GitHub | REST Search API + own daily star snapshots | New and fast-growing repositories, star velocity | No Trending API; trending page is not scraped; search has tighter rate limits | Used |
| TikTok Research API | Official, application required | Public video research data | Commercial users and creators are not eligible | Excluded |
| TikTok Creative Center | No API | Trending hashtags, sounds, videos (website) | ToS prohibit automated scraping | Excluded (manual CSV allowed) |
| TikTok Display API | Official, OAuth (own account) | Own videos and account stats | Needs a TikTok account and app | Phase 5 |
| Instagram Graph API, Hashtag Search | Official, Business/Creator account | Top and recent media for a hashtag | 30 unique hashtags per rolling 7 days; App Review required; no Stories | Phase 3 |
| Facebook Page Insights | Official, own Page only | Own Page performance | No trends API; several metrics deprecated | Phase 4 |
| Google Trends | Official API in alpha; website | Search interest over time | pytrends is scraping; official API needs access approval | Excluded (manual CSV allowed) |
| vidIQ | MCP connector (free plan) via a scheduled Claude Code task | TikTok/Instagram outliers, TikTok trending sounds, YouTube rising keywords, YouTube outliers and trending videos (`vidiq_outliers`, `vidiq_trending_videos`) | 150 credits/month, 5 per data call; radar budget 130 per cycle | Used |

Anything the radar cannot collect through an allowed path can be added by hand as CSV; see [manual-input.md](manual-input.md).

## YouTube Data API v3

- Default quota is 10,000 units per day; `search.list` costs 100 units, `videos.list`, `channels.list` and `videoCategories.list` cost 1. The quota resets at midnight Pacific time. The radar keeps a local daily ledger with a configurable cap (default 5,000).
- Under the API Services Developer Policies, non-authorized (public) data, including statistics, must not be stored for more than 30 calendar days: refresh or delete it. The radar purges it daily. API credentials must not be embedded in open source code, and API clients must link the YouTube ToS and the Google Privacy Policy.
- Derived metrics: custom scores formally require accepting the analytics amendment. The radar uses its score privately only; this is a risk accepted and documented.
- Links: [quota cost](https://developers.google.com/youtube/v3/determine_quota_cost), [developer policies](https://developers.google.com/youtube/terms/developer-policies), [derived metrics policy](https://developers.google.com/youtube/terms/derived-metrics-policy).

## YouTube search suggestions

`suggestqueries.google.com` is not an official API, so it is excluded.

## YouTube Analytics API

Own-channel data through OAuth. Planned for phase 5, once there is a channel worth measuring. Same developer policies as above.

## GitHub

- There is no Trending API and the trending page is not scraped. The radar uses the REST Search API (`search/repositories` with `created:` and `stars:` qualifiers) plus its own daily star snapshots to compute star velocity.
- Authenticated requests get higher limits; the search endpoint has tighter limits than the rest of the API.
- Links: [Search API](https://docs.github.com/en/rest/search/search), [Acceptable Use Policies](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies), [unauthenticated rate limit changelog](https://github.blog/changelog/2025-05-08-updated-rate-limits-for-unauthenticated-requests/).

## TikTok Research API

Reserved for non-profit researchers; commercial users and creators are not eligible. Excluded. Link: [FAQ](https://developers.tiktok.com/doc/research-api-faq).

## TikTok Creative Center

No API exists, and TikTok's terms prohibit automated scraping, so it is excluded. A human can still copy numbers into the manual CSV.

## TikTok Display API

Own-account videos and stats (`video.list`, `user.info.stats`). Phase 5; it needs a BSCode TikTok account and a registered app. Link: [overview](https://developers.tiktok.com/doc/display-api-overview/).

## Instagram Graph API, Hashtag Search

- At most 30 unique hashtags per rolling 7 days per Instagram Business or Creator account; `top_media` and `recent_media` calls count against it. Results come 50 per page; Stories are not included.
- Requires App Review for Instagram Public Content Access and the `instagram_basic` permission.
- Phase 3. Links: [hashtag search](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/hashtag-search), [Public Content Access](https://developers.facebook.com/docs/features-reference/instagram-public-content-access).

## Facebook Page Insights

There is no trends API; only the insights of Pages you own. The `page_views*` metrics were deprecated on 2025-11-15, and more reach metrics are deprecated by 2026-06-15 in favor of Media Views and Viewers. Phase 4, as a performance feedback signal. Link: [deprecated metrics](https://developers.facebook.com/documentation/pages-api/platforminsights/page/deprecated-metrics).

## Google Trends

The official API is in alpha and requires applying for access. `pytrends` works by scraping, so it is excluded. Exporting a CSV by hand from trends.google.com is allowed. Link: [Trends API](https://developers.google.com/search/apis/trends).

## vidIQ

The free plan, through its MCP connector, gives 150 renewable credits per month (reset on the 14th). Each data tool call costs 5 credits; `vidiq_balance`, `vidiq_credit_usage_list` and `vidiq_trend_categories` cost 0. The radar uses it for TikTok and Instagram outliers, TikTok trending sounds, YouTube rising keywords, and YouTube outliers and trending videos (`vidiq_outliers`, `vidiq_trending_videos`; subject to the 30-day YouTube retention), with a budget of 130 credits per cycle and 30 per week, and caches results. Only a scheduled Claude Code task calls vidIQ; the Python code never does.
