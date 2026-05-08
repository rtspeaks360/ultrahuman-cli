#!/usr/bin/env python3
"""uh-sync — pull Ultrahuman ring data into a local Obsidian-style vault.

Replaces the deterministic 80% of a Claude-driven sync flow: API fetch, raw
JSON write, metrics-sidecar extraction, prior-day deltas, gap detection. An
LLM (or a human) still handles the qualitative insights writeup.

Configure via environment variables (a `.env` file next to this script is
auto-loaded):

    UH_SYNC_VAULT       absolute path to your vault root
    UH_SYNC_EMAIL       the email your Ultrahuman ring is registered to
    UH_SYNC_TOKEN       the partner-API JWT  (or...)
    UH_SYNC_TOKEN_FILE  path to a file containing the token (regex-extracted)

Inside the vault the script writes:
    Inbox/Health/Ultrahuman/Raw/YYYY-MM-DD-raw.json       full API payload
    Inbox/Health/Ultrahuman/Metrics/YYYY-MM-DD-metrics.json  ~2KB sidecar

Usage:
    uh-sync                       catch up missing days through today
    uh-sync --date 2026-05-07     one specific day
    uh-sync --range A:B           inclusive range
    uh-sync --force               re-fetch existing
    uh-sync --dry-run             show what would happen, no writes
    uh-sync --backfill-metrics    rebuild sidecars from existing raws
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

API_URL = "https://partner.ultrahuman.com/api/v1/metrics"
BERLIN = ZoneInfo("Europe/Berlin")
SCRIPT_DIR = Path(__file__).resolve().parent


def load_dotenv(path: Path) -> None:
    """Tiny .env loader — KEY=VALUE per line, ignores blanks and #comments."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip("'\"")
        os.environ.setdefault(k, v)


def require_env(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        sys.exit(f"missing env var {name} — see README or .env.example")
    return val


def resolve_token() -> str:
    direct = os.environ.get("UH_SYNC_TOKEN")
    if direct:
        return direct.strip()
    token_file = os.environ.get("UH_SYNC_TOKEN_FILE")
    if not token_file:
        sys.exit("set UH_SYNC_TOKEN or UH_SYNC_TOKEN_FILE")
    text = Path(token_file).expanduser().read_text(encoding="utf-8")
    m = re.search(r"([A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)", text)
    if not m:
        sys.exit(f"no JWT-looking token found in {token_file}")
    return m.group(1)


class Config:
    def __init__(self):
        load_dotenv(SCRIPT_DIR / ".env")
        self.vault = Path(require_env("UH_SYNC_VAULT")).expanduser()
        self.email = require_env("UH_SYNC_EMAIL")
        self.token = resolve_token()
        base = self.vault / "Inbox/Health/Ultrahuman"
        self.raw_dir = base / "Raw"
        self.metrics_dir = base / "Metrics"


def fetch_day(token: str, email: str, day: date) -> dict:
    qs = urllib.parse.urlencode({"email": email, "date": day.isoformat()})
    req = urllib.request.Request(
        f"{API_URL}?{qs}", headers={"Authorization": token}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def find_metric(payload: dict, type_name: str) -> dict | None:
    for m in payload.get("data", {}).get("metric_data", []):
        if m.get("type") == type_name:
            return m.get("object")
    return None


def to_berlin_iso(epoch: int | None) -> str | None:
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, BERLIN).isoformat()


def stats_from_values(values: list[dict]) -> dict:
    nums = [v["value"] for v in (values or []) if v.get("value") is not None]
    if not nums:
        return {"avg": None, "min": None, "max": None, "n": 0}
    return {
        "avg": round(sum(nums) / len(nums), 1),
        "min": min(nums),
        "max": max(nums),
        "n": len(nums),
    }


def extract_metrics(payload: dict, day: date, partial: bool) -> dict:
    sleep = find_metric(payload, "Sleep") or {}

    sleep_score = (sleep.get("sleep_score") or {}).get("score")
    total = sleep.get("total_sleep") or {}
    eff = sleep.get("sleep_efficiency") or {}
    tib = sleep.get("time_in_bed") or {}

    stages_by_type = {
        s["type"]: {
            "minutes": round(s.get("stage_time", 0) / 60, 1),
            "percentage": s.get("percentage"),
        }
        for s in (sleep.get("sleep_stages") or [])
    }

    contributors = {
        c["title"]: {"score": c.get("score"), "state": c.get("state_title")}
        for c in (sleep.get("summary") or [])
    }

    skin_temp = (sleep.get("temperature_deviation") or {}).get("celsius")
    tosses = (sleep.get("tosses_and_turns") or {}).get("count")
    restorative_pct = (sleep.get("restorative_sleep") or {}).get("percentage")
    cycles = (sleep.get("full_sleep_cycles") or {}).get("cycles")
    morning_alertness = find_metric(payload, "morning_alertness") or {}

    hr_obj = find_metric(payload, "hr") or {}
    hrv_obj = find_metric(payload, "hrv") or {}
    sleep_hr_stats = stats_from_values(hr_obj.get("values") or [])
    sleep_hrv_stats = stats_from_values(hrv_obj.get("values") or [])

    night_rhr = (find_metric(payload, "night_rhr") or {}).get("avg")
    avg_sleep_hrv = (find_metric(payload, "avg_sleep_hrv") or {}).get("value")
    sleep_rhr = (find_metric(payload, "sleep_rhr") or {}).get("value")

    recovery_index = (find_metric(payload, "recovery_index") or {}).get("value")
    movement_index = (find_metric(payload, "movement_index") or {}).get("value")
    vo2_max = (find_metric(payload, "vo2_max") or {}).get("value")

    steps_obj = find_metric(payload, "steps") or {}
    steps_total = steps_obj.get("total")
    if steps_total is None and steps_obj.get("values"):
        steps_total = sum(v.get("value", 0) or 0 for v in steps_obj["values"])
    active_min = (find_metric(payload, "active_minutes") or {}).get("value")
    inactive_min = (find_metric(payload, "inactive_time") or {}).get("value")
    weekly_active = (find_metric(payload, "weekly_active_minutes") or {}).get(
        "value"
    )
    movements = (find_metric(payload, "movements") or {}).get("value")

    return {
        "date": day.isoformat(),
        "fetched_at": datetime.now(BERLIN).isoformat(timespec="seconds"),
        "_partial": partial,
        "sleep": {
            "score": sleep_score,
            "bedtime_start_local": to_berlin_iso(sleep.get("bedtime_start")),
            "bedtime_end_local": to_berlin_iso(sleep.get("bedtime_end")),
            "total_sleep_minutes": total.get("minutes"),
            "time_in_bed_minutes": tib.get("minutes"),
            "efficiency_pct": eff.get("percentage"),
            "stages": stages_by_type,
            "contributors": contributors,
            "skin_temp_deviation_c": skin_temp,
            "tosses": tosses,
            "restorative_pct": restorative_pct,
            "cycles": cycles,
            "morning_alertness_minutes": morning_alertness.get("value"),
            "morning_alertness_status": morning_alertness.get("status"),
            "hr": sleep_hr_stats,
            "hrv": sleep_hrv_stats,
            "rhr_night": night_rhr or sleep_rhr,
            "avg_sleep_hrv": avg_sleep_hrv,
        },
        "day": {
            "recovery_index": recovery_index,
            "movement_index": movement_index,
            "vo2_max": vo2_max,
            "steps": steps_total,
            "active_minutes": active_min,
            "inactive_minutes": inactive_min,
            "weekly_active_minutes": weekly_active,
            "movements": movements,
        },
    }


def compute_deltas(today: dict, prior: dict | None) -> dict | None:
    if not prior:
        return None

    def diff(a, b):
        if a is None or b is None:
            return None
        return round(a - b, 1)

    return {
        "vs_date": prior.get("date"),
        "sleep_score": diff(
            today["sleep"].get("score"), prior["sleep"].get("score")
        ),
        "recovery_index": diff(
            today["day"].get("recovery_index"),
            prior["day"].get("recovery_index"),
        ),
        "rhr_night": diff(
            today["sleep"].get("rhr_night"), prior["sleep"].get("rhr_night")
        ),
        "avg_sleep_hrv": diff(
            today["sleep"].get("avg_sleep_hrv"),
            prior["sleep"].get("avg_sleep_hrv"),
        ),
        "total_sleep_minutes": diff(
            today["sleep"].get("total_sleep_minutes"),
            prior["sleep"].get("total_sleep_minutes"),
        ),
    }


def covered_days(raw_dir: Path) -> set[date]:
    if not raw_dir.exists():
        return set()
    return {
        date.fromisoformat(p.stem.replace("-raw", ""))
        for p in raw_dir.glob("*-raw.json")
    }


def parse_date(s: str) -> date:
    return date.fromisoformat(s)


def daterange(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def resolve_targets(args, cfg: Config) -> list[date]:
    today = datetime.now(BERLIN).date()
    if args.date:
        return [parse_date(args.date)]
    if args.range:
        a, b = args.range.split(":")
        return list(daterange(parse_date(a), parse_date(b)))

    covered = covered_days(cfg.raw_dir)
    if not covered:
        sys.exit(
            f"no existing coverage at {cfg.raw_dir} — "
            "pass --date or --range to bootstrap"
        )
    last = max(covered)
    if last >= today:
        return [today]
    return list(daterange(last + timedelta(days=1), today))


def sync_one(
    cfg: Config, day: date, today: date, force: bool, dry: bool
) -> dict:
    raw_path = cfg.raw_dir / f"{day.isoformat()}-raw.json"
    metrics_path = cfg.metrics_dir / f"{day.isoformat()}-metrics.json"
    is_today = day == today

    if not force and not is_today and raw_path.exists() and metrics_path.exists():
        return {"date": day.isoformat(), "status": "skip"}

    if dry:
        return {"date": day.isoformat(), "status": "would-fetch"}

    payload = fetch_day(cfg.token, cfg.email, day)
    metrics = extract_metrics(payload, day, partial=is_today)

    prior_path = (
        cfg.metrics_dir / f"{(day - timedelta(days=1)).isoformat()}-metrics.json"
    )
    prior = None
    if prior_path.exists():
        try:
            prior = json.loads(prior_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prior = None
    metrics["deltas"] = compute_deltas(metrics, prior)

    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.metrics_dir.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    metrics_path.write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "date": day.isoformat(),
        "status": "partial" if is_today else "ok",
        "metrics": metrics,
    }


def fmt_summary_row(r: dict) -> str:
    if r["status"] in ("skip", "would-fetch") or r["status"].startswith("error"):
        return f"  {r['date']}  {r['status']}"
    m = r["metrics"]
    s = m["sleep"]
    d = m["day"]

    def cell(v, w=3):
        return f"{v:>{w}}" if v is not None else "-".rjust(w)

    bt = (s["bedtime_start_local"] or "")[11:16] or "--:--"
    wk = (s["bedtime_end_local"] or "")[11:16] or "--:--"
    partial = " *partial*" if m["_partial"] else ""
    return (
        f"  {r['date']}  sleep={cell(s['score'])} "
        f"recov={cell(d['recovery_index'])} "
        f"rhr={cell(s['rhr_night'])} "
        f"hrv={cell(s['avg_sleep_hrv'])} "
        f"steps={cell(d['steps'], 5)} "
        f"window={bt}-{wk}{partial}"
    )


def run_backfill(cfg: Config, dry: bool) -> None:
    cfg.metrics_dir.mkdir(parents=True, exist_ok=True)
    raw_files = sorted(cfg.raw_dir.glob("*-raw.json"))
    print(f"backfill: {len(raw_files)} raw file(s)")

    for raw_path in raw_files:
        day = date.fromisoformat(raw_path.stem.replace("-raw", ""))
        metrics_path = cfg.metrics_dir / f"{day.isoformat()}-metrics.json"
        try:
            payload = json.loads(raw_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"  {day}  skip (invalid json: {e})")
            continue

        metrics = extract_metrics(payload, day, partial=False)
        prior_path = (
            cfg.metrics_dir
            / f"{(day - timedelta(days=1)).isoformat()}-metrics.json"
        )
        prior = None
        if prior_path.exists():
            try:
                prior = json.loads(prior_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                prior = None
        metrics["deltas"] = compute_deltas(metrics, prior)

        if dry:
            print(f"  {day}  would-write")
            continue
        metrics_path.write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  {day}  wrote")


def main():
    ap = argparse.ArgumentParser(prog="uh-sync")
    ap.add_argument("--date", help="single date YYYY-MM-DD")
    ap.add_argument("--range", help="inclusive range YYYY-MM-DD:YYYY-MM-DD")
    ap.add_argument("--force", action="store_true", help="re-fetch existing")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--backfill-metrics",
        action="store_true",
        help="re-extract metrics sidecars from existing raw JSON, no API calls",
    )
    args = ap.parse_args()

    cfg = Config()

    if args.backfill_metrics:
        return run_backfill(cfg, dry=args.dry_run)

    today = datetime.now(BERLIN).date()
    targets = resolve_targets(args, cfg)
    if not targets:
        print("all caught up.")
        return

    print(f"uh-sync: {len(targets)} day(s) for {cfg.email}")

    rows = []
    for day in targets:
        try:
            r = sync_one(cfg, day, today, args.force, args.dry_run)
        except Exception as e:
            r = {"date": day.isoformat(), "status": f"error: {e}"}
        rows.append(r)
        print(fmt_summary_row(r))

    if not args.dry_run:
        covered = covered_days(cfg.raw_dir)
        if covered:
            last = max(covered)
            gap = (today - last).days
            if gap > 0:
                print(f"\n  gap from {last} to {today} = {gap} day(s) missing")
            else:
                print(f"\n  caught up through {last}")

    if any(r["status"].startswith("error") for r in rows):
        sys.exit(1)


if __name__ == "__main__":
    main()
