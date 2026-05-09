# uh-sync

A small idempotent CLI that pulls [Ultrahuman](https://ultrahuman.com) ring and
CGM data from the partner API into a local data directory. Stdlib-only Python
3.11+. No external dependencies.

Per day it writes:

- `{raw_dir}/YYYY-MM-DD-raw.json` — full API payload (~50 KB)
- `{metrics_dir}/YYYY-MM-DD-metrics.json` — small (~2 KB) sidecar with the
  ~25 fields a daily writeup actually needs (sleep score, stages, contributors,
  RHR, HRV, recovery index, activity, prior-day deltas, CGM if active)

## Why

The official Ultrahuman app is great for *looking* at your data; it's not great
for *operating* on it. If you want to feed your sleep/recovery numbers into a
journal, an LLM, a notebook, or a custom dashboard, you need the JSON in a
predictable place on disk. This script gives you that: one cron line and your
data lives beside everything else you write.

The intermediate "metrics sidecar" exists because the raw payload is ~50 KB
of timeseries you mostly don't want to look at. The sidecar is the small,
structured, opinionated extract — the bit you'd actually grep, diff, or
embed into prose.

## Install

```sh
git clone https://github.com/rishabh/uh-sync ~/tools/uh-sync
cd ~/tools/uh-sync
cp .env.example .env
# fill in .env (see below)
chmod +x uh_sync.py
ln -s "$PWD/uh_sync.py" /usr/local/bin/uh-sync   # optional
```

Or, once published:

```sh
pipx install uh-sync
```

## Configure

Set these via `.env` next to the script, or as real environment variables:

| Variable | Purpose | Default |
|---|---|---|
| `UH_SYNC_EMAIL` | the email your Ultrahuman ring is registered to | required |
| `UH_SYNC_TOKEN` | partner-API JWT | one of these required |
| `UH_SYNC_TOKEN_FILE` | path to a file containing the token (regex-extracted) | |
| `UH_SYNC_TIMEZONE` | IANA tz name, e.g. `America/New_York` | system local |
| `UH_SYNC_RAW_DIR` | where raw JSON goes | required, OR set… |
| `UH_SYNC_METRICS_DIR` | where the sidecar goes | …`UH_SYNC_VAULT` instead |
| `UH_SYNC_VAULT` | shorthand: writes under `{vault}/Inbox/Health/Ultrahuman/{Raw,Metrics}` (Obsidian-friendly default) | — |

### Getting a token

In the Ultrahuman app: **Settings → Developer → Access Tokens**. Create one
with whichever scopes you want (`ring`, `cgm`, `blood_vision`). Copy the JWT
into `UH_SYNC_TOKEN`, or paste it into a markdown note and point
`UH_SYNC_TOKEN_FILE` at that note — the script will regex-extract the first
JWT-shaped string it finds, which is convenient if you keep credentials
alongside other context (Obsidian, password manager export, etc.).

## Usage

```sh
uh-sync                     # catch up every missing day through today
uh-sync --date 2024-01-15
uh-sync --range 2024-01-01:2024-01-31
uh-sync --force             # re-fetch existing
uh-sync --dry-run           # show what would happen
uh-sync --backfill-metrics  # rebuild sidecars from existing raw JSONs
```

The default flow is idempotent: today is always re-fetched (mid-day data lands
as `_partial: true`); past days with both raw + metrics on disk are skipped
unless `--force`.

## What's in the metrics sidecar

```jsonc
{
  "date": "2024-01-15",
  "_partial": false,
  "sleep": {
    "score": 82,
    "bedtime_start_local": "2024-01-15T01:45:00+01:00",
    "bedtime_end_local":   "2024-01-15T09:36:00+01:00",
    "total_sleep_minutes": 451,
    "efficiency_pct": 92,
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
    "steps": 8421,
    "active_minutes": 24,
    "inactive_minutes": 380,
    "weekly_active_minutes": 178,
    "movements": 24
  },
  "cgm": {
    "average_glucose": 95,
    "glucose_variability_pct": 12,
    "metabolic_score": 78,
    "hba1c": 5.2,
    "time_in_target_pct": 88,
    "readings": { "n": 288, "avg": 95.2, "min": 64, "max": 142 }
  },
  "deltas": {
    "vs_date": "2024-01-14",
    "sleep_score": 24,
    "recovery_index": 34,
    "rhr_night": -2,
    "avg_sleep_hrv": -6,
    "total_sleep_minutes": 281
  }
}
```

The `cgm` block is included only if the user has active CGM data for that day.
The `deltas` block is included if metrics for the prior day are on disk.

## Coverage

| Stream | Status |
|---|---|
| Ring (sleep, HR, HRV, RHR, recovery, movement, steps, VO2 max, temperature) | ✓ full |
| CGM (glucose timeseries, average, variability, hba1c, time-in-target, metabolic score) | ✓ full |
| Blood Vision (lab biomarker tests) | ✗ — no public partner-API endpoint at the time of writing. JWTs may include `blood_vision` scope but no `/blood_vision` endpoint serves data; calls 404. If anyone has a working endpoint, please open an issue. |

## Tests

```sh
pip install pytest
pytest
```

Tests run against an anonymized fixture (`tests/fixtures/ring_day.json`) — no
real biometric values, no real timestamps. The fixture is structurally
identical to a real partner-API response. The anonymizer that produced it
(`tests/anonymize.py`) is included in case you want to re-roll it from your
own data: it shifts every Unix timestamp to a fixed reference day and
replaces every numeric value with a deterministic pseudo-random replacement.

## License

MIT.
