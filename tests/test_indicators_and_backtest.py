from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from data_fetcher import add_technical_indicators, fetch_ohlcv_with_indicators
from simulator import (
    classify_technical_signal,
    compare_all_strategies,
    evaluate_stock_scorecard,
    run_backtest,
)


def _make_ohlcv(days: int = 180, start_price: float = 100.0, drift: float = 0.25) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-02", periods=days)
    rng = np.random.default_rng(42)
    wave = np.sin(np.linspace(0, 6 * np.pi, days)) * 6.0
    trend = np.linspace(0, drift * days, days)
    noise = rng.normal(0, 0.8, days)
    close = np.maximum(10.0, start_price + trend + wave + noise)
    return pd.DataFrame(
        {
            "Open": close * 0.995,
            "High": close * 1.015,
            "Low": close * 0.985,
            "Close": close,
            "Volume": rng.integers(100_000, 500_000, size=days),
        },
        index=dates,
    )


def test_add_technical_indicators_bounds():
    df = _make_ohlcv(140)
    ind = add_technical_indicators(df)
    assert {"SMA5", "SMA20", "SMA60", "RSI14", "MACD", "BB_UPPER", "BB_LOWER", "VOL_RATIO"}.issubset(ind.columns)
    valid_rsi = ind["RSI14"].dropna()
    assert not valid_rsi.empty
    assert (valid_rsi >= 0).all() and (valid_rsi <= 100).all()
    bb_valid = ind.dropna(subset=["BB_UPPER", "BB_MID", "BB_LOWER"])
    assert (bb_valid["BB_UPPER"] >= bb_valid["BB_MID"]).all()
    assert (bb_valid["BB_MID"] >= bb_valid["BB_LOWER"]).all()


def test_fetch_ohlcv_with_indicators_warmup_fills_sma60_from_day_one():
    full_raw = _make_ohlcv(200)
    with patch("data_fetcher.fetch_ohlcv", return_value=full_raw) as mock_fetch:
        sliced = fetch_ohlcv_with_indicators("005930.KS", period="3mo", save_db=False)
        mock_fetch.assert_called_once_with("005930.KS", period="1y", save_db=False)
    assert len(sliced) > 40
    assert sliced["SMA60"].isna().sum() == 0
    assert sliced["RSI14"].isna().sum() == 0


@pytest.mark.parametrize("strategy", ["SMA_CROSS", "RSI_REVERSAL", "BB_REVERSION", "MONTHLY_DCA"])
def test_run_backtest_all_strategies(strategy: str):
    df = _make_ohlcv(180)
    res = run_backtest(df, strategy=strategy, initial_capital=10_000_000)
    m = res["metrics"]
    assert m["final_value"] > 0
    assert m["mdd_pct"] <= 0
    assert isinstance(m["num_trades"], int)
    assert len(res["equity_df"]) == len(df)


def test_run_backtest_insufficient_data_raises():
    df = _make_ohlcv(15)
    with pytest.raises(ValueError, match="최소 30거래일"):
        run_backtest(df, strategy="SMA_CROSS")


def test_compare_all_strategies_includes_benchmark_and_sorts_desc():
    df = _make_ohlcv(180)
    rows = compare_all_strategies(df)
    assert len(rows) == 5
    strategies = {r["strategy"] for r in rows}
    assert strategies == {"SMA_CROSS", "RSI_REVERSAL", "BB_REVERSION", "MONTHLY_DCA", "BUY_AND_HOLD"}
    returns = [r["total_return_pct"] for r in rows]
    assert returns == sorted(returns, reverse=True)


def test_classify_signal_and_scorecard_ranges():
    label, tone = classify_technical_signal({"rsi14": 25.0, "sma20": 100, "sma60": 110})
    assert (label, tone) == ("과매도", "buy")

    label2, tone2 = classify_technical_signal({"rsi14": 74.0})
    assert (label2, tone2) == ("과매수", "sell")

    sc = evaluate_stock_scorecard(
        "NVDA",
        "NVIDIA",
        {
            "close": 130.0,
            "sma20": 120.0,
            "sma60": 110.0,
            "rsi14": 58.0,
            "macd": 2.1,
            "macd_signal": 1.5,
            "bb_upper": 140.0,
            "bb_lower": 105.0,
            "vol_ratio": 1.9,
            "ret_1d_pct": 2.4,
        },
        {"from_52w_high_pct": -1.5},
    )
    assert 0 <= sc["score"] <= 100
    assert len(sc["checks"]) == 5
    assert sc["grade"] == "강세 양호"
    assert len(sc["signals"]) >= 1
