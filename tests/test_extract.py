"""Unit tests for uh_sync extraction logic.

Runs entirely against fixtures — no API calls, no environment variables,
no network. The fixture is an anonymized real-shape Ultrahuman payload
(see tests/anonymize.py for how it was generated).
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

# Make the script importable as a module
SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import uh_sync  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
UTC = ZoneInfo("UTC")


@pytest.fixture
def ring_payload():
    return json.loads((FIXTURES / "ring_day.json").read_text())


def test_fixture_top_level_shape(ring_payload):
    """Sanity: the fixture looks like a real partner-API response."""
    assert "data" in ring_payload
    assert "status" in ring_payload
    assert "metric_data" in ring_payload["data"]
    assert isinstance(ring_payload["data"]["metric_data"], list)


def test_find_metric(ring_payload):
    sleep = uh_sync.find_metric(ring_payload, "Sleep")
    assert sleep is not None
    assert "sleep_score" in sleep
    assert uh_sync.find_metric(ring_payload, "no_such_metric") is None


def test_to_local_iso_utc():
    # 2024-01-15T00:00:00 UTC
    out = uh_sync.to_local_iso(1705276800, UTC)
    assert out == "2024-01-15T00:00:00+00:00"


def test_to_local_iso_handles_zero_and_none():
    assert uh_sync.to_local_iso(None, UTC) is None
    assert uh_sync.to_local_iso(0, UTC) is None


def test_stats_from_values_basic():
    s = uh_sync.stats_from_values(
        [{"value": 10}, {"value": 20}, {"value": 30}]
    )
    assert s == {"avg": 20.0, "min": 10, "max": 30, "n": 3}


def test_stats_from_values_empty():
    assert uh_sync.stats_from_values([]) == {
        "avg": None,
        "min": None,
        "max": None,
        "n": 0,
    }
    assert uh_sync.stats_from_values(None) == {
        "avg": None,
        "min": None,
        "max": None,
        "n": 0,
    }


def test_stats_from_values_skips_nulls():
    s = uh_sync.stats_from_values(
        [{"value": 10}, {"value": None}, {"value": 30}]
    )
    assert s["n"] == 2
    assert s["avg"] == 20.0


def test_extract_metrics_shape(ring_payload):
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    assert out["date"] == "2024-01-15"
    assert out["_partial"] is False
    assert "sleep" in out
    assert "day" in out
    assert "fetched_at" in out


def test_extract_metrics_sleep_fields(ring_payload):
    """Every sleep field the insights writer needs is present."""
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    s = out["sleep"]
    expected_keys = {
        "score",
        "bedtime_start_local",
        "bedtime_end_local",
        "total_sleep_minutes",
        "time_in_bed_minutes",
        "efficiency_pct",
        "stages",
        "contributors",
        "skin_temp_deviation_c",
        "tosses",
        "restorative_pct",
        "cycles",
        "morning_alertness_minutes",
        "morning_alertness_status",
        "hr",
        "hrv",
        "rhr_night",
        "avg_sleep_hrv",
    }
    assert expected_keys.issubset(s.keys())


def test_extract_metrics_day_fields(ring_payload):
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    d = out["day"]
    expected_keys = {
        "recovery_index",
        "movement_index",
        "vo2_max",
        "steps",
        "active_minutes",
        "inactive_minutes",
        "weekly_active_minutes",
        "movements",
    }
    assert expected_keys.issubset(d.keys())


def test_extract_metrics_partial_flag(ring_payload):
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=True, tz=UTC
    )
    assert out["_partial"] is True


def test_extract_metrics_bedtime_decoded_to_supplied_tz(ring_payload):
    """Bedtime should land on the fixture's anchor day in whatever tz we pass."""
    out_utc = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    out_berlin = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False,
        tz=ZoneInfo("Europe/Berlin"),
    )
    # Same instant, different printed offsets
    assert out_utc["sleep"]["bedtime_start_local"].endswith("+00:00")
    assert out_berlin["sleep"]["bedtime_start_local"].endswith("+01:00")  # CET in January


def test_extract_metrics_stages_contain_minutes(ring_payload):
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    stages = out["sleep"]["stages"]
    for stage_type, vals in stages.items():
        assert stage_type in {"deep_sleep", "light_sleep", "rem_sleep", "awake"}
        assert "minutes" in vals
        assert "percentage" in vals


def test_extract_metrics_contributors_shape(ring_payload):
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    contribs = out["sleep"]["contributors"]
    # The seven score-card contributors
    assert len(contribs) == 7
    for title, c in contribs.items():
        assert "score" in c
        assert "state" in c


def test_extract_metrics_drops_cgm_when_no_data(ring_payload):
    """The fixture has no CGM patch data — sidecar should omit the cgm block."""
    out = uh_sync.extract_metrics(
        ring_payload, day=date(2024, 1, 15), partial=False, tz=UTC
    )
    assert "cgm" not in out


def test_extract_cgm_with_data():
    """Synthetic minimal payload with CGM data → cgm block populated."""
    payload = {
        "data": {
            "metric_data": [
                {
                    "type": "glucose",
                    "object": {
                        "values": [
                            {"value": 90, "timestamp": 0},
                            {"value": 110, "timestamp": 60},
                        ]
                    },
                },
                {"type": "average_glucose", "object": {"value": 100}},
                {"type": "glucose_variability", "object": {"value": 12}},
                {"type": "metabolic_score", "object": {"value": 78}},
                {"type": "hba1c", "object": {"value": 5.2}},
                {"type": "time_in_target", "object": {"value": 88}},
            ]
        }
    }
    cgm = uh_sync.extract_cgm(payload)
    assert cgm is not None
    assert cgm["average_glucose"] == 100
    assert cgm["hba1c"] == 5.2
    assert cgm["readings"]["n"] == 2
    assert cgm["readings"]["avg"] == 100.0


def test_extract_cgm_returns_none_when_empty():
    payload = {
        "data": {
            "metric_data": [
                {"type": "glucose", "object": {"values": []}},
                {"type": "average_glucose", "object": {"value": None}},
                {"type": "metabolic_score", "object": {"value": None}},
            ]
        }
    }
    assert uh_sync.extract_cgm(payload) is None


def test_compute_deltas_basic():
    today = {
        "sleep": {"score": 80, "rhr_night": 58, "avg_sleep_hrv": 70, "total_sleep_minutes": 420},
        "day": {"recovery_index": 85},
    }
    prior = {
        "date": "2024-01-14",
        "sleep": {"score": 65, "rhr_night": 60, "avg_sleep_hrv": 55, "total_sleep_minutes": 300},
        "day": {"recovery_index": 60},
    }
    d = uh_sync.compute_deltas(today, prior)
    assert d["vs_date"] == "2024-01-14"
    assert d["sleep_score"] == 15
    assert d["recovery_index"] == 25
    assert d["rhr_night"] == -2
    assert d["avg_sleep_hrv"] == 15
    assert d["total_sleep_minutes"] == 120


def test_compute_deltas_handles_nulls():
    today = {
        "sleep": {"score": 80, "rhr_night": None, "avg_sleep_hrv": 70, "total_sleep_minutes": None},
        "day": {"recovery_index": 85},
    }
    prior = {
        "date": "2024-01-14",
        "sleep": {"score": 65, "rhr_night": 60, "avg_sleep_hrv": 55, "total_sleep_minutes": 300},
        "day": {"recovery_index": 60},
    }
    d = uh_sync.compute_deltas(today, prior)
    assert d["sleep_score"] == 15
    assert d["rhr_night"] is None  # None propagates
    assert d["total_sleep_minutes"] is None


def test_compute_deltas_no_prior_returns_none():
    today = {"sleep": {}, "day": {}}
    assert uh_sync.compute_deltas(today, None) is None


def test_daterange_inclusive():
    days = list(uh_sync.daterange(date(2024, 1, 1), date(2024, 1, 3)))
    assert days == [date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)]


def test_parse_date():
    assert uh_sync.parse_date("2024-01-15") == date(2024, 1, 15)
