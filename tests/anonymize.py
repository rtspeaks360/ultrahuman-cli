#!/usr/bin/env python3
"""Anonymize an Ultrahuman raw payload into a test fixture.

Walks the JSON tree and:
- Shifts every Unix-epoch timestamp by a constant offset → fixed reference day
  (2024-01-15 UTC midnight) regardless of the source date.
- Replaces every numeric `value` and other physiological scalars with
  deterministic pseudo-random replacements (seeded), still inside
  physiologically plausible ranges.
- Preserves every key, every list length, every nested structure exactly.

The output is a JSON file you can ship as a public fixture: structurally
identical to the real payload, but the numbers are scrambled and the
date is fixed so no real sleep/recovery values, dates, or patterns leak.

Usage:
    python tests/anonymize.py <input-raw.json> <output-fixture.json>
"""

import json
import random
import sys
from pathlib import Path

# 2024-01-15T00:00:00 UTC — arbitrary "fixture day" anchor
FIXTURE_DAY_START = 1705276800

# Keys whose integer values are Unix epoch timestamps
_EPOCH_KEYS = {
    "timestamp",
    "bedtime_start",
    "bedtime_end",
    "day_start_timestamp",
    "last_reading",
}

# Physiologically plausible bounds for randomization, keyed by metric type
# or key context. Used so fixture values stay in believable ranges.
_RANGES = {
    "hr": (45, 130),       # heart rate bpm
    "hrv": (15, 220),      # hrv ms
    "steps": (0, 500),     # per-minute step count
    "glucose": (60, 180),  # mg/dL
    "temp": (32.0, 38.0),  # skin temp celsius
    "default_int": (1, 100),
    "default_float": (0.0, 100.0),
}


def _bucket_for(metric_type: str | None) -> str:
    if metric_type in ("hr", "sleep_hrv"):
        return "hr"
    if metric_type in ("hrv", "avg_sleep_hrv"):
        return "hrv"
    if metric_type == "steps":
        return "steps"
    if metric_type == "glucose":
        return "glucose"
    if metric_type == "temp":
        return "temp"
    return "default_int"


def _rand_in_range(rng: random.Random, bucket: str, original):
    lo, hi = _RANGES.get(bucket, _RANGES["default_int"])
    if isinstance(original, float):
        return round(rng.uniform(lo, hi), 2)
    return rng.randint(int(lo), int(hi))


def _shift_epoch(ts: int, source_day_start: int) -> int:
    """Map a timestamp from the source day onto the fixture day, preserving
    intra-day position."""
    delta = ts - source_day_start
    return FIXTURE_DAY_START + delta


def anonymize(payload: dict, seed: int = 42) -> dict:
    """Return an anonymized deep copy of the payload."""
    rng = random.Random(seed)

    # find the source day_start_timestamp from any metric so we can
    # preserve relative position within the day
    source_day_start = None
    for m in payload.get("data", {}).get("metric_data", []):
        obj = m.get("object") or {}
        ts = obj.get("day_start_timestamp")
        if isinstance(ts, int):
            source_day_start = ts
            break

    def shift(ts):
        if not isinstance(ts, int) or source_day_start is None:
            return ts
        return _shift_epoch(ts, source_day_start)

    def scramble_values_array(values, bucket):
        out = []
        for entry in values:
            if not isinstance(entry, dict):
                out.append(entry)
                continue
            new = dict(entry)
            if "value" in new and isinstance(new["value"], (int, float)):
                new["value"] = _rand_in_range(rng, bucket, new["value"])
            if "timestamp" in new:
                new["timestamp"] = shift(new["timestamp"])
            out.append(new)
        return out

    def walk_object(obj, metric_type=None):
        if isinstance(obj, dict):
            new = {}
            for k, v in obj.items():
                if k in _EPOCH_KEYS and isinstance(v, int):
                    new[k] = shift(v)
                elif k == "values" and isinstance(v, list):
                    new[k] = scramble_values_array(v, _bucket_for(metric_type))
                elif k == "value" and isinstance(v, (int, float)):
                    new[k] = _rand_in_range(rng, _bucket_for(metric_type), v)
                elif k in (
                    "score",
                    "percentage",
                    "celsius",
                    "minutes",
                    "hours",
                    "remaining_minutes",
                    "seconds",
                    "stage_time",
                    "count",
                    "avg",
                    "min",
                    "max",
                    "total",
                    "trends_value",
                    "contributor",
                ) and isinstance(v, (int, float)):
                    bucket = "temp" if k == "celsius" else "default_int"
                    if isinstance(v, float):
                        bucket = (
                            "temp" if k == "celsius" else "default_float"
                        )
                    new[k] = _rand_in_range(rng, bucket, v)
                elif isinstance(v, dict):
                    new[k] = walk_object(v, metric_type)
                elif isinstance(v, list):
                    new[k] = [
                        walk_object(item, metric_type)
                        if isinstance(item, (dict, list))
                        else item
                        for item in v
                    ]
                else:
                    new[k] = v
            return new
        if isinstance(obj, list):
            return [
                walk_object(item, metric_type)
                if isinstance(item, (dict, list))
                else item
                for item in obj
            ]
        return obj

    out = {"status": payload.get("status"), "error": payload.get("error")}
    md_in = payload.get("data", {}).get("metric_data", [])
    md_out = []
    for m in md_in:
        mt = m.get("type")
        md_out.append(
            {
                "type": mt,
                "object": walk_object(m.get("object") or {}, mt),
            }
        )
    out["data"] = {"metric_data": md_out}
    return out


def main():
    if len(sys.argv) != 3:
        print(
            "usage: anonymize.py <input-raw.json> <output-fixture.json>",
            file=sys.stderr,
        )
        sys.exit(2)

    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    payload = json.loads(src.read_text(encoding="utf-8"))
    fixture = anonymize(payload)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(
        json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {dst}  (source: {src.name})")


if __name__ == "__main__":
    main()
