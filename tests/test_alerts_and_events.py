from datetime import date, datetime

from alerts import evaluate_alert_triggers
from data_fetcher import extract_calendar_events, get_market_session_status


def test_evaluate_alert_triggers_target_and_rsi():
    snapshots = [
        {"ticker": "005930.KS", "name": "삼성전자", "currency": "KRW", "date": "2026-04-01", "close": 68000, "rsi14": 28.5},
        {"ticker": "NVDA", "name": "NVIDIA", "currency": "USD", "date": "2026-04-01", "close": 152.0, "rsi14": 73.2},
        {"ticker": "AAPL", "name": "Apple", "currency": "USD", "date": "2026-04-01", "close": 210.0, "rsi14": 52.0},
    ]
    notes = {
        "005930.KS": {"target_buy": 70000, "target_sell": 90000},
        "NVDA": {"target_buy": 100.0, "target_sell": 150.0},
        "AAPL": {"target_buy": 180.0, "target_sell": 250.0},
    }

    triggers = evaluate_alert_triggers(snapshots, notes, rsi_low=30.0, rsi_high=70.0)
    keys = {(t["ticker"], t["rule_key"]) for t in triggers}
    assert ("005930.KS", "TARGET_BUY") in keys
    assert ("005930.KS", "RSI_OVERSOLD") in keys
    assert ("NVDA", "TARGET_SELL") in keys
    assert ("NVDA", "RSI_OVERBOUGHT") in keys
    assert all(t["ticker"] != "AAPL" for t in triggers)


def test_extract_calendar_events_parses_real_dates_and_ignores_missing():
    ref = date(2026, 4, 10)
    cal = {
        "Earnings Date": [datetime(2026, 4, 24, 16, 0)],
        "Earnings Average": 2.45,
        "Ex-Dividend Date": date(2026, 4, 15),
    }
    events = extract_calendar_events(cal, {}, today=ref)
    assert len(events) == 2
    assert events[0]["type"] == "dividend"
    assert events[0]["d_label"] == "D-5"
    assert events[1]["type"] == "earnings"
    assert events[1]["d_label"] == "D-14"
    assert "2.45" in events[1]["detail"]

    # Must not fabricate events when upstream returns empty data
    assert extract_calendar_events({}, {}, today=ref) == []


def test_market_session_status_structure():
    status = get_market_session_status(
        [
            {"symbol": "^KS11", "date": "2026-04-01"},
            {"symbol": "^GSPC", "date": "2026-04-01"},
        ]
    )
    assert set(status.keys()) == {"KR", "US"}
    assert status["KR"]["latest_date"] == "04-01"
    assert status["US"]["latest_date"] == "04-01"
