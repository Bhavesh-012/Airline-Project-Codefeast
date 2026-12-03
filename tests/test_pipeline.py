from datetime import date, datetime, timedelta
import pandas as pd


def parse_mixed_date(val):
    """Mirrors Snowflake staging logic: handles ISO strings, timestamps, and Excel serial numbers."""
    if pd.isna(val) or str(val).strip() == "":
        return None
    s = str(val).strip()
    try:
        serial = float(s)
        return (pd.Timestamp("1899-12-30") + pd.to_timedelta(serial, unit="D")).date()
    except ValueError:
        pass
    parsed = pd.to_datetime(s, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def compute_age(dob: date | None, ref_date: date) -> int | None:
    if dob is None:
        return None
    return ref_date.year - dob.year - ((ref_date.month, ref_date.day) < (dob.month, dob.day))


def is_stale_member(flight_date: date | None, ref_date: date) -> bool | None:
    if flight_date is None:
        return None
    return (ref_date - flight_date).days > 90


def test_parse_mixed_date_handles_dirty_aus_samples():
    assert parse_mixed_date(None) is None
    assert parse_mixed_date("2021-13-13") is None
    assert parse_mixed_date("1997-12-13") == date(1997, 12, 13)
    assert parse_mixed_date(44692) == date(2022, 5, 11)


def test_compute_age_calendar_accuracy():
    ref = date(2026, 12, 3)
    assert compute_age(date(1997, 12, 13), ref) == 28  # Birthday not yet reached in Dec 2026
    assert compute_age(date(1998, 3, 12), ref) == 28   # Birthday already passed in Mar 2026
    assert compute_age(None, ref) is None


def test_stale_member_boundary():
    ref = date(2026, 12, 3)
    assert is_stale_member(ref - timedelta(days=90), ref) is False
    assert is_stale_member(ref - timedelta(days=91), ref) is True
    assert is_stale_member(None, ref) is None


def test_latest_record_wins_deduplication():
    df = pd.DataFrame([
        {"unique_id": 3, "country": "AUS", "flight_date": date(2022, 3, 20), "updated_at": datetime(2026, 12, 1)},
        {"unique_id": 3, "country": "USA", "flight_date": date(2026, 11, 15), "updated_at": datetime(2026, 12, 2)},
    ])
    latest = (
        df.sort_values(["flight_date", "updated_at"], ascending=[False, False])
        .drop_duplicates(subset=["unique_id"], keep="first")
    )
    assert len(latest) == 1
    assert latest.iloc[0]["country"] == "USA"