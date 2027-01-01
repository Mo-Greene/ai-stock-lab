from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from ai_analyzer import analyze_stock_with_ai, get_active_gemini_config
from data_fetcher import (
    add_technical_indicators,
    fetch_ohlcv,
    fetch_usd_krw_rate,
)
from db import (
    get_conn,
    get_latest_ai_report,
    get_portfolios,
    get_positions,
    get_watchlist,
)


def run_backtest(
    df: pd.DataFrame,
    strategy: str,
    initial_capital: float = 10_000_000.0,
    fee_pct: float = 0.015,
    stop_loss_pct: float = 0.0,
    take_profit_pct: float = 0.0,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Runs historical backtest on an OHLCV DataFrame (with or without indicators).
    Supported strategies:
      - 'SMA_CROSS': short_window, long_window
      - 'RSI_REVERSAL': rsi_buy, rsi_sell
      - 'BB_REVERSION': bb_window, bb_std
      - 'MONTHLY_DCA': equal monthly installment
    """
    params = params or {}
    data = add_technical_indicators(df)
    if len(data) < 30:
        raise ValueError("백테스팅을 위한 데이터가 부족합니다 (최소 30거래일 필요).")

    fee_rate = fee_pct / 100.0
    close = data["Close"]

    # Prepare strategy signals
    if strategy == "SMA_CROSS":
        sw = int(params.get("short_window", 20))
        lw = int(params.get("long_window", 60))
        data["STRAT_FAST"] = close.rolling(sw).mean()
        data["STRAT_SLOW"] = close.rolling(lw).mean()
    elif strategy == "BB_REVERSION":
        bw = int(params.get("bb_window", 20))
        bstd = float(params.get("bb_std", 2.0))
        mid = close.rolling(bw).mean()
        std = close.rolling(bw).std()
        data["STRAT_BB_MID"] = mid
        data["STRAT_BB_UP"] = mid + bstd * std
        data["STRAT_BB_LOW"] = mid - bstd * std

    cash = float(initial_capital)
    shares = 0.0
    entry_price = 0.0
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []

    # Buy & Hold benchmark
    bh_start_price = float(close.iloc[0])
    bh_shares = (initial_capital * (1 - fee_rate)) / bh_start_price

    # For monthly DCA
    months = sorted(set((idx.year, idx.month) for idx in data.index))
    dca_chunk = initial_capital / max(len(months), 1)
    bought_months: set[tuple[int, int]] = set()

    for i, (idx, row) in enumerate(data.iterrows()):
        price = float(row["Close"])
        if price <= 0 or np.isnan(price):
            continue

        if strategy == "MONTHLY_DCA":
            ym = (idx.year, idx.month)
            if ym not in bought_months and cash >= 1.0:
                spend = min(cash, dca_chunk)
                qty = (spend * (1 - fee_rate)) / price
                shares += qty
                cash -= spend
                bought_months.add(ym)
                trades.append(
                    {
                        "date": idx,
                        "side": "BUY",
                        "price": price,
                        "quantity": qty,
                        "pnl_pct": None,
                        "reason": f"{ym[0]}-{ym[1]:02d} 월 적립식 매수",
                    }
                )
        else:
            # Check stop-loss / take-profit first when holding
            sold_this_bar = False
            if shares > 0 and entry_price > 0:
                curr_pnl = (price / entry_price - 1) * 100
                sell_reason = None
                if stop_loss_pct > 0 and curr_pnl <= -stop_loss_pct:
                    sell_reason = f"손절 ({curr_pnl:.1f}%)"
                elif take_profit_pct > 0 and curr_pnl >= take_profit_pct:
                    sell_reason = f"익절 (+{curr_pnl:.1f}%)"

                if sell_reason:
                    cash += shares * price * (1 - fee_rate)
                    trades.append(
                        {
                            "date": idx,
                            "side": "SELL",
                            "price": price,
                            "quantity": shares,
                            "pnl_pct": round(curr_pnl, 2),
                            "reason": sell_reason,
                        }
                    )
                    shares = 0.0
                    entry_price = 0.0
                    sold_this_bar = True

            # Strategy entry/exit signals
            buy_signal = False
            sell_signal = False
            buy_reason = ""
            sell_reason = ""

            if strategy == "SMA_CROSS":
                fast = row.get("STRAT_FAST")
                slow = row.get("STRAT_SLOW")
                if pd.notna(fast) and pd.notna(slow):
                    if fast > slow:
                        buy_signal = True
                        buy_reason = f"골든크로스/정배열 (SMA{params.get('short_window', 20)}>{params.get('long_window', 60)})"
                    elif fast < slow:
                        sell_signal = True
                        sell_reason = f"데드크로스/역배열 (SMA{params.get('short_window', 20)}<{params.get('long_window', 60)})"

            elif strategy == "RSI_REVERSAL":
                rsi = row.get("RSI14")
                rsi_buy = float(params.get("rsi_buy", 32))
                rsi_sell = float(params.get("rsi_sell", 70))
                if pd.notna(rsi):
                    if rsi <= rsi_buy:
                        buy_signal = True
                        buy_reason = f"RSI 과매도 ({rsi:.1f} <= {rsi_buy:.0f})"
                    elif rsi >= rsi_sell:
                        sell_signal = True
                        sell_reason = f"RSI 과매수 ({rsi:.1f} >= {rsi_sell:.0f})"

            elif strategy == "BB_REVERSION":
                up = row.get("STRAT_BB_UP")
                low = row.get("STRAT_BB_LOW")
                mid = row.get("STRAT_BB_MID")
                if pd.notna(up) and pd.notna(low):
                    if price <= low:
                        buy_signal = True
                        buy_reason = "볼린저 하단 터치 매수"
                    elif price >= up:
                        sell_signal = True
                        sell_reason = "볼린저 상단 도달 매도"

            if not sold_this_bar:
                if shares == 0 and buy_signal and cash > 0:
                    qty = (cash * (1 - fee_rate)) / price
                    shares = qty
                    entry_price = price
                    cash = 0.0
                    trades.append(
                        {
                            "date": idx,
                            "side": "BUY",
                            "price": price,
                            "quantity": qty,
                            "pnl_pct": None,
                            "reason": buy_reason,
                        }
                    )
                elif shares > 0 and sell_signal:
                    curr_pnl = (price / entry_price - 1) * 100 if entry_price else 0.0
                    cash += shares * price * (1 - fee_rate)
                    trades.append(
                        {
                            "date": idx,
                            "side": "SELL",
                            "price": price,
                            "quantity": shares,
                            "pnl_pct": round(curr_pnl, 2),
                            "reason": sell_reason,
                        }
                    )
                    shares = 0.0
                    entry_price = 0.0

        total_val = cash + shares * price
        bh_val = bh_shares * price
        equity_curve.append(
            {
                "date": idx,
                "strategy_value": total_val,
                "bh_value": bh_val,
                "strategy_ret_pct": (total_val / initial_capital - 1) * 100,
                "bh_ret_pct": (bh_val / initial_capital - 1) * 100,
            }
        )

    eq_df = pd.DataFrame(equity_curve).set_index("date")
    trades_df = pd.DataFrame(trades)

    # Metrics
    final_val = float(eq_df["strategy_value"].iloc[-1])
    bh_final = float(eq_df["bh_value"].iloc[-1])
    total_ret = (final_val / initial_capital - 1) * 100
    bh_ret = (bh_final / initial_capital - 1) * 100

    days = max((eq_df.index[-1] - eq_df.index[0]).days, 1)
    years = days / 365.25
    cagr = ((final_val / initial_capital) ** (1 / years) - 1) * 100 if years > 0.05 else total_ret

    rolling_max = eq_df["strategy_value"].cummax()
    drawdown = (eq_df["strategy_value"] / rolling_max - 1) * 100
    mdd = float(drawdown.min())

    daily_ret = eq_df["strategy_value"].pct_change().dropna()
    sharpe = (
        float((daily_ret.mean() / daily_ret.std()) * np.sqrt(252))
        if len(daily_ret) > 2 and daily_ret.std() > 0
        else 0.0
    )

    sell_trades = (
        trades_df[trades_df["side"] == "SELL"]
        if not trades_df.empty
        else pd.DataFrame()
    )
    win_rate = (
        float((sell_trades["pnl_pct"] > 0).mean() * 100)
        if not sell_trades.empty
        else None
    )

    return {
        "data": data,
        "equity_df": eq_df,
        "trades_df": trades_df,
        "metrics": {
            "final_value": round(final_val, 0),
            "total_return_pct": round(total_ret, 2),
            "bh_return_pct": round(bh_ret, 2),
            "alpha_pct": round(total_ret - bh_ret, 2),
            "cagr_pct": round(cagr, 2),
            "mdd_pct": round(mdd, 2),
            "sharpe": round(sharpe, 2),
            "win_rate_pct": round(win_rate, 1) if win_rate is not None else None,
            "num_trades": int(len(trades_df)),
        },
    }


def _execute_virtual_trade(
    portfolio_id: str,
    ticker: str,
    side: str,
    price: float,
    currency: str,
    fx_rate: float,
    target_krw: float,
    reason: str,
) -> bool:
    unit_krw = price * (fx_rate if currency == "USD" else 1.0)
    if unit_krw <= 0:
        return False

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT cash_krw FROM portfolios WHERE id = %s FOR UPDATE", (portfolio_id,))
            pf = cur.fetchone()
            if not pf:
                return False
            cash_krw = float(pf["cash_krw"])

            cur.execute(
                "SELECT quantity, avg_price FROM positions WHERE portfolio_id = %s AND ticker = %s FOR UPDATE",
                (portfolio_id, ticker),
            )
            pos = cur.fetchone()

            if side == "BUY":
                if pos and float(pos["quantity"]) > 0:
                    return False  # already holding
                spend_krw = min(cash_krw, target_krw)
                if spend_krw < 50_000:
                    return False
                qty = spend_krw / unit_krw
                # Round integer shares for KRW stocks when possible, fractional for US/high price
                if currency == "KRW" and spend_krw >= unit_krw:
                    qty = float(int(qty))
                    spend_krw = qty * unit_krw
                if qty <= 0:
                    return False

                cur.execute(
                    "UPDATE portfolios SET cash_krw = cash_krw - %s WHERE id = %s",
                    (spend_krw, portfolio_id),
                )
                cur.execute(
                    """
                    INSERT INTO positions (portfolio_id, ticker, quantity, avg_price, currency)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (portfolio_id, ticker) DO UPDATE
                    SET quantity = EXCLUDED.quantity, avg_price = EXCLUDED.avg_price
                    """,
                    (portfolio_id, ticker, qty, price, currency),
                )
                cur.execute(
                    """
                    INSERT INTO trades (
                        portfolio_id, ticker, side, quantity, price, currency, fx_rate, amount_krw, reason
                    )
                    VALUES (%s, %s, 'BUY', %s, %s, %s, %s, %s, %s)
                    """,
                    (portfolio_id, ticker, qty, price, currency, fx_rate, spend_krw, reason),
                )
                return True

            elif side == "SELL":
                if not pos or float(pos["quantity"]) <= 0:
                    return False
                qty = float(pos["quantity"])
                proceeds_krw = qty * unit_krw
                cur.execute(
                    "UPDATE portfolios SET cash_krw = cash_krw + %s WHERE id = %s",
                    (proceeds_krw, portfolio_id),
                )
                cur.execute(
                    "DELETE FROM positions WHERE portfolio_id = %s AND ticker = %s",
                    (portfolio_id, ticker),
                )
                cur.execute(
                    """
                    INSERT INTO trades (
                        portfolio_id, ticker, side, quantity, price, currency, fx_rate, amount_krw, reason
                    )
                    VALUES (%s, %s, 'SELL', %s, %s, %s, %s, %s, %s)
                    """,
                    (portfolio_id, ticker, qty, price, currency, fx_rate, proceeds_krw, reason),
                )
                return True

    return False


def run_league_round(run_ai: bool = True) -> dict[str, Any]:
    """
    Updates prices for watchlist, evaluates all 3 virtual league players,
    and saves today's equity snapshots.
    """
    watchlist = get_watchlist(active_only=True)
    if not watchlist:
        return {"updated": 0, "trades": 0, "ai_ran": 0, "errors": ["관심 종목이 없습니다."]}

    fx_rate = fetch_usd_krw_rate()
    api_key, _ = get_active_gemini_config()
    can_run_ai = run_ai and bool(api_key)

    prices: dict[str, float] = {}
    currencies: dict[str, str] = {}
    indicators_map: dict[str, pd.DataFrame] = {}
    errors: list[str] = []
    trades_count = 0
    ai_ran = 0

    for item in watchlist:
        ticker = item["ticker"]
        currencies[ticker] = item["currency"]
        try:
            df = fetch_ohlcv(ticker, period="1y", save_db=True)
            if df.empty:
                errors.append(f"{ticker}: 시세 데이터 없음")
                continue
            df_ind = add_technical_indicators(df)
            indicators_map[ticker] = df_ind
            prices[ticker] = float(df_ind["Close"].iloc[-1])
        except Exception as e:
            errors.append(f"{ticker} 시세 오류: {e}")

    portfolios = {p["id"]: p for p in get_portfolios()}
    n_stocks = max(len(prices), 1)

    for item in watchlist:
        ticker = item["ticker"]
        if ticker not in prices:
            continue
        price = prices[ticker]
        currency = item["currency"]
        name = item["name"]
        df_ind = indicators_map[ticker]
        last = df_ind.iloc[-1]

        # 1) Buy & Hold benchmark
        if "buy_and_hold" in portfolios:
            target = float(portfolios["buy_and_hold"]["initial_cash_krw"]) / n_stocks
            if _execute_virtual_trade(
                "buy_and_hold",
                ticker,
                "BUY",
                price,
                currency,
                fx_rate,
                target,
                "벤치마크 균등 분할 매수",
            ):
                trades_count += 1

        # 2) Quant Rule player
        if "quant_rule" in portfolios:
            pos_list = [p for p in get_positions("quant_rule") if p["ticker"] == ticker]
            holding = pos_list[0] if pos_list else None
            sma20 = last.get("SMA20")
            sma60 = last.get("SMA60")
            rsi14 = last.get("RSI14")
            target = float(portfolios["quant_rule"]["initial_cash_krw"]) / min(n_stocks, 5)

            if not holding:
                if pd.notna(sma20) and pd.notna(sma60) and pd.notna(rsi14):
                    if sma20 > sma60 and rsi14 < 65:
                        reason = f"정배열(SMA20>SMA60) & RSI {rsi14:.1f}<65"
                        if _execute_virtual_trade(
                            "quant_rule", ticker, "BUY", price, currency, fx_rate, target, reason
                        ):
                            trades_count += 1
            else:
                pnl_pct = (price / float(holding["avg_price"]) - 1) * 100
                sell_reason = None
                if pnl_pct <= -7.0:
                    sell_reason = f"손절 라인 도달 ({pnl_pct:.1f}%)"
                elif pnl_pct >= 18.0:
                    sell_reason = f"목표 익절 달성 (+{pnl_pct:.1f}%)"
                elif pd.notna(sma20) and pd.notna(sma60) and sma20 < sma60:
                    sell_reason = "데드크로스 발생 (SMA20<SMA60)"
                elif pd.notna(rsi14) and rsi14 > 75:
                    sell_reason = f"RSI 과매수 ({rsi14:.1f}>75)"

                if sell_reason:
                    if _execute_virtual_trade(
                        "quant_rule", ticker, "SELL", price, currency, fx_rate, 0, sell_reason
                    ):
                        trades_count += 1

        # 3) AI Analyst player
        if "ai_analyst" in portfolios:
            report = get_latest_ai_report(ticker)
            need_fresh = True
            if report and report.get("analyzed_at"):
                if report["analyzed_at"].date() == date.today():
                    need_fresh = False

            if can_run_ai and need_fresh:
                try:
                    report = analyze_stock_with_ai(ticker, name, df_with_ind=df_ind)
                    ai_ran += 1
                except Exception as e:
                    errors.append(f"{ticker} AI 분석 오류: {e}")

            if report:
                pos_list = [p for p in get_positions("ai_analyst") if p["ticker"] == ticker]
                holding = pos_list[0] if pos_list else None
                action = report["action"]
                conf = int(report["confidence"])
                summary_short = str(report["summary"])[:120]
                target = float(portfolios["ai_analyst"]["initial_cash_krw"]) / min(n_stocks, 5)

                if not holding:
                    if action == "BUY" and conf >= 60:
                        reason = f"[AI BUY · 확신도 {conf}%] {summary_short}"
                        if _execute_virtual_trade(
                            "ai_analyst", ticker, "BUY", price, currency, fx_rate, target, reason
                        ):
                            trades_count += 1
                else:
                    pnl_pct = (price / float(holding["avg_price"]) - 1) * 100
                    if action == "SELL" and conf >= 55:
                        reason = f"[AI SELL · 확신도 {conf}%] {summary_short}"
                        if _execute_virtual_trade(
                            "ai_analyst", ticker, "SELL", price, currency, fx_rate, 0, reason
                        ):
                            trades_count += 1
                    elif pnl_pct <= -8.0:
                        reason = f"[AI 리스크 컷] 손절 -8% 도달 ({pnl_pct:.1f}%)"
                        if _execute_virtual_trade(
                            "ai_analyst", ticker, "SELL", price, currency, fx_rate, 0, reason
                        ):
                            trades_count += 1

    # Save daily snapshots for all portfolios
    today = date.today()
    for pf in get_portfolios():
        pid = pf["id"]
        cash_krw = float(pf["cash_krw"])
        initial_krw = float(pf["initial_cash_krw"])
        equity_krw = 0.0
        for pos in get_positions(pid):
            t = pos["ticker"]
            cur_price = prices.get(t, float(pos["avg_price"]))
            mult = fx_rate if pos["currency"] == "USD" else 1.0
            equity_krw += float(pos["quantity"]) * cur_price * mult

        total_krw = cash_krw + equity_krw
        ret_pct = (total_krw / initial_krw - 1) * 100 if initial_krw > 0 else 0.0

        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO portfolio_snapshots (
                        portfolio_id, snap_date, cash_krw, equity_krw, total_krw, return_pct
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (portfolio_id, snap_date) DO UPDATE
                    SET cash_krw = EXCLUDED.cash_krw,
                        equity_krw = EXCLUDED.equity_krw,
                        total_krw = EXCLUDED.total_krw,
                        return_pct = EXCLUDED.return_pct
                    """,
                    (pid, today, cash_krw, equity_krw, total_krw, ret_pct),
                )

    return {
        "updated": len(prices),
        "trades": trades_count,
        "ai_ran": ai_ran,
        "fx_rate": round(fx_rate, 2),
        "ai_enabled": can_run_ai,
        "errors": errors,
    }
