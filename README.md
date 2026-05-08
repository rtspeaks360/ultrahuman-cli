# uh-sync

A small idempotent CLI that pulls Ultrahuman ring data into a local
Obsidian-style vault. Per day it writes:

```
{vault}/Inbox/Health/Ultrahuman/Raw/YYYY-MM-DD-raw.json       full API payload
{vault}/Inbox/Health/Ultrahuman/Metrics/YYYY-MM-DD-metrics.json  ~2 KB sidecar
```

The metrics sidecar is the file you actually feed to anything downstream
(LLM, notebook, dashboard) — it has the ~25 fields a daily writeup needs
(sleep score, stages, contributors, RHR, HRV, recovery index, activity,
prior-day deltas) without the 50–150 KB of raw timeseries.

Stdlib-only Python 3.11+. No external dependencies.

## Why

Pulling Ultrahuman through Claude's MCP turned out to be brittle and
token-heavy: each day's response is ~130 KB, the MCP overflows context,
the conversation has to grovel through tool-result files with `jq`. The
deterministic 80% of that flow — fetch, decode timestamps to local time,
extract a small set of fields, write the file — is just a script.

## Setup

1. Get a partner-API token from Ultrahuman (Settings → Developer → tokens).
   The free token covers ring + CGM + blood-vision scopes.
2. Copy `.env.example` to `.env` and fill in vault path, email, and either
   `UH_SYNC_TOKEN` or `UH_SYNC_TOKEN_FILE`.
3. `chmod +x uh_sync.py` and (optional) symlink onto your `PATH`.

## Usage

```sh
uh-sync                      # catch up missing days through today
uh-sync --date 2026-05-07    # one specific day
uh-sync --range A:B          # inclusive range
uh-sync --force              # re-fetch existing
uh-sync --dry-run            # show what would happen, no writes
uh-sync --backfill-metrics   # rebuild sidecars from existing raw JSONs
```

The default flow is idempotent: today is always re-fetched (mid-day
syncs land as `_partial: true`); past days with both raw + metrics on
disk are skipped unless `--force`.

## What the metrics sidecar contains

```jsonc
{
  "date": "2026-05-07",
  "_partial": false,
  "sleep": {
    "score": 82,
    "bedtime_start_local": "2026-05-07T01:45:00+02:00",
    "bedtime_end_local":   "2026-05-07T12:36:00+02:00",
    "total_sleep_minutes": 536,
    "efficiency_pct": 82,
    "stages": { "deep_sleep": {...}, "rem_sleep": {...}, ... },
    "contributors": { "Sleep Efficiency": {...}, "Restfulness": {...}, ... },
    "skin_temp_deviation_c": -0.15,
    "tosses": 16,
    "restorative_pct": 32,
    "cycles": 4,
    "morning_alertness_minutes": 96,
    "morning_alertness_status": "calculated",
    "hr":  { "avg": 65.2, "min": 52, "max": 119, "n": 142 },
    "hrv": { "avg": 71.8, "min": 18, "max": 198, "n": 121 },
    "rhr_night": 58,
    "avg_sleep_hrv": 72
  },
  "day": {
    "recovery_index": 84,
    "movement_index": 82,
    "vo2_max": 39,
    "steps": 1342,
    "active_minutes": 0,
    "inactive_minutes": 240,
    "weekly_active_minutes": 178,
    "movements": 24
  },
  "deltas": {
    "vs_date": "2026-05-06",
    "sleep_score": 24,
    "recovery_index": 34,
    "rhr_night": -2,
    "avg_sleep_hrv": -6,
    "total_sleep_minutes": 281
  }
}
```

Bedtime timestamps are decoded into the host machine's local timezone
(currently hardcoded to `Europe/Berlin` — see `BERLIN` constant near the
top of the script). DST is handled by `zoneinfo`.

## What's deliberately out of scope

- **Insights markdown.** The qualitative writeup ("what went well",
  "watch points") still wants a model. The sidecar feeds that step.
- **Calendar event creation.** A separate concern (Google OAuth).
  The sleep window is in the sidecar; wire it into your calendar
  pipeline of choice.
- **CGM / blood-vision fields.** The raw payload contains them. Add to
  `extract_metrics` if you need them.

## License

MIT.
