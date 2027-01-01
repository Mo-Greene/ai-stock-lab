import os
from typing import Any

import requests

from db import (
    get_all_stock_notes,
    get_setting,
    has_alert_been_sent,
    log_alert,
)


def get_alert_config() -> dict[str, Any]:
    enabled_raw = get_setting("alert_enabled", "false").strip().lower()
    discord_url = (get_setting("alert_discord_webhook", "") or os.getenv("DISCORD_WEBHOOK_URL", "")).strip()
    tg_token = (get_setting("alert_telegram_token", "") or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    tg_chat_id = (get_setting("alert_telegram_chat_id", "") or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    try:
        rsi_low = float(get_setting("alert_rsi_low", "30"))
    except ValueError:
        rsi_low = 30.0
    try:
        rsi_high = float(get_setting("alert_rsi_high", "70"))
    except ValueError:
        rsi_high = 70.0

    return {
        "enabled": enabled_raw in ("true", "1", "yes", "on"),
        "discord_webhook": discord_url,
        "telegram_token": tg_token,
        "telegram_chat_id": tg_chat_id,
        "rsi_low": rsi_low,
        "rsi_high": rsi_high,
        "discord_configured": bool(discord_url),
        "telegram_configured": bool(tg_token and tg_chat_id),
        "any_configured": bool(discord_url or (tg_token and tg_chat_id)),
    }


def _fmt_price(val: float, currency: str = "KRW") -> str:
    if currency == "KRW":
        return f"₩{round(val):,}"
    return f"${val:,.2f}"


def evaluate_alert_triggers(
    stock_snapshots: list[dict[str, Any]],
    notes_map: dict[str, dict[str, Any]],
    rsi_low: float = 30.0,
    rsi_high: float = 70.0,
) -> list[dict[str, Any]]:
    """
    Pure trigger evaluator for target buy/sell prices (from stock_notes)
    and RSI oversold/overbought thresholds.
    """
    triggers: list[dict[str, Any]] = []
    for snap in stock_snapshots:
        ticker = str(snap.get("ticker", "")).strip().upper()
        name = str(snap.get("name") or ticker)
        currency = str(snap.get("currency") or "KRW")
        trade_date = str(snap.get("date") or "")
        close = snap.get("close")
        rsi = snap.get("rsi14")
        if not ticker or close is None:
            continue
        close_f = float(close)
        note = notes_map.get(ticker) or {}

        tb = note.get("target_buy")
        if tb is not None and float(tb) > 0 and close_f <= float(tb):
            triggers.append(
                {
                    "ticker": ticker,
                    "name": name,
                    "date": trade_date,
                    "rule_key": "TARGET_BUY",
                    "title": f"[목표 매수가 도달] {name} ({ticker})",
                    "detail": f"현재가 {_fmt_price(close_f, currency)} ≤ 목표 매수가 {_fmt_price(float(tb), currency)}",
                }
            )

        ts = note.get("target_sell")
        if ts is not None and float(ts) > 0 and close_f >= float(ts):
            triggers.append(
                {
                    "ticker": ticker,
                    "name": name,
                    "date": trade_date,
                    "rule_key": "TARGET_SELL",
                    "title": f"[목표 매도가 도달] {name} ({ticker})",
                    "detail": f"현재가 {_fmt_price(close_f, currency)} ≥ 목표 매도가 {_fmt_price(float(ts), currency)}",
                }
            )

        if rsi is not None:
            rsi_f = float(rsi)
            if rsi_low > 0 and rsi_f <= rsi_low:
                triggers.append(
                    {
                        "ticker": ticker,
                        "name": name,
                        "date": trade_date,
                        "rule_key": "RSI_OVERSOLD",
                        "title": f"[RSI 과매도] {name} ({ticker})",
                        "detail": f"RSI(14) {rsi_f:.1f} ≤ {rsi_low:.0f} · 현재가 {_fmt_price(close_f, currency)}",
                    }
                )
            elif rsi_high > 0 and rsi_f >= rsi_high:
                triggers.append(
                    {
                        "ticker": ticker,
                        "name": name,
                        "date": trade_date,
                        "rule_key": "RSI_OVERBOUGHT",
                        "title": f"[RSI 과매수] {name} ({ticker})",
                        "detail": f"RSI(14) {rsi_f:.1f} ≥ {rsi_high:.0f} · 현재가 {_fmt_price(close_f, currency)}",
                    }
                )

    return triggers


def send_webhook_message(
    text: str,
    discord_url: str = "",
    tg_token: str = "",
    tg_chat_id: str = "",
    timeout: int = 8,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    if discord_url:
        try:
            r = requests.post(discord_url, json={"content": text}, timeout=timeout)
            results["discord"] = {"ok": 200 <= r.status_code < 300, "status": r.status_code}
        except Exception as e:
            results["discord"] = {"ok": False, "error": str(e)}

    if tg_token and tg_chat_id:
        try:
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            r = requests.post(
                url,
                json={"chat_id": tg_chat_id, "text": text, "disable_web_page_preview": True},
                timeout=timeout,
            )
            results["telegram"] = {"ok": 200 <= r.status_code < 300, "status": r.status_code}
        except Exception as e:
            results["telegram"] = {"ok": False, "error": str(e)}

    return results


def check_and_dispatch_alerts(stock_snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Evaluates alert triggers against snapshots, deduplicates by (ticker, rule_key, trade_date),
    logs triggered items, and dispatches webhooks when enabled.
    """
    cfg = get_alert_config()
    notes_rows = get_all_stock_notes()
    notes_map = {n["ticker"]: n for n in notes_rows}
    triggers = evaluate_alert_triggers(
        stock_snapshots,
        notes_map,
        rsi_low=cfg["rsi_low"],
        rsi_high=cfg["rsi_high"],
    )

    new_triggers = [
        t for t in triggers
        if not has_alert_been_sent(t["ticker"], t["rule_key"], t["date"])
    ]
    if not new_triggers:
        return {"matched": len(triggers), "sent": 0, "skipped_duplicate": len(triggers)}

    sent_channels = []
    dispatched_ok = False
    if cfg["enabled"] and cfg["any_configured"]:
        lines = ["STOCKLAB 시그널 알림"]
        for t in new_triggers:
            lines.append(f"- {t['title']}: {t['detail']}")
        body = "\n".join(lines)
        res = send_webhook_message(
            body,
            discord_url=cfg["discord_webhook"],
            tg_token=cfg["telegram_token"],
            tg_chat_id=cfg["telegram_chat_id"],
        )
        for ch, info in res.items():
            if info.get("ok"):
                sent_channels.append(ch)
        dispatched_ok = bool(sent_channels)

    channel_label = ",".join(sent_channels) if sent_channels else ("log_only" if not cfg["enabled"] else "failed")
    for t in new_triggers:
        log_alert(
            ticker=t["ticker"],
            rule_key=t["rule_key"],
            trade_date=t["date"],
            message=f"{t['title']} · {t['detail']}",
            channel=channel_label,
        )

    return {
        "matched": len(triggers),
        "new": len(new_triggers),
        "sent": len(new_triggers) if dispatched_ok else 0,
        "channels": sent_channels,
    }
