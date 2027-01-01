const state = {
  view: "league",
  watchlist: [],
  meta: null,
  analysisTicker: null,
  analysisPeriod: "1y",
  analysisData: null,
  charts: {},
};

const VIEW_META = {
  league: ["가상 매매 리그", "AI 애널리스트 · 정량 룰 · 단순 보유 수익률 비교"],
  analysis: ["종목 분석 · AI", "TradingView 캔들차트 · 기술적 지표 · Gemini 리포트"],
  backtest: ["과거 백테스팅", "전략별 과거 수익률 · MDD · 매매 타점 시뮬레이션"],
  settings: ["종목 · API 설정", "관심 종목 관리 · Gemini API 연동 · 스케줄러"],
};

// ─── Utilities ────────────────────────────────────────────────────────────────
async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `요청 실패 (${res.status})`);
  }
  return data;
}

function toast(msg, type = "ok") {
  const root = document.getElementById("toast-root");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function fmtMoney(val, currency = "KRW") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  if (currency === "KRW") return `₩${Math.round(n).toLocaleString("ko-KR")}`;
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function pctClass(val) {
  if (val === null || val === undefined) return "";
  return Number(val) > 0 ? "up" : Number(val) < 0 ? "down" : "";
}

function dedupeByTime(arr) {
  const map = new Map();
  for (const item of arr || []) {
    if (item && item.time) map.set(item.time, item);
  }
  return Array.from(map.values()).sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
}

function baseChartOptions(container, height) {
  return {
    width: container.clientWidth || 600,
    height,
    layout: {
      background: { type: "solid", color: "#10141c" },
      textColor: "#94a3b8",
      fontFamily: "JetBrains Mono, Pretendard, sans-serif",
      fontSize: 11,
    },
    grid: {
      vertLines: { color: "rgba(30, 38, 54, 0.55)" },
      horzLines: { color: "rgba(30, 38, 54, 0.55)" },
    },
    rightPriceScale: {
      borderColor: "#1e2636",
    },
    timeScale: {
      borderColor: "#1e2636",
      timeVisible: false,
    },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "#475569", width: 1, style: 2 },
      horzLine: { color: "#475569", width: 1, style: 2 },
    },
  };
}

function mountChart(key, containerId, height) {
  if (state.charts[key]) {
    state.charts[key].ro.disconnect();
    state.charts[key].chart.remove();
    delete state.charts[key];
  }
  const el = document.getElementById(containerId);
  el.innerHTML = "";
  const chart = LightweightCharts.createChart(el, baseChartOptions(el, height));
  const ro = new ResizeObserver(() => {
    if (el.clientWidth > 0) chart.applyOptions({ width: el.clientWidth });
  });
  ro.observe(el);
  state.charts[key] = { chart, ro };
  return chart;
}

// ─── Navigation ───────────────────────────────────────────────────────────────
function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((s) => {
    s.classList.toggle("active", s.id === `view-${view}`);
  });
  const [title, sub] = VIEW_META[view];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = sub;

  if (view === "league") loadLeague();
  if (view === "analysis") {
    const tk = state.analysisTicker || (state.watchlist[0] && state.watchlist[0].ticker);
    if (tk) loadAnalysis(tk, state.analysisPeriod);
  }
  if (view === "settings") renderSettings();
}

// ─── Bootstrap Meta & Watchlist ───────────────────────────────────────────────
async function loadMetaAndWatchlist() {
  const [meta, wl] = await Promise.all([apiFetch("/api/meta"), apiFetch("/api/watchlist")]);
  state.meta = meta;
  state.watchlist = wl.items || [];

  document.getElementById("meta-fx").textContent = `₩${Number(meta.fx_rate).toLocaleString("ko-KR")}`;
  const aiEl = document.getElementById("meta-ai");
  if (meta.ai_configured) {
    aiEl.textContent = meta.gemini_model;
    aiEl.className = "status-pill on";
  } else {
    aiEl.textContent = "키 미설정";
    aiEl.className = "status-pill off";
  }

  // Sidebar quick watchlist
  const quickEl = document.getElementById("sidebar-watchlist-items");
  quickEl.innerHTML = state.watchlist
    .map(
      (w) => `
      <button class="wl-quick-item" data-ticker="${w.ticker}">
        <span>${w.name}</span>
        <span class="wl-quick-ticker mono">${w.ticker}</span>
      </button>`
    )
    .join("");
  quickEl.querySelectorAll(".wl-quick-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.analysisTicker = btn.dataset.ticker;
      switchView("analysis");
    });
  });

  // Populate dropdowns
  const optionsHtml = state.watchlist
    .map((w) => `<option value="${w.ticker}">${w.name} (${w.ticker}) · ${w.market}</option>`)
    .join("");
  document.getElementById("analysis-ticker-select").innerHTML = optionsHtml;
  document.getElementById("bt-ticker-select").innerHTML = optionsHtml;
  if (state.analysisTicker) {
    document.getElementById("analysis-ticker-select").value = state.analysisTicker;
  }
}

// ─── VIEW 1: LEAGUE ───────────────────────────────────────────────────────────
async function loadLeague() {
  try {
    const data = await apiFetch("/api/league");
    const cardsEl = document.getElementById("league-cards");
    const ranks = ["1ST", "2ND", "3RD"];

    cardsEl.innerHTML = data.portfolios
      .map((pf, idx) => {
        const retCls = pctClass(pf.return_pct);
        return `
        <div class="league-card">
          <div class="league-card-top">
            <span class="league-card-name">${pf.name}</span>
            <span class="rank-badge mono ${idx === 0 ? "first" : ""}">${ranks[idx] || `#${idx + 1}`}</span>
          </div>
          <div class="league-card-val">
            <span class="league-total mono">${fmtMoney(pf.total_krw, "KRW")}</span>
            <span class="league-ret mono ${retCls}">${fmtPct(pf.return_pct)}</span>
          </div>
          <div class="panel-desc">${pf.description || ""}</div>
          <div class="league-meta mono">
            <span>현금 ${fmtMoney(pf.cash_krw, "KRW")}</span>
            <span>보유 ${pf.position_count}종목</span>
          </div>
        </div>`;
      })
      .join("");

    // League Line Chart
    const chart = mountChart("league", "league-chart", 300);
    const colors = {
      ai_analyst: "#f59e0b",
      quant_rule: "#38bdf8",
      buy_and_hold: "#94a3b8",
    };
    let hasPoints = false;
    for (const pf of data.portfolios) {
      const pts = dedupeByTime(pf.series);
      if (pts.length > 0) {
        hasPoints = true;
        const s = chart.addLineSeries({
          color: colors[pf.id] || "#e2e8f0",
          lineWidth: 2,
          priceFormat: { type: "custom", formatter: (p) => `${p >= 0 ? "+" : ""}${p.toFixed(2)}%` },
        });
        s.setData(pts);
      }
    }
    if (hasPoints) {
      chart.timeScale().fitContent();
    } else {
      document.getElementById("league-chart").innerHTML =
        `<div class="empty-state">아직 기록된 리그 데이터가 없습니다. 우측 상단에서 첫 라운드를 실행해 보세요.</div>`;
    }

    // Positions
    document.getElementById("positions-count").textContent = data.positions.length;
    const posBody = document.getElementById("league-positions-body");
    posBody.innerHTML = data.positions.length
      ? data.positions
          .map(
            (p) => `
          <tr>
            <td>${p.portfolio_name}</td>
            <td><strong>${p.stock_name}</strong> <span class="muted mono" style="font-size:11px">${p.ticker}</span></td>
            <td class="num">${p.quantity}</td>
            <td class="num">${fmtMoney(p.avg_price, p.currency)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">보유 중인 가상 포지션이 없습니다.</td></tr>`;

    // Trades
    document.getElementById("trades-count").textContent = data.trades.length;
    const trBody = document.getElementById("league-trades-body");
    trBody.innerHTML = data.trades.length
      ? data.trades
          .map(
            (t) => `
          <tr>
            <td class="mono muted" style="white-space:nowrap;font-size:12px">${t.executed_at}</td>
            <td style="white-space:nowrap">${t.portfolio_name}</td>
            <td><span class="side-pill ${t.side === "BUY" ? "buy" : "sell"}">${t.side}</span></td>
            <td style="white-space:nowrap"><strong>${t.stock_name}</strong></td>
            <td class="num">${fmtMoney(t.amount_krw, "KRW")}</td>
            <td class="reason-cell">${t.reason}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty-state">아직 체결된 가상 매매 이력이 없습니다.</td></tr>`;
  } catch (e) {
    toast(e.message, "err");
  }
}

async function runLeague(runAi) {
  const btn = document.getElementById(runAi ? "btn-league-ai" : "btn-league-quant");
  const orig = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = runAi ? "AI 분석 및 실행 중..." : "시세 갱신 중...";
  try {
    const res = await apiFetch("/api/league/run", {
      method: "POST",
      body: JSON.stringify({ run_ai: runAi }),
    });
    toast(`갱신 완료 · 종목 ${res.updated}개 · 체결 ${res.trades}건 · AI ${res.ai_ran}건`);
    await loadLeague();
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.innerHTML = orig;
  }
}

// ─── VIEW 2: ANALYSIS ─────────────────────────────────────────────────────────
async function loadAnalysis(ticker, period = "1y") {
  state.analysisTicker = ticker;
  state.analysisPeriod = period;
  const sel = document.getElementById("analysis-ticker-select");
  if (Array.from(sel.options).some((o) => o.value === ticker)) {
    sel.value = ticker;
  }

  try {
    const data = await apiFetch(`/api/stock/${encodeURIComponent(ticker)}?period=${period}`);
    state.analysisData = data;
    renderAnalysisHeader(data);
    renderAnalysisCharts(data);
    renderAnalysisReport(data);
    renderAnalysisNews(data);
    renderAnalysisHistory(data);
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderAnalysisHeader(data) {
  const ind = data.indicators || {};
  const f = data.fundamentals || {};
  document.getElementById("an-name").textContent = data.name;
  document.getElementById("an-ticker").textContent = data.ticker;
  document.getElementById("an-market").textContent = `${data.market} · ${data.currency}`;
  document.getElementById("an-price").textContent = fmtMoney(ind.close, data.currency);

  const ret1 = document.getElementById("an-ret1d");
  ret1.textContent = fmtPct(ind.ret_1d_pct);
  ret1.className = `stock-change mono ${pctClass(ind.ret_1d_pct)}`;

  const r5 = document.getElementById("an-ret5d");
  r5.textContent = fmtPct(ind.ret_5d_pct);
  r5.className = `mini-kpi-val mono ${pctClass(ind.ret_5d_pct)}`;

  const r20 = document.getElementById("an-ret20d");
  r20.textContent = fmtPct(ind.ret_20d_pct);
  r20.className = `mini-kpi-val mono ${pctClass(ind.ret_20d_pct)}`;

  document.getElementById("an-rsi").textContent = ind.rsi14 !== null && ind.rsi14 !== undefined ? ind.rsi14.toFixed(1) : "-";
  document.getElementById("an-vol").textContent = ind.vol_ratio !== null && ind.vol_ratio !== undefined ? `${ind.vol_ratio.toFixed(2)}x` : "-";
  const pe = f.pe_ratio ? Number(f.pe_ratio).toFixed(1) : "-";
  const pb = f.pb_ratio ? Number(f.pb_ratio).toFixed(2) : "-";
  document.getElementById("an-val").textContent = `${pe} / ${pb}`;
}

function renderAnalysisCharts(data) {
  const c = data.chart;
  const candleChart = mountChart("an-candle", "analysis-candle-chart", 390);

  const candleSeries = candleChart.addCandlestickSeries({
    upColor: "#f04452",
    downColor: "#3182f6",
    borderUpColor: "#f04452",
    borderDownColor: "#3182f6",
    wickUpColor: "#f04452",
    wickDownColor: "#3182f6",
  });
  candleSeries.setData(dedupeByTime(c.candles));

  const volSeries = candleChart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "",
  });
  volSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  volSeries.setData(dedupeByTime(c.volumes));

  if (document.getElementById("toggle-sma20").checked) {
    const s20 = candleChart.addLineSeries({ color: "#f59e0b", lineWidth: 1.5, priceLineVisible: false });
    s20.setData(dedupeByTime(c.sma20));
  }
  if (document.getElementById("toggle-sma60").checked) {
    const s60 = candleChart.addLineSeries({ color: "#60a5fa", lineWidth: 1.5, priceLineVisible: false });
    s60.setData(dedupeByTime(c.sma60));
  }
  if (document.getElementById("toggle-bb").checked) {
    const bu = candleChart.addLineSeries({ color: "rgba(148,163,184,0.5)", lineWidth: 1, lineStyle: 2, priceLineVisible: false });
    const bl = candleChart.addLineSeries({ color: "rgba(148,163,184,0.5)", lineWidth: 1, lineStyle: 2, priceLineVisible: false });
    bu.setData(dedupeByTime(c.bb_upper));
    bl.setData(dedupeByTime(c.bb_lower));
  }
  candleChart.timeScale().fitContent();

  // RSI Subchart
  const rsiChart = mountChart("an-rsi", "analysis-rsi-chart", 110);
  const rsiSeries = rsiChart.addLineSeries({
    color: "#a78bfa",
    lineWidth: 1.6,
    priceLineVisible: false,
  });
  rsiSeries.setData(dedupeByTime(c.rsi14));
  rsiSeries.createPriceLine({ price: 70, color: "rgba(240,68,82,0.45)", lineWidth: 1, lineStyle: 2, axisLabelVisible: true });
  rsiSeries.createPriceLine({ price: 30, color: "rgba(49,130,246,0.45)", lineWidth: 1, lineStyle: 2, axisLabelVisible: true });
  rsiChart.timeScale().fitContent();

  // Sync visible range
  candleChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
    if (range) rsiChart.timeScale().setVisibleLogicalRange(range);
  });
}

function renderAnalysisReport(data) {
  const body = document.getElementById("an-report-body");
  const meta = document.getElementById("an-report-meta");
  if (!data.reports || data.reports.length === 0) {
    meta.textContent = "-";
    body.innerHTML = `<div class="empty-state">아직 생성된 AI 리포트가 없습니다. 우측 상단의 [AI 리포트 생성]을 눌러 분석을 시작하세요.</div>`;
    return;
  }
  const r = data.reports[0];
  meta.textContent = `${r.analyzed_at} · ${r.model_name}`;
  const actionMap = {
    BUY: { label: "매수 우위 · BUY", cls: "buy" },
    SELL: { label: "주의/매도 · SELL", cls: "sell" },
    HOLD: { label: "중립/관망 · HOLD", cls: "hold" },
  };
  const act = actionMap[r.action] || actionMap.HOLD;
  body.innerHTML = `
    <div class="report-header-bar">
      <span class="report-action-lg side-pill ${act.cls}">${act.label}</span>
      <div class="report-stats mono">
        <span>확신도 <strong>${r.confidence}%</strong></span>
        <span>점수 <strong class="${pctClass(r.score)}">${r.score >= 0 ? "+" : ""}${r.score}</strong></span>
      </div>
    </div>
    <div class="report-section">
      <div class="report-section-title">핵심 요약</div>
      <div class="report-section-text">${r.summary}</div>
    </div>
    <div class="report-section">
      <div class="report-section-title">기술적 관점</div>
      <div class="report-section-text">${r.technical_view || "-"}</div>
    </div>
    <div class="report-section">
      <div class="report-section-title">뉴스 · 펀더멘털</div>
      <div class="report-section-text">${r.news_view || "-"}</div>
    </div>
    <div class="report-section">
      <div class="report-section-title">리스크 요인</div>
      <div class="report-section-text muted">${r.risks || "-"}</div>
    </div>
  `;
}

function renderAnalysisNews(data) {
  const list = document.getElementById("an-news-list");
  if (!data.news || data.news.length === 0) {
    list.innerHTML = `<li class="empty-state">수집된 최신 뉴스가 없습니다.</li>`;
    return;
  }
  list.innerHTML = data.news
    .map(
      (n) => `
      <li class="news-item">
        <a class="news-link" href="${n.link || "#"}" target="_blank" rel="noopener noreferrer">${n.title}</a>
        <div class="news-meta">${n.source || ""} ${n.published ? `· ${n.published}` : ""}</div>
      </li>`
    )
    .join("");
}

function renderAnalysisHistory(data) {
  const tbody = document.getElementById("an-history-body");
  if (!data.reports || data.reports.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">분석 기록이 없습니다.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.reports
    .map((r) => {
      const cls = r.action === "BUY" ? "buy" : r.action === "SELL" ? "sell" : "hold";
      return `
      <tr>
        <td class="mono muted" style="white-space:nowrap">${r.analyzed_at}</td>
        <td><span class="side-pill ${cls}">${r.action}</span></td>
        <td class="num">${r.confidence}%</td>
        <td class="num ${pctClass(r.score)}">${r.score >= 0 ? "+" : ""}${r.score}</td>
        <td class="num">${fmtMoney(r.price_at_analysis, data.currency)}</td>
        <td class="num ${pctClass(r.since_return_pct)}">${fmtPct(r.since_return_pct)}</td>
        <td class="reason-cell">${r.summary}</td>
      </tr>`;
    })
    .join("");
}

// ─── VIEW 3: BACKTEST ─────────────────────────────────────────────────────────
function renderBacktestParams() {
  const strat = document.getElementById("bt-strategy").value;
  const box = document.getElementById("bt-params-box");
  if (strat === "SMA_CROSS") {
    box.innerHTML = `
      <div class="field-row">
        <div class="field"><label>단기 이평선 (일)</label><input id="p-sw" class="text-input mono" type="number" value="20" min="3" max="100" /></div>
        <div class="field"><label>장기 이평선 (일)</label><input id="p-lw" class="text-input mono" type="number" value="60" min="10" max="250" /></div>
      </div>`;
  } else if (strat === "RSI_REVERSAL") {
    box.innerHTML = `
      <div class="field-row">
        <div class="field"><label>매수 RSI 이하</label><input id="p-rb" class="text-input mono" type="number" value="32" min="10" max="50" /></div>
        <div class="field"><label>매도 RSI 이상</label><input id="p-rs" class="text-input mono" type="number" value="70" min="50" max="90" /></div>
      </div>`;
  } else if (strat === "BB_REVERSION") {
    box.innerHTML = `
      <div class="field-row">
        <div class="field"><label>볼린저 기간 (일)</label><input id="p-bw" class="text-input mono" type="number" value="20" min="10" max="50" /></div>
        <div class="field"><label>표준편차 배수</label><input id="p-bs" class="text-input mono" type="number" value="2.0" step="0.1" min="1.0" max="3.5" /></div>
      </div>`;
  } else {
    box.innerHTML = `<div class="panel-desc">매월 첫 거래일 균등 분할 매수 시뮬레이션</div>`;
  }
}

async function handleBacktestSubmit(e) {
  e.preventDefault();
  const btn = document.getElementById("btn-run-backtest");
  btn.disabled = true;
  btn.textContent = "시뮬레이션 계산 중...";

  const strat = document.getElementById("bt-strategy").value;
  const params = {};
  if (strat === "SMA_CROSS") {
    params.short_window = Number(document.getElementById("p-sw").value || 20);
    params.long_window = Number(document.getElementById("p-lw").value || 60);
  } else if (strat === "RSI_REVERSAL") {
    params.rsi_buy = Number(document.getElementById("p-rb").value || 32);
    params.rsi_sell = Number(document.getElementById("p-rs").value || 70);
  } else if (strat === "BB_REVERSION") {
    params.bb_window = Number(document.getElementById("p-bw").value || 20);
    params.bb_std = Number(document.getElementById("p-bs").value || 2.0);
  }

  const ticker =
    document.getElementById("bt-ticker-custom").value.trim() ||
    document.getElementById("bt-ticker-select").value;

  try {
    const res = await apiFetch("/api/backtest", {
      method: "POST",
      body: JSON.stringify({
        ticker,
        period: document.getElementById("bt-period").value,
        initial_capital: Number(document.getElementById("bt-capital").value || 10000000),
        strategy: strat,
        stop_loss_pct: Number(document.getElementById("bt-sl").value || 0),
        take_profit_pct: Number(document.getElementById("bt-tp").value || 0),
        params,
      }),
    });

    const m = res.metrics;
    document.getElementById("bt-kpi-grid").innerHTML = `
      <div class="kpi-card"><span class="kpi-label">전략 총 수익률</span><span class="kpi-val mono ${pctClass(m.total_return_pct)}">${fmtPct(m.total_return_pct)}</span></div>
      <div class="kpi-card"><span class="kpi-label">단순 보유</span><span class="kpi-val mono ${pctClass(m.bh_return_pct)}">${fmtPct(m.bh_return_pct)}</span></div>
      <div class="kpi-card"><span class="kpi-label">초과 수익</span><span class="kpi-val mono ${pctClass(m.alpha_pct)}">${fmtPct(m.alpha_pct)}</span></div>
      <div class="kpi-card"><span class="kpi-label">연환산 CAGR</span><span class="kpi-val mono ${pctClass(m.cagr_pct)}">${fmtPct(m.cagr_pct)}</span></div>
      <div class="kpi-card"><span class="kpi-label">최대낙폭 MDD</span><span class="kpi-val mono down">${m.mdd_pct.toFixed(2)}%</span></div>
      <div class="kpi-card"><span class="kpi-label">샤프 · 승률</span><span class="kpi-val mono">${m.sharpe} · ${m.win_rate_pct !== null ? `${m.win_rate_pct}%` : "-"}</span></div>
    `;

    document.getElementById("bt-eq-title").textContent = `${res.name} (${res.ticker}) — 전략 vs 단순 보유 수익률 (%)`;

    // Equity chart
    const eqChart = mountChart("bt-eq", "bt-equity-chart", 250);
    const sStrat = eqChart.addLineSeries({ color: "#f04452", lineWidth: 2.2 });
    const sBh = eqChart.addLineSeries({ color: "#64748b", lineWidth: 1.5, lineStyle: 2 });
    sStrat.setData(dedupeByTime(res.equity_curve.strategy));
    sBh.setData(dedupeByTime(res.equity_curve.benchmark));
    eqChart.timeScale().fitContent();

    // Candle + markers
    const cChart = mountChart("bt-candle", "bt-candle-chart", 320);
    const cSeries = cChart.addCandlestickSeries({
      upColor: "#f04452",
      downColor: "#3182f6",
      borderUpColor: "#f04452",
      borderDownColor: "#3182f6",
      wickUpColor: "#f04452",
      wickDownColor: "#3182f6",
    });
    cSeries.setData(dedupeByTime(res.chart.candles));
    const sortedMarkers = [...(res.markers || [])].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    cSeries.setMarkers(sortedMarkers);
    cChart.timeScale().fitContent();

    // Trades table
    document.getElementById("bt-trades-count").textContent = res.trades.length;
    const tbody = document.getElementById("bt-trades-body");
    tbody.innerHTML = res.trades.length
      ? res.trades
          .map(
            (t) => `
          <tr>
            <td class="mono muted">${t.date}</td>
            <td><span class="side-pill ${t.side === "BUY" ? "buy" : "sell"}">${t.side}</span></td>
            <td class="num">${fmtMoney(t.price, res.currency)}</td>
            <td class="num">${t.quantity}</td>
            <td class="num ${pctClass(t.pnl_pct)}">${t.pnl_pct !== null ? fmtPct(t.pnl_pct) : "-"}</td>
            <td class="reason-cell">${t.reason}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty-state">조건에 해당하는 체결 내역이 없습니다.</td></tr>`;

    toast(`${res.name} 백테스팅 완료 (매매 ${m.num_trades}회)`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "시뮬레이션 실행";
  }
}

// ─── VIEW 4: SETTINGS ─────────────────────────────────────────────────────────
function renderSettings() {
  const tbody = document.getElementById("settings-watchlist-body");
  tbody.innerHTML = state.watchlist
    .map(
      (w) => `
      <tr>
        <td><strong>${w.name}</strong></td>
        <td class="mono">${w.ticker}</td>
        <td><span class="market-tag">${w.market}</span></td>
        <td class="num"><button class="btn-ghost-sm" data-del="${w.ticker}">삭제</button></td>
      </tr>`
    )
    .join("");
  tbody.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/watchlist/${encodeURIComponent(btn.dataset.del)}`, { method: "DELETE" });
        toast("관심 종목을 삭제했습니다.");
        await loadMetaAndWatchlist();
        renderSettings();
      } catch (e) {
        toast(e.message, "err");
      }
    });
  });

  if (state.meta) {
    document.getElementById("set-model").value = state.meta.gemini_model || "gemini-2.5-flash";
    const jobsEl = document.getElementById("settings-jobs-list");
    jobsEl.innerHTML = (state.meta.jobs || [])
      .map(
        (j) => `
        <div class="job-row">
          <span class="mono">${j.id}</span>
          <span class="mono muted">${j.next_run || "-"}</span>
        </div>`
      )
      .join("");
  }
}

// ─── Event Wiring ─────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.addEventListener("click", () => switchView(b.dataset.view));
  });

  // Quick search
  document.getElementById("quick-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = document.getElementById("quick-search-input").value.trim();
    if (!val) return;
    state.analysisTicker = val;
    document.getElementById("quick-search-input").value = "";
    switchView("analysis");
  });

  // League buttons
  document.getElementById("btn-league-quant").addEventListener("click", () => runLeague(false));
  document.getElementById("btn-league-ai").addEventListener("click", () => runLeague(true));

  // Analysis controls
  document.getElementById("analysis-ticker-select").addEventListener("change", (e) => {
    loadAnalysis(e.target.value, state.analysisPeriod);
  });
  document.querySelectorAll("#analysis-period-group .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#analysis-period-group .seg-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      if (state.analysisTicker) loadAnalysis(state.analysisTicker, b.dataset.period);
    });
  });
  ["toggle-sma20", "toggle-sma60", "toggle-bb"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => {
      if (state.analysisData) renderAnalysisCharts(state.analysisData);
    });
  });
  document.getElementById("btn-run-ai-analysis").addEventListener("click", async () => {
    if (!state.analysisTicker) return;
    const btn = document.getElementById("btn-run-ai-analysis");
    const orig = btn.innerHTML;
    btn.disabled = true;
    btn.textContent = "Gemini 분석 중...";
    try {
      await apiFetch("/api/stock/analyze", {
        method: "POST",
        body: JSON.stringify({
          ticker: state.analysisTicker,
          name: state.analysisData ? state.analysisData.name : "",
        }),
      });
      toast("AI 분석 리포트가 생성되었습니다.");
      await loadAnalysis(state.analysisTicker, state.analysisPeriod);
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.innerHTML = orig;
    }
  });

  // Backtest
  renderBacktestParams();
  document.getElementById("bt-strategy").addEventListener("change", renderBacktestParams);
  document.getElementById("backtest-form").addEventListener("submit", handleBacktestSubmit);

  // Settings
  document.getElementById("watchlist-add-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ticker = document.getElementById("wl-ticker-in").value.trim();
    const name = document.getElementById("wl-name-in").value.trim();
    try {
      const added = await apiFetch("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ ticker, name }),
      });
      document.getElementById("wl-ticker-in").value = "";
      document.getElementById("wl-name-in").value = "";
      toast(`추가 완료: ${added.name} (${added.ticker})`);
      await loadMetaAndWatchlist();
      renderSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("ai-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/settings/ai", {
        method: "POST",
        body: JSON.stringify({
          gemini_api_key: document.getElementById("set-api-key").value.trim(),
          gemini_model: document.getElementById("set-model").value,
        }),
      });
      document.getElementById("set-api-key").value = "";
      toast("Gemini API 설정을 저장했습니다.");
      await loadMetaAndWatchlist();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btn-test-ai").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/settings/ai/test", {
        method: "POST",
        body: JSON.stringify({
          gemini_api_key: document.getElementById("set-api-key").value.trim(),
          gemini_model: document.getElementById("set-model").value,
        }),
      });
      toast(res.message, res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btn-reset-league").addEventListener("click", async () => {
    if (!confirm("모든 플레이어의 가상 자산과 체결 내역을 1,000만 원으로 초기화할까요?")) return;
    try {
      await apiFetch("/api/league/reset", { method: "POST" });
      toast("가상 매매 리그를 초기화했습니다.");
      await loadLeague();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Initial load
  try {
    await loadMetaAndWatchlist();
    await loadLeague();
  } catch (e) {
    toast(e.message, "err");
  }
});
