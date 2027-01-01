import json
import re
from typing import Any

from google import genai
from google.genai import types
import pandas as pd

from ai_analyzer import get_active_gemini_config
from config import DATA_RETENTION_DAYS
from data_fetcher import fetch_fundamentals, fetch_news, fetch_ohlcv
from db import (
    clear_kg_graph_structure,
    get_full_kg,
    get_kg_news_by_ids,
    get_kg_news_for_nodes,
    get_price_history_rows,
    get_watchlist,
    purge_old_data,
    upsert_kg_edge,
    upsert_kg_news,
    upsert_kg_node,
)

# Strictly evidence-grounded keyword matchers (only create edges when a real fetched news headline matches!)
NEWS_TOPIC_RULES: list[tuple[str, str, str, list[str]]] = [
    ("theme:hbm", "HBM · AI 메모리", "THEME", ["hbm", "고대역폭", "dram", "디램", "낸드", "메모리"]),
    ("theme:ai_infra", "AI 데이터센터 · GPU", "THEME", ["데이터센터", "data center", "blackwell", "gpu", "ai 칩", "ai chip", "ai 서버", "ai server"]),
    ("theme:foundry", "파운드리 · 미세공정", "THEME", ["파운드리", "foundry", "2나노", "3나노", "2nm", "3nm"]),
    ("theme:mobile_ai", "스마트폰 · 온디바이스", "THEME", ["아이폰", "iphone", "갤럭시", "galaxy", "스마트폰", "온디바이스"]),
    ("company:tsmc", "TSMC", "COMPANY", ["tsmc", "대만반도체"]),
    ("company:openai", "OpenAI · 빅테크", "COMPANY", ["openai", "마이크로소프트", "microsoft", "메타", "meta", "알파벳", "구글", "아마존"]),
    ("macro:rates", "기준금리 · 연준", "MACRO", ["기준금리", "연준", "fomc", "금리 인하", "금리 동결", "fed rate", "inflation", "인플레이션"]),
    ("macro:usdkrw", "원/달러 환율", "MACRO", ["환율", "원달러", "원/달러", "강달러", "약달러"]),
    ("macro:tariff", "관세 · 수출규제", "MACRO", ["관세", "수출규제", "수출 통제", "tariff", "export control", "sanction"]),
]

POS_WORDS = ["상승", "급등", "호실적", "수주", "신고가", "돌파", "성장", "확대", "기대", "surge", "rally", "beat", "growth", "record", "gain", "upgrade", "strong", "buy"]
NEG_WORDS = ["하락", "급락", "부진", "우려", "적자", "규제", "리스크", "둔화", "매도", "감소", "drop", "fall", "plunge", "miss", "risk", "ban", "tariff", "cut", "weak", "warning"]


def _infer_sentiment(text: str) -> str:
    low = text.lower()
    p = sum(1 for w in POS_WORDS if w in low)
    n = sum(1 for w in NEG_WORDS if w in low)
    if p > n:
        return "positive"
    if n > p:
        return "negative"
    return "neutral"


def _compute_return_correlations(tickers: list[str]) -> list[dict[str, Any]]:
    """
    Layer 1 (100% factual statistics):
    Compute pairwise 90-day daily return Pearson correlation from PostgreSQL price_history.
    Only emits edges when >= 25 overlapping trading days and |r| >= 0.55.
    """
    series_map: dict[str, pd.Series] = {}
    for tk in tickers:
        rows = get_price_history_rows(tk, days=DATA_RETENTION_DAYS)
        if len(rows) < 25:
            continue
        df = pd.DataFrame(rows)
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        s = df.set_index("trade_date")["close"].pct_change().dropna()
        if len(s) >= 20:
            series_map[tk] = s

    if len(series_map) < 2:
        return []

    combined = pd.DataFrame(series_map)
    results: list[dict[str, Any]] = []
    keys = list(series_map.keys())
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = keys[i], keys[j]
            pair_df = combined[[a, b]].dropna()
            if len(pair_df) < 25:
                continue
            val = float(pair_df[a].corr(pair_df[b]))
            if pd.notna(val) and abs(val) >= 0.55:
                start_d = str(pair_df.index[0].date())
                end_d = str(pair_df.index[-1].date())
                results.append(
                    {
                        "a": a,
                        "b": b,
                        "corr": round(val, 2),
                        "days": int(len(pair_df)),
                        "start": start_d,
                        "end": end_d,
                    }
                )
    return results


def _extract_ai_triples_with_citations(
    ticker: str, stock_name: str, saved_news: list[dict[str, Any]]
) -> int:
    """
    Layer 3 (Evidence-enforced AI extraction):
    Passes numbered real news articles to Gemini and REQUIRES valid `source_indices`.
    Any relation without a valid real article citation is dropped.
    """
    api_key, model_name = get_active_gemini_config()
    if not api_key or not saved_news:
        return 0

    numbered = "\n".join(
        f"[{idx + 1}] ({n['source']}) {n['title']}"
        for idx, n in enumerate(saved_news[:10])
    )
    prompt = f"""당신은 근거 중심(Evidence-Grounded) 금융 지식 그래프 추출기입니다.
아래 '{stock_name} ({ticker})' 관련 실제 뉴스 목록에서만 확인되는 연관 기업·테마·거시 변수를 최대 4개 추출하세요.
반드시 목록에 실제로 등장하는 번호(`source_indices`)를 인용해야 하며, 뉴스에 없는 추측은 절대 포함하지 마세요.

[실제 뉴스 목록]
{numbered}

[응답 JSON 스키마]
{{
  "relations": [
    {{
      "target_label": "연관 엔티티 한글명 (예: TSMC, HBM4, 미중 관세)",
      "target_type": "COMPANY" | "THEME" | "MACRO",
      "relation": "짧은 관계명 (예: 공급망, 경쟁, 실적 동인, 규제 변수)",
      "sentiment": "positive" | "neutral" | "negative",
      "evidence": "뉴스에서 확인된 사실 1문장",
      "source_indices": [1, 3]
    }}
  ]
}}
"""
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.15,
            ),
        )
        txt = (resp.text or "").strip()
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        parsed = json.loads(m.group(0) if m else txt)
    except Exception:
        return 0

    added = 0
    src_id = f"ticker:{ticker}"
    for rel in (parsed.get("relations") or [])[:4]:
        raw_idxs = rel.get("source_indices") or []
        cited_news_ids = [
            int(saved_news[i - 1]["id"])
            for i in raw_idxs
            if isinstance(i, int) and 1 <= i <= len(saved_news) and saved_news[i - 1].get("id")
        ]
        # Drop hallucinated relations that do not cite a real fetched article
        if not cited_news_ids:
            continue

        lbl = str(rel.get("target_label", "")).strip()
        if not lbl:
            continue
        ntype = str(rel.get("target_type", "THEME")).upper()
        if ntype not in ("COMPANY", "THEME", "MACRO"):
            ntype = "THEME"
        slug = re.sub(r"[^a-zA-Z0-9가-힣]+", "_", lbl.lower()).strip("_")[:32]
        tgt_id = f"{ntype.lower()}:{slug}"
        r_name = str(rel.get("relation", "뉴스 연관")).strip()[:20]
        sent = str(rel.get("sentiment", "neutral")).lower()
        if sent not in ("positive", "neutral", "negative"):
            sent = "neutral"
        ev = str(rel.get("evidence", "")).strip()

        upsert_kg_node(tgt_id, lbl, ntype)
        upsert_kg_edge(
            src_id,
            tgt_id,
            r_name,
            weight=2.6,
            sentiment=sent,
            evidence=ev,
            evidence_type="ai_news",
            evidence_news_ids=cited_news_ids,
        )
        added += 1
    return added


def sync_knowledge_graph(use_ai: bool = False) -> dict[str, Any]:
    """
    Rebuilds a 100% evidence-grounded knowledge graph (ZERO hardcoded domain guesses):
      1) Official yfinance sector metadata
      2) Real 90-day daily return correlations (with date range & sample count)
      3) Real fetched news articles with explicit article IDs bound to every news edge
      4) Optional Gemini citation-enforced triple extraction
    """
    watchlist = get_watchlist(active_only=True)
    if not watchlist:
        return {"nodes_synced": 0, "news_synced": 0, "ai_relations": 0}

    # Clean rebuild guarantees zero stale or legacy ungrounded edges
    clear_kg_graph_structure()

    tickers = [w["ticker"] for w in watchlist]
    ticker_node_ids = {w["ticker"]: f"ticker:{w['ticker']}" for w in watchlist}
    news_synced = 0
    ai_relations = 0

    # Pre-register all watchlist ticker nodes before inserting cross-ticker edges
    for item in watchlist:
        upsert_kg_node(
            ticker_node_ids[item["ticker"]],
            item["name"],
            "TICKER",
            ticker=item["ticker"],
            meta={"market": item["market"], "currency": item["currency"]},
        )

    for item in watchlist:
        tk = item["ticker"]
        name = item["name"]
        src_id = ticker_node_ids[tk]

        # Ensure 90-day price history exists in DB
        if len(get_price_history_rows(tk, days=DATA_RETENTION_DAYS)) < 25:
            try:
                fetch_ohlcv(tk, period="6mo", save_db=True)
            except Exception:
                pass

        # Layer 2: Official sector / industry metadata
        try:
            fund = fetch_fundamentals(tk)
            sector = fund.get("sector")
            industry = fund.get("industry")
            if sector and sector != "-":
                sec_slug = re.sub(r"[^a-zA-Z0-9]+", "_", sector.lower()).strip("_")
                sec_id = f"sector:{sec_slug}"
                upsert_kg_node(sec_id, sector, "SECTOR")
                ev = f"Yahoo Finance 공식 분류 · 섹터: {sector}" + (f" / 산업: {industry}" if industry and industry != "-" else "")
                upsert_kg_edge(
                    src_id,
                    sec_id,
                    "공식 섹터",
                    weight=1.3,
                    sentiment="neutral",
                    evidence=ev,
                    evidence_type="meta",
                )
        except Exception:
            pass

        # Layer 3: Real latest news + citation-bound entity edges
        news_items = fetch_news(tk, name, limit=8)
        saved_for_ai: list[dict[str, Any]] = []

        for n in news_items:
            title = n.get("title", "").strip()
            link = n.get("link", "").strip()
            if not title or not link:
                continue
            sent = _infer_sentiment(title)
            low = title.lower()
            linked_nodes = [src_id]
            matched_targets: list[tuple[str, str, str, str]] = []  # (target_id, label, ntype, relation)

            # Cross-link other watchlist tickers explicitly mentioned in this real headline
            for other in watchlist:
                otk = other["ticker"]
                oname = other["name"]
                if otk == tk:
                    continue
                tk_base = otk.split(".")[0].lower()
                alias_hit = (
                    (oname == "NVIDIA" and "엔비디아" in low)
                    or (oname == "Apple" and "애플" in low)
                    or (oname == "SK하이닉스" and "하이닉스" in low)
                )
                if oname.lower() in low or (len(tk_base) >= 3 and tk_base in low) or alias_hit:
                    other_id = ticker_node_ids[otk]
                    linked_nodes.append(other_id)
                    matched_targets.append((other_id, oname, "TICKER", "뉴스 공동 언급"))

            # Link topic/macro/company only when explicitly mentioned in this real headline
            for th_id, th_label, ntype, kws in NEWS_TOPIC_RULES:
                if any(kw in low for kw in kws):
                    linked_nodes.append(th_id)
                    matched_targets.append((th_id, th_label, ntype, "뉴스 이슈"))

            news_db_id = upsert_kg_news(
                title=title,
                link=link,
                source=n.get("source", ""),
                published=n.get("published", ""),
                sentiment=sent,
                node_ids=linked_nodes,
            )
            if news_db_id:
                news_synced += 1
                saved_for_ai.append(
                    {
                        "id": news_db_id,
                        "title": title,
                        "source": n.get("source", ""),
                        "link": link,
                    }
                )
                for tgt_id, tgt_lbl, tgt_type, rel_name in matched_targets:
                    if tgt_type != "TICKER":
                        upsert_kg_node(tgt_id, tgt_lbl, tgt_type)
                    upsert_kg_edge(
                        src_id,
                        tgt_id,
                        rel_name,
                        weight=2.0,
                        sentiment=sent,
                        evidence=f"실제 뉴스 기반: {title[:120]}",
                        evidence_type="news",
                        evidence_news_ids=[news_db_id],
                    )

        if use_ai and saved_for_ai:
            ai_relations += _extract_ai_triples_with_citations(tk, name, saved_for_ai)

    # Layer 1: Real 90-day return correlation edges
    for c in _compute_return_correlations(tickers):
        r = c["corr"]
        rel = f"동반 변동 (r={r:+.2f})" if r > 0 else f"역상관 (r={r:+.2f})"
        ev = f"최근 90일 실측 통계 ({c['start']} ~ {c['end']}, 공통 {c['days']}거래일) 일간 수익률 피어슨 상관계수 r = {r:+.2f}"
        upsert_kg_edge(
            ticker_node_ids[c["a"]],
            ticker_node_ids[c["b"]],
            rel,
            weight=round(abs(r) * 3.0, 2),
            sentiment="neutral",
            evidence=ev,
            evidence_type="stat",
        )

    purge_old_data(DATA_RETENTION_DAYS)
    return {
        "nodes_synced": len(watchlist),
        "news_synced": news_synced,
        "ai_relations": ai_relations,
    }


def get_graph_payload(focus_ticker: str | None = None) -> dict[str, Any]:
    raw = get_full_kg()
    if not raw["nodes"]:
        sync_knowledge_graph(use_ai=False)
        raw = get_full_kg()

    nodes = raw["nodes"]
    edges = raw["edges"]
    news = raw["news"]

    news_count: dict[str, int] = {}
    for nw in news:
        for nid in (nw.get("node_ids") or []):
            news_count[nid] = news_count.get(nid, 0) + 1

    if focus_ticker:
        root_id = f"ticker:{focus_ticker}"
        hop1 = {root_id}
        for e in edges:
            if e["source_id"] == root_id:
                hop1.add(e["target_id"])
            elif e["target_id"] == root_id:
                hop1.add(e["source_id"])
        edges = [e for e in edges if e["source_id"] in hop1 and e["target_id"] in hop1]
        nodes = [n for n in nodes if n["id"] in hop1]

    node_set = {n["id"] for n in nodes}
    edges = [e for e in edges if e["source_id"] in node_set and e["target_id"] in node_set]

    # Merge bidirectional/parallel edges between same node pair while preserving all cited news IDs
    pair_map: dict[tuple[str, str], dict[str, Any]] = {}
    for e in edges:
        a, b = sorted([e["source_id"], e["target_id"]])
        key = (a, b)
        ev_ids = [int(x) for x in (e.get("evidence_news_ids") or [])]
        if key not in pair_map:
            pair_map[key] = {
                "id": f"e{e['id']}",
                "raw_edge_ids": [int(e["id"])],
                "source": e["source_id"],
                "target": e["target_id"],
                "relations": [e["relation"]],
                "weight": float(e["weight"]),
                "sentiment": e["sentiment"],
                "evidence": e["evidence"] or "",
                "evidence_type": e.get("evidence_type") or "news",
                "evidence_news_ids": set(ev_ids),
            }
        else:
            ex = pair_map[key]
            ex["raw_edge_ids"].append(int(e["id"]))
            if e["relation"] not in ex["relations"] and len(ex["relations"]) < 2:
                ex["relations"].append(e["relation"])
            ex["weight"] = max(ex["weight"], float(e["weight"]))
            ex["evidence_news_ids"].update(ev_ids)
            if ex["sentiment"] == "neutral" and e["sentiment"] != "neutral":
                ex["sentiment"] = e["sentiment"]

    clean_nodes = [
        {
            "id": n["id"],
            "label": n["label"],
            "node_type": n["node_type"],
            "ticker": n["ticker"],
            "news_count": news_count.get(n["id"], 0),
        }
        for n in nodes
    ]
    clean_edges = [
        {
            "id": v["id"],
            "raw_edge_ids": v["raw_edge_ids"],
            "source": v["source"],
            "target": v["target"],
            "relation": " · ".join(v["relations"]),
            "weight": v["weight"],
            "sentiment": v["sentiment"],
            "evidence": v["evidence"],
            "evidence_type": v["evidence_type"],
            "evidence_news_ids": sorted(v["evidence_news_ids"]),
        }
        for v in pair_map.values()
    ]
    recent_news = [
        {
            "id": nw["id"],
            "title": nw["title"],
            "link": nw["link"],
            "source": nw["source"],
            "published": nw["published"],
            "sentiment": nw["sentiment"],
            "node_ids": nw["node_ids"] or [],
        }
        for nw in news[:20]
    ]
    return {
        "nodes": clean_nodes,
        "edges": clean_edges,
        "total_news": len(news),
        "recent_news": recent_news,
    }


def get_edge_detail(source_id: str, target_id: str) -> dict[str, Any]:
    """Returns exact verified evidences (stats / metadata / exact cited news articles) for a specific edge."""
    raw = get_full_kg()
    node_map = {n["id"]: n for n in raw["nodes"]}
    src = node_map.get(source_id)
    tgt = node_map.get(target_id)
    if not src or not tgt:
        return {"source": None, "target": None, "evidences": [], "news": []}

    evidences = []
    cited_ids: set[int] = set()
    for e in raw["edges"]:
        same_pair = (e["source_id"] == source_id and e["target_id"] == target_id) or (
            e["source_id"] == target_id and e["target_id"] == source_id
        )
        if not same_pair:
            continue
        nids = [int(x) for x in (e.get("evidence_news_ids") or [])]
        cited_ids.update(nids)
        evidences.append(
            {
                "relation": e["relation"],
                "evidence_type": e.get("evidence_type") or "news",
                "evidence": e["evidence"] or "",
                "sentiment": e["sentiment"],
                "news_count": len(nids),
            }
        )

    cited_news = get_kg_news_by_ids(sorted(cited_ids))
    clean_news = [
        {
            "id": nw["id"],
            "title": nw["title"],
            "link": nw["link"],
            "source": nw["source"],
            "published": nw["published"],
            "sentiment": nw["sentiment"],
        }
        for nw in cited_news
    ]
    return {
        "source": {"id": src["id"], "label": src["label"], "node_type": src["node_type"], "ticker": src["ticker"]},
        "target": {"id": tgt["id"], "label": tgt["label"], "node_type": tgt["node_type"], "ticker": tgt["ticker"]},
        "evidences": evidences,
        "news": clean_news,
    }


def get_node_detail(node_id: str) -> dict[str, Any]:
    raw = get_full_kg()
    node_map = {n["id"]: n for n in raw["nodes"]}
    target = node_map.get(node_id)
    if not target:
        return {"node": None, "neighbors": [], "news": []}

    nb_map: dict[str, dict[str, Any]] = {}
    for e in raw["edges"]:
        other_id = None
        if e["source_id"] == node_id and e["target_id"] in node_map:
            other_id = e["target_id"]
        elif e["target_id"] == node_id and e["source_id"] in node_map:
            other_id = e["source_id"]
        if not other_id:
            continue

        nb = node_map[other_id]
        ev_type = e.get("evidence_type") or "news"
        if other_id not in nb_map:
            nb_map[other_id] = {
                "id": nb["id"],
                "label": nb["label"],
                "node_type": nb["node_type"],
                "ticker": nb["ticker"],
                "relations": [e["relation"]],
                "evidence_type": ev_type,
                "sentiment": e["sentiment"],
                "evidence": e["evidence"] or "",
            }
        else:
            if e["relation"] not in nb_map[other_id]["relations"] and len(nb_map[other_id]["relations"]) < 2:
                nb_map[other_id]["relations"].append(e["relation"])

    neighbors = [
        {
            "id": v["id"],
            "label": v["label"],
            "node_type": v["node_type"],
            "ticker": v["ticker"],
            "relation": " · ".join(v["relations"]),
            "evidence_type": v["evidence_type"],
            "sentiment": v["sentiment"],
            "evidence": v["evidence"],
        }
        for v in nb_map.values()
    ]

    direct_news = get_kg_news_for_nodes([node_id], limit=20)
    clean_news = [
        {
            "id": nw["id"],
            "title": nw["title"],
            "link": nw["link"],
            "source": nw["source"],
            "published": nw["published"],
            "sentiment": nw["sentiment"],
            "node_ids": nw["node_ids"] or [],
        }
        for nw in direct_news
    ]

    return {
        "node": {
            "id": target["id"],
            "label": target["label"],
            "node_type": target["node_type"],
            "ticker": target["ticker"],
        },
        "neighbors": neighbors,
        "news": clean_news,
    }


def query_graph_rag(question: str, focus_ticker: str | None = None) -> dict[str, Any]:
    raw = get_full_kg()
    nodes = raw["nodes"]
    edges = raw["edges"]
    node_map = {n["id"]: n for n in nodes}

    q_low = question.lower().strip()
    matched_ids: set[str] = set()
    if focus_ticker and f"ticker:{focus_ticker}" in node_map:
        matched_ids.add(f"ticker:{focus_ticker}")

    aliases = {
        "엔비디아": "ticker:NVDA",
        "애플": "ticker:AAPL",
        "하이닉스": "ticker:000660.KS",
        "삼성": "ticker:005930.KS",
        "네이버": "ticker:035420.KS",
        "에스피와이": "ticker:SPY",
        "s&p": "ticker:SPY",
        "반도체": "theme:hbm",
        "금리": "macro:rates",
        "환율": "macro:usdkrw",
        "관세": "macro:tariff",
    }
    for kw, nid in aliases.items():
        if kw in q_low and nid in node_map:
            matched_ids.add(nid)

    for n in nodes:
        lbl = n["label"].lower()
        tk = (n["ticker"] or "").lower()
        tk_short = tk.split(".")[0] if tk else ""
        tokens = [t for t in re.split(r"[\s·/]+", lbl) if len(t) >= 2]
        if lbl in q_low or (tk_short and tk_short in q_low) or any(t in q_low for t in tokens):
            matched_ids.add(n["id"])

    if not matched_ids:
        for nw in raw["news"]:
            if any(w in nw["title"].lower() for w in q_low.split() if len(w) >= 2):
                matched_ids.update(nw["node_ids"] or [])
                if len(matched_ids) >= 5:
                    break

    if not matched_ids:
        matched_ids = {n["id"] for n in nodes if n["node_type"] == "TICKER"}

    sub_edges = [
        e for e in edges if e["source_id"] in matched_ids or e["target_id"] in matched_ids
    ][:25]

    cited_news_ids: set[int] = set()
    for e in sub_edges:
        cited_news_ids.update(int(x) for x in (e.get("evidence_news_ids") or []))

    linked_news = get_kg_news_by_ids(sorted(cited_news_ids))
    if len(linked_news) < 6:
        extra = get_kg_news_for_nodes(list(matched_ids), limit=12)
        seen_links = {x["link"] for x in linked_news}
        for nw in extra:
            if nw["link"] not in seen_links:
                linked_news.append(nw)
                seen_links.add(nw["link"])

    linked_news = linked_news[:10]

    triples_text = "\n".join(
        f"- [{e.get('evidence_type', 'news').upper()}] {node_map[e['source_id']]['label']} ↔ {node_map[e['target_id']]['label']} ({e['relation']}): {e['evidence']}"
        for e in sub_edges
        if e["source_id"] in node_map and e["target_id"] in node_map
    ) or "- 연결된 근거 관계 없음"

    news_text = "\n".join(
        f"[{idx + 1}] ({nw['source']}) {nw['title']}"
        for idx, nw in enumerate(linked_news)
    ) or "- 연결된 최신 뉴스 없음"

    matched_nodes_out = [
        {"id": nid, "label": node_map[nid]["label"], "node_type": node_map[nid]["node_type"]}
        for nid in sorted(matched_ids)
        if nid in node_map
    ]
    news_out = [
        {
            "index": idx + 1,
            "title": nw["title"],
            "link": nw["link"],
            "source": nw["source"],
            "published": nw["published"],
            "sentiment": nw["sentiment"],
        }
        for idx, nw in enumerate(linked_news[:8])
    ]

    api_key, model_name = get_active_gemini_config()
    if not api_key:
        rel_preview = ", ".join(
            f"{node_map[e['source_id']]['label']} ↔ {node_map[e['target_id']]['label']} [{e['relation']}]"
            for e in sub_edges[:5]
            if e["source_id"] in node_map and e["target_id"] in node_map
        )
        return {
            "answer": (
                f"근거 기반 지식 그래프에서 {len(matched_nodes_out)}개 노드와 {len(sub_edges)}개 검증된 관계, "
                f"실제 기사 {len(news_out)}건을 찾았습니다.\n"
                f"확인된 연결: {rel_preview or '없음'}\n\n"
                "※ [설정] 탭에 Gemini API 키를 연결하면 아래 근거 기사에 인용 번호([1], [2])를 달아 AI 종합 브리핑을 제공합니다."
            ),
            "ai_generated": False,
            "matched_nodes": matched_nodes_out,
            "relations_count": len(sub_edges),
            "news": news_out,
        }

    prompt = f"""당신은 근거 중심(Evidence-Grounded) 주식 GraphRAG 애널리스트입니다.
아래 [검증된 지식 그래프 관계]와 [실제 근거 뉴스]에 있는 내용만 바탕으로 한국어 3~5문장으로 답변하세요.
문장에서 뉴스를 인용할 때는 반드시 [1], [2]처럼 기사 번호를 표시하고, 제공된 근거에 없는 추측은 쓰지 마세요.

[사용자 질문]
{question}

[검증된 지식 그래프 관계]
{triples_text}

[실제 근거 뉴스]
{news_text}
"""
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        return {
            "answer": (resp.text or "").strip(),
            "ai_generated": True,
            "model_name": model_name,
            "matched_nodes": matched_nodes_out,
            "relations_count": len(sub_edges),
            "news": news_out,
        }
    except Exception as e:
        return {
            "answer": f"AI 응답 생성 오류({e}). 아래 검증된 근거 뉴스를 참고하세요.",
            "ai_generated": False,
            "matched_nodes": matched_nodes_out,
            "relations_count": len(sub_edges),
            "news": news_out,
        }
