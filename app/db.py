from contextlib import contextmanager
from datetime import date, datetime
import json
from typing import Any

import psycopg
from psycopg.rows import dict_row

from config import (
    DATABASE_URL,
    DEFAULT_PORTFOLIOS,
    DEFAULT_WATCHLIST,
    INITIAL_CAPITAL_KRW,
)


@contextmanager
def get_conn():
    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS watchlist (
                    ticker TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    market TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    added_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS price_history (
                    ticker TEXT NOT NULL,
                    trade_date DATE NOT NULL,
                    open DOUBLE PRECISION,
                    high DOUBLE PRECISION,
                    low DOUBLE PRECISION,
                    close DOUBLE PRECISION NOT NULL,
                    volume BIGINT,
                    PRIMARY KEY (ticker, trade_date)
                );

                CREATE TABLE IF NOT EXISTS ai_reports (
                    id SERIAL PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    analyzed_at TIMESTAMPTZ DEFAULT NOW(),
                    action TEXT NOT NULL,
                    confidence INTEGER NOT NULL,
                    score INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    technical_view TEXT,
                    news_view TEXT,
                    risks TEXT,
                    model_name TEXT,
                    price_at_analysis DOUBLE PRECISION,
                    raw_json JSONB
                );

                CREATE TABLE IF NOT EXISTS portfolios (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT,
                    initial_cash_krw DOUBLE PRECISION NOT NULL,
                    cash_krw DOUBLE PRECISION NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS positions (
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    ticker TEXT NOT NULL,
                    quantity DOUBLE PRECISION NOT NULL,
                    avg_price DOUBLE PRECISION NOT NULL,
                    currency TEXT NOT NULL,
                    PRIMARY KEY (portfolio_id, ticker)
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id SERIAL PRIMARY KEY,
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    ticker TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity DOUBLE PRECISION NOT NULL,
                    price DOUBLE PRECISION NOT NULL,
                    currency TEXT NOT NULL,
                    fx_rate DOUBLE PRECISION NOT NULL,
                    amount_krw DOUBLE PRECISION NOT NULL,
                    reason TEXT,
                    executed_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS portfolio_snapshots (
                    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                    snap_date DATE NOT NULL,
                    cash_krw DOUBLE PRECISION NOT NULL,
                    equity_krw DOUBLE PRECISION NOT NULL,
                    total_krw DOUBLE PRECISION NOT NULL,
                    return_pct DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (portfolio_id, snap_date)
                );
                """
            )

            # Seed default watchlist only if empty
            cur.execute("SELECT COUNT(*) AS cnt FROM watchlist")
            if cur.fetchone()["cnt"] == 0:
                cur.executemany(
                    """
                    INSERT INTO watchlist (ticker, name, market, currency)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (ticker) DO NOTHING
                    """,
                    DEFAULT_WATCHLIST,
                )

            # Seed default portfolios
            for pid, pname, desc in DEFAULT_PORTFOLIOS:
                cur.execute(
                    """
                    INSERT INTO portfolios (id, name, description, initial_cash_krw, cash_krw)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (pid, pname, desc, INITIAL_CAPITAL_KRW, INITIAL_CAPITAL_KRW),
                )


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM app_settings WHERE key = %s", (key,))
            row = cur.fetchone()
            return row["value"] if row else default


def set_setting(key: str, value: str):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (key) DO UPDATE
                SET value = EXCLUDED.value, updated_at = NOW()
                """,
                (key, value),
            )


def get_watchlist(active_only: bool = True) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if active_only:
                cur.execute(
                    "SELECT * FROM watchlist WHERE active = TRUE ORDER BY market, ticker"
                )
            else:
                cur.execute("SELECT * FROM watchlist ORDER BY market, ticker")
            return list(cur.fetchall())


def add_watchlist_item(ticker: str, name: str, market: str, currency: str):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO watchlist (ticker, name, market, currency, active)
                VALUES (%s, %s, %s, %s, TRUE)
                ON CONFLICT (ticker) DO UPDATE
                SET name = EXCLUDED.name, market = EXCLUDED.market,
                    currency = EXCLUDED.currency, active = TRUE
                """,
                (ticker, name, market, currency),
            )


def remove_watchlist_item(ticker: str):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM watchlist WHERE ticker = %s", (ticker,))


def upsert_price_history(ticker: str, rows: list[tuple]):
    if not rows:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO price_history (ticker, trade_date, open, high, low, close, volume)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticker, trade_date) DO UPDATE
                SET open = EXCLUDED.open,
                    high = EXCLUDED.high,
                    low = EXCLUDED.low,
                    close = EXCLUDED.close,
                    volume = EXCLUDED.volume
                """,
                rows,
            )


def save_ai_report(
    ticker: str,
    action: str,
    confidence: int,
    score: int,
    summary: str,
    technical_view: str,
    news_view: str,
    risks: str,
    model_name: str,
    price_at_analysis: float,
    raw_json: dict[str, Any],
) -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_reports (
                    ticker, action, confidence, score, summary,
                    technical_view, news_view, risks, model_name,
                    price_at_analysis, raw_json
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    ticker,
                    action,
                    confidence,
                    score,
                    summary,
                    technical_view,
                    news_view,
                    risks,
                    model_name,
                    price_at_analysis,
                    json.dumps(raw_json, ensure_ascii=False),
                ),
            )
            return cur.fetchone()["id"]


def get_ai_reports(ticker: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if ticker:
                cur.execute(
                    """
                    SELECT * FROM ai_reports
                    WHERE ticker = %s
                    ORDER BY analyzed_at DESC
                    LIMIT %s
                    """,
                    (ticker, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM ai_reports
                    ORDER BY analyzed_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            return list(cur.fetchall())


def get_latest_ai_report(ticker: str) -> dict[str, Any] | None:
    rows = get_ai_reports(ticker=ticker, limit=1)
    return rows[0] if rows else None


def get_portfolios() -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM portfolios ORDER BY id")
            return list(cur.fetchall())


def get_positions(portfolio_id: str | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if portfolio_id:
                cur.execute(
                    """
                    SELECT p.*, COALESCE(w.name, p.ticker) AS stock_name
                    FROM positions p
                    LEFT JOIN watchlist w ON p.ticker = w.ticker
                    WHERE p.portfolio_id = %s AND p.quantity > 0
                    ORDER BY p.ticker
                    """,
                    (portfolio_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT p.*, COALESCE(w.name, p.ticker) AS stock_name
                    FROM positions p
                    LEFT JOIN watchlist w ON p.ticker = w.ticker
                    WHERE p.quantity > 0
                    ORDER BY p.portfolio_id, p.ticker
                    """
                )
            return list(cur.fetchall())


def get_trades(portfolio_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if portfolio_id:
                cur.execute(
                    """
                    SELECT t.*, COALESCE(w.name, t.ticker) AS stock_name, pf.name AS portfolio_name
                    FROM trades t
                    LEFT JOIN watchlist w ON t.ticker = w.ticker
                    JOIN portfolios pf ON t.portfolio_id = pf.id
                    WHERE t.portfolio_id = %s
                    ORDER BY t.executed_at DESC
                    LIMIT %s
                    """,
                    (portfolio_id, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT t.*, COALESCE(w.name, t.ticker) AS stock_name, pf.name AS portfolio_name
                    FROM trades t
                    LEFT JOIN watchlist w ON t.ticker = w.ticker
                    JOIN portfolios pf ON t.portfolio_id = pf.id
                    ORDER BY t.executed_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            return list(cur.fetchall())


def get_snapshots(portfolio_id: str | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if portfolio_id:
                cur.execute(
                    """
                    SELECT s.*, pf.name AS portfolio_name
                    FROM portfolio_snapshots s
                    JOIN portfolios pf ON s.portfolio_id = pf.id
                    WHERE s.portfolio_id = %s
                    ORDER BY s.snap_date ASC
                    """,
                    (portfolio_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT s.*, pf.name AS portfolio_name
                    FROM portfolio_snapshots s
                    JOIN portfolios pf ON s.portfolio_id = pf.id
                    ORDER BY s.snap_date ASC
                    """
                )
            return list(cur.fetchall())


def reset_league():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM positions")
            cur.execute("DELETE FROM trades")
            cur.execute("DELETE FROM portfolio_snapshots")
            cur.execute(
                "UPDATE portfolios SET cash_krw = initial_cash_krw, created_at = NOW()"
            )
