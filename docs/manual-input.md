# Manual CSV input

Some trend sources have no API we are allowed to use (for example TikTok Creative Center or
the Google Trends website). You can add what you find there by hand: drop one or more CSV
files into `<RADAR_DATA_DIR>/manual/` (default `%BSCODE_DATA_DIR%\radar\manual`). Every
`*.csv` in that folder is read by the next `dbt build` / radar run; nothing else is needed.

**Only human-collected data is allowed.** Type or copy the numbers yourself from pages you
are looking at. Do not scrape, automate a browser, or use unofficial endpoints to fill these
files.

## Columns

The header row is required and must be exactly:

```
platform,url,title,language,views,followers,published_at,notes
```

| Column         | Required | Meaning                                                                          |
|----------------|----------|----------------------------------------------------------------------------------|
| `platform`     | yes      | `youtube`, `tiktok`, `instagram`, `facebook` or `github` (case-insensitive)       |
| `url`          | yes      | Link to the item; it identifies the row (the same URL is counted once)           |
| `title`        | no       | Title or caption; it is used to extract trend terms, so write it as published    |
| `language`     | yes      | `es` or `en`                                                                     |
| `views`        | no       | Integer view count; anything that is not a whole number is stored as empty       |
| `followers`    | no       | Integer follower count of the creator; with `views` it gives the outlier ratio   |
| `published_at` | no       | `YYYY-MM-DD` or ISO timestamp; gives the item's week and its velocity            |
| `notes`        | no       | Free text for yourself; ignored by the pipeline                                  |

Rows with an unknown platform or language, or an empty URL, are dropped and listed by the
`assert_no_rejected_manual_rows` dbt test, which warns (it never fails the build). Quote
fields that contain commas.

## Example

```csv
platform,url,title,language,views,followers,published_at,notes
tiktok,https://www.tiktok.com/@example/video/0000000000000000000,Rutina de estudio con IA,es,1200000,48000,2026-11-20,seen in Creative Center
```

## How it is used

- `item_id` is `manual:` plus the MD5 of the URL, so editing a row keeps its identity.
- `observed_at` is `published_at` when given, otherwise the date of the build (the file's
  modification time is not available to SQL). Velocity is `views` divided by the hours since
  publication (at least 1), and only exists when both are present. The outlier ratio is
  `views / followers` when `followers > 0`.
- Old rows stay in the files until you delete them; remove or archive files you no longer want
  counted.
