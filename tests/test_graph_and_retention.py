from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

import db
from graph_rag import _compute_return_correlations, _infer_sentiment


def test_infer_sentiment_korean_and_english():
    assert _infer_sentiment("삼성전자 HBM 수주 확대 및 호실적 기대") == "positive"
    assert _infer_sentiment("반도체 관세 우려 및 실적 부진 하락") == "negative"
    assert _infer_sentiment("정기 주주총회 개최 안내") == "neutral"


def test_compute_return_correlations_threshold_and_overlap_guard():
    dates = pd.bdate_range("2026-01-05", periods=45)
    rng = np.random.default_rng(7)
    base_ret = rng.normal(0.001, 0.02, len(dates))
    p_a = 100 * np.cumprod(1 + base_ret)
    p_b = 200 * np.cumprod(1 + base_ret * 0.95 + rng.normal(0, 0.002, len(dates)))
    p_c = 50 * np.cumprod(1 + rng.normal(0.0, 0.02, len(dates)))

    def _rows(prices):
        return [{"trade_date": d.date(), "close": float(p)} for d, p in zip(dates, prices)]

    mock_map = {"A": _rows(p_a), "B": _rows(p_b), "C": _rows(p_c), "SHORT": _rows(p_a[:10])}

    with patch("graph_rag.get_price_history_rows", side_effect=lambda tk, days=90: mock_map[tk]):
        corrs = _compute_return_correlations(["A", "B", "C", "SHORT"])

    pairs = {(c["a"], c["b"]) for c in corrs}
    assert ("A", "B") in pairs
    assert all("SHORT" not in pair for pair in pairs)
    ab = [c for c in corrs if (c["a"], c["b"]) == ("A", "B")][0]
    assert ab["corr"] >= 0.85
    assert ab["days"] >= 25


def test_purge_old_data_enforces_min_floor_and_cleans_all_tables():
    fake_cur = MagicMock()
    fake_cur.rowcount = 3
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.__enter__.return_value = fake_cur

    @contextmanager
    def _fake_get_conn():
        yield fake_conn

    with patch.object(db, "get_conn", _fake_get_conn):
        res = db.purge_old_data(retention_days=2)

    # Enforces minimum 7-day safety floor
    assert res["retention_days"] == 7
    assert res["deleted_prices"] == 3
    assert res["deleted_alerts"] == 3
    assert fake_cur.execute.call_count == 5
