from contextlib import contextmanager
import json
from typing import Any

import psycopg
from psycopg.rows import dict_row

from config import DATA_RETENTION_DAYS, DATABASE_URL, DEFAULT_WATCHLIST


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
            # Remove legacy virtual-league tables if they exist
            cur.execute(
                """
                DROP TABLE IF EXISTS portfolio_snapshots CASCADE;
                DROP TABLE IF EXISTS trades CASCADE;
                DROP TABLE IF EXISTS positions CASCADE;
                DROP TABLE IF EXISTS portfolios CASCADE;
                """
            )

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

                CREATE INDEX IF NOT EXISTS idx_price_history_date
                    ON price_history (trade_date DESC);

                CREATE TABLE IF NOT EXISTS ai_reports (
                    id SERIAL PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    analyzed_at TIMESTAMPTZ DEFAULT NOW(),
                    trade_date DATE,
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

                ALTER TABLE ai_reports ADD COLUMN IF NOT EXISTS trade_date DATE;

                CREATE INDEX IF NOT EXISTS idx_ai_reports_ticker_time
                    ON ai_reports (ticker, analyzed_at DESC);

                CREATE TABLE IF NOT EXISTS kg_nodes (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    node_type TEXT NOT NULL,
                    ticker TEXT,
                    meta JSONB DEFAULT '{}'::jsonb,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS kg_edges (
                    id SERIAL PRIMARY KEY,
                    source_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                    target_id TEXT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
                    relation TEXT NOT NULL,
                    weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
                    sentiment TEXT NOT NULL DEFAULT 'neutral',
                    evidence TEXT DEFAULT '',
                    evidence_type TEXT NOT NULL DEFAULT 'news',
                    evidence_news_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE (source_id, target_id, relation)
                );

                ALTER TABLE kg_edges ADD COLUMN IF NOT EXISTS evidence_type TEXT NOT NULL DEFAULT 'news';
                ALTER TABLE kg_edges ADD COLUMN IF NOT EXISTS evidence_news_ids JSONB NOT NULL DEFAULT '[]'::jsonb;

                CREATE TABLE IF NOT EXISTS kg_news (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    link TEXT UNIQUE NOT NULL,
                    source TEXT DEFAULT '',
                    published TEXT DEFAULT '',
                    sentiment TEXT NOT NULL DEFAULT 'neutral',
                    node_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE INDEX IF NOT EXISTS idx_kg_news_created
                    ON kg_news (created_at DESC);

                CREATE TABLE IF NOT EXISTS stock_notes (
                    ticker TEXT PRIMARY KEY,
                    target_buy DOUBLE PRECISION,
                    target_sell DOUBLE PRECISION,
                    memo TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS alert_logs (
                    id SERIAL PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    rule_key TEXT NOT NULL,
                    trade_date TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'log_only',
                    sent_at TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE (ticker, rule_key, trade_date)
                );

                CREATE INDEX IF NOT EXISTS idx_alert_logs_sent
                    ON alert_logs (sent_at DESC);
                """
            )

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

    purge_old_data(DATA_RETENTION_DAYS)


def purge_old_data(retention_days: int = DATA_RETENTION_DAYS) -> dict[str, int]:
    """Delete price history and AI reports older than retention_days (default 90 days / 3 months)."""
    days = max(7, int(retention_days))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM price_history WHERE trade_date < CURRENT_DATE - (%s * INTERVAL '1 day')",
                (days,),
            )
            deleted_prices = cur.rowcount
            cur.execute(
                "DELETE FROM ai_reports WHERE analyzed_at < NOW() - (%s * INTERVAL '1 day')",
                (days,),
            )
            deleted_reports = cur.rowcount
            cur.execute(
                "DELETE FROM kg_news WHERE created_at < NOW() - (%s * INTERVAL '1 day')",
                (days,),
            )
            deleted_news = cur.rowcount
            cur.execute(
                "DELETE FROM kg_edges WHERE updated_at < NOW() - (%s * INTERVAL '1 day')",
                (days,),
            )
            deleted_edges = cur.rowcount
            cur.execute(
                "DELETE FROM alert_logs WHERE sent_at < NOW() - (%s * INTERVAL '1 day')",
                (days,),
            )
            deleted_alerts = cur.rowcount
    return {
        "retention_days": days,
        "deleted_prices": deleted_prices,
        "deleted_reports": deleted_reports,
        "deleted_news": deleted_news,
        "deleted_edges": deleted_edges,
        "deleted_alerts": deleted_alerts,
    }


def get_db_stats() -> dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS price_rows,
                    MIN(trade_date) AS oldest_price_date,
                    MAX(trade_date) AS newest_price_date
                FROM price_history
                """
            )
            p_stat = cur.fetchone()

            cur.execute("SELECT COUNT(*) AS report_rows FROM ai_reports")
            r_stat = cur.fetchone()

            cur.execute("SELECT COUNT(*) AS node_rows FROM kg_nodes")
            n_stat = cur.fetchone()
            cur.execute("SELECT COUNT(*) AS edge_rows FROM kg_edges")
            e_stat = cur.fetchone()
            cur.execute("SELECT COUNT(*) AS news_rows FROM kg_news")
            nw_stat = cur.fetchone()

            cur.execute("SELECT pg_database_size(current_database()) AS db_bytes")
            size_row = cur.fetchone()

    return {
        "retention_days": DATA_RETENTION_DAYS,
        "price_rows": int(p_stat["price_rows"] or 0),
        "oldest_price_date": str(p_stat["oldest_price_date"]) if p_stat["oldest_price_date"] else None,
        "newest_price_date": str(p_stat["newest_price_date"]) if p_stat["newest_price_date"] else None,
        "report_rows": int(r_stat["report_rows"] or 0),
        "kg_nodes": int(n_stat["node_rows"] or 0),
        "kg_edges": int(e_stat["edge_rows"] or 0),
        "kg_news": int(nw_stat["news_rows"] or 0),
        "db_size_mb": round((size_row["db_bytes"] or 0) / (1024 * 1024), 2),
    }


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
            cur.execute("DELETE FROM price_history WHERE ticker = %s", (ticker,))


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


def get_price_history_rows(ticker: str, days: int = DATA_RETENTION_DAYS) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT trade_date, open, high, low, close, volume
                FROM price_history
                WHERE ticker = %s
                  AND trade_date >= CURRENT_DATE - (%s * INTERVAL '1 day')
                ORDER BY trade_date ASC
                """,
                (ticker, days),
            )
            return list(cur.fetchall())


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
    trade_date: str | None = None,
) -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_reports (
                    ticker, trade_date, action, confidence, score, summary,
                    technical_view, news_view, risks, model_name,
                    price_at_analysis, raw_json
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    ticker,
                    trade_date,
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


# ─── Knowledge Graph CRUD ─────────────────────────────────────────────────────
def upsert_kg_node(
    node_id: str,
    label: str,
    node_type: str,
    ticker: str | None = None,
    meta: dict[str, Any] | None = None,
):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO kg_nodes (id, label, node_type, ticker, meta, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (id) DO UPDATE
                SET label = EXCLUDED.label,
                    node_type = EXCLUDED.node_type,
                    ticker = COALESCE(EXCLUDED.ticker, kg_nodes.ticker),
                    meta = kg_nodes.meta || EXCLUDED.meta,
                    updated_at = NOW()
                """,
                (node_id, label, node_type, ticker, json.dumps(meta or {}, ensure_ascii=False)),
            )


def upsert_kg_edge(
    source_id: str,
    target_id: str,
    relation: str,
    weight: float = 1.0,
    sentiment: str = "neutral",
    evidence: str = "",
    evidence_type: str = "news",
    evidence_news_ids: list[int] | None = None,
):
    if source_id == target_id:
        return
    new_ids = sorted(set(int(x) for x in (evidence_news_ids or [])))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, evidence_news_ids FROM kg_edges
                WHERE source_id = %s AND target_id = %s AND relation = %s
                """,
                (source_id, target_id, relation),
            )
            existing = cur.fetchone()
            if existing:
                merged_ids = sorted(set(existing["evidence_news_ids"] or []) | set(new_ids))
                cur.execute(
                    """
                    UPDATE kg_edges
                    SET weight = %s,
                        sentiment = %s,
                        evidence = CASE WHEN %s <> '' THEN %s ELSE evidence END,
                        evidence_type = %s,
                        evidence_news_ids = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        float(weight),
                        sentiment,
                        evidence[:300],
                        evidence[:300],
                        evidence_type,
                        json.dumps(merged_ids),
                        existing["id"],
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO kg_edges (
                        source_id, target_id, relation, weight, sentiment,
                        evidence, evidence_type, evidence_news_ids, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    """,
                    (
                        source_id,
                        target_id,
                        relation,
                        float(weight),
                        sentiment,
                        evidence[:300],
                        evidence_type,
                        json.dumps(new_ids),
                    ),
                )


def upsert_kg_news(
    title: str,
    link: str,
    source: str,
    published: str,
    sentiment: str,
    node_ids: list[str],
) -> int | None:
    if not title or not link:
        return None
    clean_ids = sorted(set(node_ids))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, node_ids FROM kg_news WHERE link = %s", (link,))
            existing = cur.fetchone()
            if existing:
                merged = sorted(set(existing["node_ids"] or []) | set(clean_ids))
                cur.execute(
                    """
                    UPDATE kg_news
                    SET node_ids = %s,
                        sentiment = CASE WHEN %s <> 'neutral' THEN %s ELSE sentiment END,
                        created_at = NOW()
                    WHERE id = %s
                    """,
                    (json.dumps(merged, ensure_ascii=False), sentiment, sentiment, existing["id"]),
                )
                return int(existing["id"])
            else:
                cur.execute(
                    """
                    INSERT INTO kg_news (title, link, source, published, sentiment, node_ids, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, NOW())
                    RETURNING id
                    """,
                    (title, link, source, published, sentiment, json.dumps(clean_ids, ensure_ascii=False)),
                )
                return int(cur.fetchone()["id"])


def clear_kg_graph_structure():
    """Clears nodes & edges before a clean evidence-only rebuild while keeping 90-day news archive."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM kg_edges")
            cur.execute("DELETE FROM kg_nodes")


def get_full_kg() -> dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, label, node_type, ticker, meta, updated_at FROM kg_nodes ORDER BY node_type, label")
            nodes = list(cur.fetchall())
            cur.execute(
                """
                SELECT id, source_id, target_id, relation, weight, sentiment,
                       evidence, evidence_type, evidence_news_ids, updated_at
                FROM kg_edges
                ORDER BY weight DESC, updated_at DESC
                """
            )
            edges = list(cur.fetchall())
            cur.execute(
                """
                SELECT id, title, link, source, published, sentiment, node_ids, created_at
                FROM kg_news
                ORDER BY created_at DESC
                LIMIT 150
                """
            )
            news = list(cur.fetchall())
    return {"nodes": nodes, "edges": edges, "news": news}


def get_kg_news_by_ids(news_ids: list[int]) -> list[dict[str, Any]]:
    if not news_ids:
        return []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, link, source, published, sentiment, node_ids, created_at
                FROM kg_news
                WHERE id = ANY(%s)
                ORDER BY created_at DESC
                """,
                ([int(x) for x in news_ids],),
            )
            return list(cur.fetchall())


def get_kg_news_for_nodes(node_ids: list[str], limit: int = 20) -> list[dict[str, Any]]:
    if not node_ids:
        return []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, title, link, source, published, sentiment, node_ids, created_at
                FROM kg_news
                WHERE EXISTS (
                    SELECT 1 FROM jsonb_array_elements_text(node_ids) AS nid
                    WHERE nid = ANY(%s)
                )
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (node_ids, limit),
            )
            return list(cur.fetchall())


# ─── Stock Investment Notes (Permanent — NOT purged by 90-day retention) ──────
def get_stock_note(ticker: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM stock_notes WHERE ticker = %s", (ticker,))
            return cur.fetchone()


def get_all_stock_notes() -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM stock_notes ORDER BY updated_at DESC")
            return list(cur.fetchall())


def upsert_stock_note(
    ticker: str,
    memo: str,
    target_buy: float | None = None,
    target_sell: float | None = None,
):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO stock_notes (ticker, target_buy, target_sell, memo, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (ticker) DO UPDATE
                SET target_buy = EXCLUDED.target_buy,
                    target_sell = EXCLUDED.target_sell,
                    memo = EXCLUDED.memo,
                    updated_at = NOW()
                """,
                (ticker, target_buy, target_sell, memo),
            )


# ─── Alert Logs (90-day retention) ────────────────────────────────────────────
def has_alert_been_sent(ticker: str, rule_key: str, trade_date: str) -> bool:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM alert_logs
                WHERE ticker = %s AND rule_key = %s AND trade_date = %s
                """,
                (ticker, rule_key, trade_date or ""),
            )
            return cur.fetchone() is not None


def log_alert(ticker: str, rule_key: str, trade_date: str, message: str, channel: str = "log_only"):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO alert_logs (ticker, rule_key, trade_date, message, channel, sent_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (ticker, rule_key, trade_date) DO UPDATE
                SET message = EXCLUDED.message, channel = EXCLUDED.channel, sent_at = NOW()
                """,
                (ticker, rule_key, trade_date or "", message[:400], channel),
            )


def get_recent_alerts(limit: int = 15) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, ticker, rule_key, trade_date, message, channel, sent_at
                FROM alert_logs
                ORDER BY sent_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return list(cur.fetchall())
