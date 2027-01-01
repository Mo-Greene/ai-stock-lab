const state = {
  view: "dashboard",
  theme: localStorage.getItem("stocklab_theme") || "light",
  watchlist: [],
  meta: null,
  dashboardStocks: [],
  dashMarketFilter: "ALL",
  dashSort: "default",
  analysisTicker: null,
  analysisPeriod: "3mo",
  analysisData: null,
  backtestData: null,
  graphFocusTicker: null,
  graphEvFilter: "ALL",
  graphData: null,
  cy: null,
  charts: {},
};

// ─── Utilities ────────────────────────────────────────────────────────────────
async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `요청 실패 (${res.status})`);
  return data;
}

function toast(msg, type = "ok") {
  const root = document.getElementById("toast-root");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function fmtMoney(val, currency = "KRW") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  if (currency === "KRW") return `₩${Math.round(n).toLocaleString("ko-KR")}`;
  if (currency === "PTS") return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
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

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function priceFormatFor(currency) {
  if (currency === "KRW") {
    return {
      type: "custom",
      minMove: 1,
      formatter: (p) => Math.round(p).toLocaleString("ko-KR"),
    };
  }
  if (currency === "PCT") {
    return {
      type: "custom",
      minMove: 0.01,
      formatter: (p) => `${p >= 0 ? "+" : ""}${p.toFixed(1)}%`,
    };
  }
  return {
    type: "custom",
    minMove: 0.01,
    formatter: (p) => p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
  };
}

function chartOptions(container, height) {
  return {
    width: container.clientWidth || 720,
    height,
    layout: {
      background: { type: "solid", color: cssVar("--chart-bg") },
      textColor: cssVar("--chart-text"),
      fontFamily: "Pretendard Variable, Pretendard, -apple-system, sans-serif",
      fontSize: 11,
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: cssVar("--chart-grid") },
      horzLines: { color: cssVar("--chart-grid") },
    },
    rightPriceScale: {
      borderColor: cssVar("--border"),
      minimumWidth: 82,
    },
    timeScale: {
      borderColor: cssVar("--border"),
      timeVisible: false,
      fixLeftEdge: true,
      fixRightEdge: true,
    },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "#8b95a1", width: 1, style: 2 },
      horzLine: { color: "#8b95a1", width: 1, style: 2 },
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
  const chart = LightweightCharts.createChart(el, chartOptions(el, height));
  const ro = new ResizeObserver(() => {
    requestAnimationFrame(() => {
      if (el.clientWidth > 0) chart.applyOptions({ width: el.clientWidth });
    });
  });
  ro.observe(el);
  state.charts[key] = { chart, ro };
  return chart;
}

// ─── Theme ────────────────────────────────────────────────────────────────────
function applyTheme(theme) {
  state.theme = theme;
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("stocklab_theme", theme);
  document.getElementById("icon-moon").classList.toggle("hidden", theme === "dark");
  document.getElementById("icon-sun").classList.toggle("hidden", theme !== "dark");

  if (state.view === "analysis" && state.analysisData) renderAnalysisCharts(state.analysisData);
  if (state.view === "backtest" && state.backtestData) renderBacktestCharts(state.backtestData);
  if (state.view === "graph" && state.graphData) renderCytoscapeGraph(state.graphData);
}

// ─── Navigation & Subtabs ─────────────────────────────────────────────────────
function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-link").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((s) => {
    s.classList.toggle("active", s.id === `view-${view}`);
  });
  window.scrollTo({ top: 0, behavior: "instant" });

  if (view === "dashboard") loadDashboard();
  if (view === "analysis") {
    const tk = state.analysisTicker || (state.watchlist[0] && state.watchlist[0].ticker);
    if (tk) loadAnalysis(tk, state.analysisPeriod);
  }
  if (view === "graph") {
    renderGraphChips();
    loadGraph(state.graphFocusTicker);
  }
  if (view === "settings") {
    renderSettings();
    loadMetaAndWatchlist().then(renderSettings);
  }
}

function wireSubtabs() {
  document.querySelectorAll(".subtabs").forEach((group) => {
    const buttons = group.querySelectorAll(".subtab");
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        buttons.forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const card = group.closest(".card");
        card.querySelectorAll(".subpanel").forEach((p) => {
          p.classList.toggle("active", p.id === btn.dataset.target);
        });
        if ((btn.dataset.target === "bt-tab-candles" || btn.dataset.target === "bt-tab-equity") && state.backtestData) {
          renderBacktestCharts(state.backtestData);
        }
        if (group.dataset.group === "bt-detail") {
          const leg = document.getElementById("bt-eq-legend");
          if (leg) leg.classList.toggle("hidden", btn.dataset.target !== "bt-tab-equity");
        }
      });
    });
  });
}

// ─── Bootstrap Meta & Watchlist ───────────────────────────────────────────────
async function loadMetaAndWatchlist() {
  const [meta, wl] = await Promise.all([apiFetch("/api/meta"), apiFetch("/api/watchlist")]);
  state.meta = meta;
  state.watchlist = wl.items || [];

  document.getElementById("meta-fx").textContent = `USD ₩${Math.round(meta.fx_rate).toLocaleString("ko-KR")}`;
  const aiEl = document.getElementById("meta-ai");
  const syncPriceBtn = document.getElementById("btn-sync-prices");
  const syncAiBtn = document.getElementById("btn-sync-ai");
  const graphSyncBtn = document.getElementById("btn-graph-sync");
  const graphAiBtn = document.getElementById("btn-graph-ai");
  if (meta.ai_configured) {
    aiEl.textContent = meta.gemini_model;
    aiEl.className = "meta-chip on";
    if (syncPriceBtn) syncPriceBtn.className = "btn btn-secondary";
    if (syncAiBtn) syncAiBtn.className = "btn btn-primary";
    if (graphSyncBtn) graphSyncBtn.className = "btn btn-secondary";
    if (graphAiBtn) graphAiBtn.className = "btn btn-primary";
  } else {
    aiEl.textContent = "AI 미연결";
    aiEl.className = "meta-chip off";
    if (syncPriceBtn) syncPriceBtn.className = "btn btn-primary";
    if (syncAiBtn) syncAiBtn.className = "btn btn-secondary";
    if (graphSyncBtn) graphSyncBtn.className = "btn btn-primary";
    if (graphAiBtn) graphAiBtn.className = "btn btn-secondary";
  }

  renderAnalysisChips();
  renderGraphChips();

  const optionsHtml = state.watchlist
    .map((w) => `<option value="${w.ticker}">${w.name} (${w.ticker})</option>`)
    .join("");
  document.getElementById("bt-ticker-select").innerHTML = optionsHtml;
}

function renderAnalysisChips() {
  const el = document.getElementById("analysis-chips");
  el.innerHTML = state.watchlist
    .map(
      (w) => `
      <button class="chip ${state.analysisTicker === w.ticker ? "active" : ""}" data-ticker="${w.ticker}">
        <span>${w.name}</span>
        <span class="chip-tk mono">${w.ticker}</span>
      </button>`
    )
    .join("");
  el.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => loadAnalysis(btn.dataset.ticker, state.analysisPeriod));
  });
}

// ─── VIEW 1: REAL MARKET DASHBOARD ────────────────────────────────────────────
async function loadDashboard() {
  try {
    const data = await apiFetch("/api/dashboard");

    // 4 Real Market Index cards
    document.getElementById("market-indices").innerHTML = (data.indices || [])
      .map(
        (idx) => `
        <div class="card kpi">
          <span class="kpi-k">${idx.name}</span>
          <span class="kpi-v mono">${fmtMoney(idx.value, idx.unit)}</span>
          <span class="kpi-sub mono ${pctClass(idx.change_pct)}">
            ${idx.change_pct != null ? fmtPct(idx.change_pct) : "-"} ${idx.date ? `· ${idx.date}` : ""}
          </span>
        </div>`
      )
      .join("");

    // Actionable signals strip
    const sigs = data.signals || [];
    const sigWrap = document.getElementById("dash-signals-wrap");
    if (sigs.length > 0) {
      sigWrap.classList.remove("hidden");
      const sigEl = document.getElementById("dash-signals");
      sigEl.innerHTML = sigs
        .map(
          (sg) => `
          <div class="signal-card" data-open-ticker="${sg.ticker}">
            <div class="signal-top">
              <strong>${sg.name}</strong>
              <span class="pill ${sg.tone}">${sg.badge}</span>
            </div>
            <div class="signal-metric mono">${sg.metric}</div>
            <div class="signal-tip">${sg.tip}</div>
          </div>`
        )
        .join("");
      sigEl.querySelectorAll("[data-open-ticker]").forEach((card) => {
        card.addEventListener("click", () => {
          state.analysisTicker = card.dataset.openTicker;
          switchView("analysis");
        });
      });
    } else {
      sigWrap.classList.add("hidden");
    }

    // Upcoming real earnings / ex-dividend calendar strip
    const evs = data.upcoming_events || [];
    const evWrap = document.getElementById("dash-events-wrap");
    if (evs.length > 0) {
      evWrap.classList.remove("hidden");
      const evEl = document.getElementById("dash-events");
      evEl.innerHTML = evs
        .map(
          (ev) => `
          <div class="event-chip" data-open-ticker="${ev.ticker}">
            <div class="event-chip-top">
              <strong>${ev.name}</strong>
              <span class="pill ${ev.type === "earnings" ? "buy" : "hold"} mono">${ev.label} ${ev.d_label}</span>
            </div>
            <div class="sub mono">${ev.date} · ${ev.detail}</div>
          </div>`
        )
        .join("");
      evEl.querySelectorAll("[data-open-ticker]").forEach((card) => {
        card.addEventListener("click", () => {
          state.analysisTicker = card.dataset.openTicker;
          switchView("analysis");
        });
      });
    } else {
      evWrap.classList.add("hidden");
    }

    // Market session status + DB summary
    const st = data.db_stats || {};
    const ms = data.market_status || {};
    const krTxt = ms.KR ? `KR ${ms.KR.status} (${ms.KR.latest_date})` : "";
    const usTxt = ms.US ? `US ${ms.US.status} (${ms.US.latest_date})` : "";
    const marketTxt = [krTxt, usTxt].filter(Boolean).join(" · ");
    document.getElementById("dash-db-summary").textContent =
      `${marketTxt ? marketTxt + " · " : ""}DB ${st.retention_days || 90}일 (${(st.price_rows || 0).toLocaleString()}건)`;

    // Watchlist real data table (with filter & sort + 20-day SVG sparklines)
    state.dashboardStocks = data.stocks || [];
    renderDashboardTable();

    // Recent AI reports
    const reps = data.recent_reports || [];
    document.getElementById("dash-reports-count").textContent = reps.length;
    document.getElementById("dash-reports-body").innerHTML = reps.length
      ? reps
          .map((r) => {
            const cls = r.action === "BUY" ? "buy" : r.action === "SELL" ? "sell" : "hold";
            return `
            <tr>
              <td class="mono sub" style="white-space:nowrap">${r.analyzed_at}</td>
              <td style="white-space:nowrap"><strong>${r.stock_name}</strong></td>
              <td><span class="pill ${cls}">${r.action}</span></td>
              <td class="num">${r.confidence}%</td>
              <td class="num ${pctClass(r.score)}">${r.score >= 0 ? "+" : ""}${r.score}</td>
              <td class="reason">${r.summary}</td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="empty">아직 생성된 AI 분석 리포트가 없습니다. 설정에서 Gemini API 키를 연결한 뒤 분석을 실행해 보세요.</td></tr>`;
  } catch (e) {
    toast(e.message, "err");
  }
}

function buildSparklineSvg(values) {
  if (!values || values.length < 2) return `<span class="sub">-</span>`;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const w = 72;
  const h = 22;
  const pts = values
    .map((v, i) => {
      const x = (i / (values.length - 1)) * (w - 4) + 2;
      const y = h - 3 - ((v - min) / span) * (h - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const up = values[values.length - 1] >= values[0];
  const color = up ? "var(--up)" : "var(--down)";
  return `<svg class="spark-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline fill="none" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" points="${pts}"/></svg>`;
}

function renderDashboardTable() {
  let rows = [...(state.dashboardStocks || [])];
  if (state.dashMarketFilter !== "ALL") {
    rows = rows.filter((s) => s.market === state.dashMarketFilter);
  }
  if (state.dashSort === "score_desc") {
    rows.sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
  } else if (state.dashSort === "ret1d_desc") {
    rows.sort((a, b) => (b.ret_1d_pct ?? -999) - (a.ret_1d_pct ?? -999));
  } else if (state.dashSort === "ret20d_desc") {
    rows.sort((a, b) => (b.ret_20d_pct ?? -999) - (a.ret_20d_pct ?? -999));
  } else if (state.dashSort === "rsi_asc") {
    rows.sort((a, b) => (a.rsi14 ?? 999) - (b.rsi14 ?? 999));
  }

  document.getElementById("dash-stocks-count").textContent = rows.length;
  const sBody = document.getElementById("dash-stocks-body");
  sBody.innerHTML = rows.length
    ? rows
        .map((s) => {
          const aiPill = s.ai_action
            ? `<span class="pill ${s.ai_action === "BUY" ? "buy" : s.ai_action === "SELL" ? "sell" : "hold"}">${s.ai_action} ${s.ai_confidence}%</span>`
            : `<span class="sub">-</span>`;
          return `
          <tr class="row-clickable" data-open-ticker="${s.ticker}">
            <td>
              <strong>${s.name}</strong>
              <span class="sub mono" style="margin-left:6px">${s.ticker}</span>
              ${s.date ? `<span class="sub mono" style="margin-left:6px;font-size:11px">${s.date.slice(5)}</span>` : ""}
            </td>
            <td>${buildSparklineSvg(s.sparkline)}</td>
            <td class="num"><strong>${fmtMoney(s.close, s.currency)}</strong></td>
            <td class="num ${pctClass(s.ret_1d_pct)}">${fmtPct(s.ret_1d_pct)}</td>
            <td class="num ${pctClass(s.ret_5d_pct)}">${fmtPct(s.ret_5d_pct)}</td>
            <td class="num ${pctClass(s.ret_20d_pct)}">${fmtPct(s.ret_20d_pct)}</td>
            <td class="num">${s.rsi14 != null ? s.rsi14.toFixed(1) : "-"}</td>
            <td class="num">${s.vol_ratio != null ? `${s.vol_ratio.toFixed(2)}x` : "-"}</td>
            <td class="num"><strong>${s.score != null ? `${s.score}점` : "-"}</strong></td>
            <td><span class="pill ${s.signal_tone}">${s.signal_label}</span></td>
            <td>${aiPill}</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="11" class="empty">조건에 맞는 관심 종목이 없습니다.</td></tr>`;

  sBody.querySelectorAll("[data-open-ticker]").forEach((tr) => {
    tr.style.cursor = "pointer";
    tr.addEventListener("click", () => {
      state.analysisTicker = tr.dataset.openTicker;
      switchView("analysis");
    });
  });
}

async function runSync(runAi) {
  const btn = document.getElementById(runAi ? "btn-sync-ai" : "btn-sync-prices");
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = runAi ? "시세 · AI 분석 중..." : "시세 동기화 중...";
  try {
    const res = await apiFetch("/api/sync", {
      method: "POST",
      body: JSON.stringify({ run_ai: runAi }),
    });
    const purged = res.purged ? res.purged.deleted_prices + res.purged.deleted_reports : 0;
    const skipTxt = res.ai_skipped ? ` · 휴장/중복 스킵 ${res.ai_skipped}건` : "";
    toast(`동기화 완료 · 종목 ${res.updated}개 · AI ${res.ai_ran}건${skipTxt} · 90일 초과 ${purged}건 정리`);
    await loadDashboard();
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

// ─── VIEW 2: STOCK ANALYSIS ───────────────────────────────────────────────────
async function loadAnalysis(ticker, period = "3mo") {
  state.analysisTicker = ticker;
  state.analysisPeriod = period;
  renderAnalysisChips();

  try {
    const data = await apiFetch(`/api/stock/${encodeURIComponent(ticker)}?period=${period}`);
    state.analysisData = data;
    renderAnalysisHeader(data);
    renderAnalysisCharts(data);
    renderAnalysisScorecard(data.scorecard);
    renderAnalysisNote(data.note);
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
  const evBadge = document.getElementById("an-event-badge");
  const nextEv = (data.events || [])[0];
  if (evBadge) {
    if (nextEv) {
      evBadge.textContent = `${nextEv.label} ${nextEv.d_label} (${nextEv.date.slice(5)})`;
      evBadge.className = `pill ${nextEv.type === "earnings" ? "buy" : "hold"} mono`;
    } else {
      evBadge.className = "pill hold hidden";
    }
  }
  document.getElementById("an-price").textContent = fmtMoney(ind.close, data.currency);

  const d1 = document.getElementById("an-ret1d");
  d1.textContent = fmtPct(ind.ret_1d_pct);
  d1.className = `price-delta mono ${pctClass(ind.ret_1d_pct)}`;

  const r5 = document.getElementById("an-ret5d");
  r5.textContent = fmtPct(ind.ret_5d_pct);
  r5.className = `stat-v mono ${pctClass(ind.ret_5d_pct)}`;

  const r20 = document.getElementById("an-ret20d");
  r20.textContent = fmtPct(ind.ret_20d_pct);
  r20.className = `stat-v mono ${pctClass(ind.ret_20d_pct)}`;

  document.getElementById("an-rsi").textContent = ind.rsi14 != null ? ind.rsi14.toFixed(1) : "-";
  document.getElementById("an-vol").textContent = ind.vol_ratio != null ? `${ind.vol_ratio.toFixed(2)}x` : "-";
  const valLabel = document.getElementById("an-val-label");
  const valEl = document.getElementById("an-val");
  if (f.pe_ratio || f.pb_ratio) {
    valLabel.textContent = "PER / PBR";
    const pe = f.pe_ratio ? Number(f.pe_ratio).toFixed(1) : "-";
    const pb = f.pb_ratio ? Number(f.pb_ratio).toFixed(2) : "-";
    valEl.textContent = `${pe} / ${pb}`;
    valEl.className = "stat-v mono";
  } else if (f.from_52w_high_pct != null) {
    valLabel.textContent = "52주 고점 대비";
    valEl.textContent = fmtPct(f.from_52w_high_pct);
    valEl.className = `stat-v mono ${pctClass(f.from_52w_high_pct)}`;
  } else {
    valLabel.textContent = "52주 고점";
    valEl.textContent = f.high_52w ? fmtMoney(f.high_52w, data.currency) : "-";
    valEl.className = "stat-v mono";
  }
}

function renderAnalysisCharts(data) {
  const c = data.chart;
  const candles = dedupeByTime(c.candles);
  const pf = priceFormatFor(data.currency);
  const chart = mountChart("an-candle", "analysis-candle-chart", 400);

  const candle = chart.addCandlestickSeries({
    upColor: "#f04452",
    downColor: "#3182f6",
    borderUpColor: "#f04452",
    borderDownColor: "#3182f6",
    wickUpColor: "#f04452",
    wickDownColor: "#3182f6",
    priceFormat: pf,
  });
  candle.setData(candles);

  const vol = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "",
    lastValueVisible: false,
    priceLineVisible: false,
  });
  vol.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
  vol.setData(dedupeByTime(c.volumes));

  let s20Series = null;
  let s60Series = null;
  if (document.getElementById("toggle-sma20").checked) {
    s20Series = chart.addLineSeries({ color: "#f59e0b", lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, priceFormat: pf });
    s20Series.setData(dedupeByTime(c.sma20));
  }
  if (document.getElementById("toggle-sma60").checked) {
    s60Series = chart.addLineSeries({ color: "#3182f6", lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, priceFormat: pf });
    s60Series.setData(dedupeByTime(c.sma60));
  }
  if (document.getElementById("toggle-bb").checked) {
    chart
      .addLineSeries({ color: "#94a3b8", lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
      .setData(dedupeByTime(c.bb_upper));
    chart
      .addLineSeries({ color: "#94a3b8", lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
      .setData(dedupeByTime(c.bb_lower));
  }
  if (document.getElementById("toggle-sr")?.checked && data.levels) {
    if (data.levels.resistance) {
      candle.createPriceLine({
        price: data.levels.resistance,
        color: "rgba(240,68,82,0.55)",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "저항",
      });
    }
    if (data.levels.support) {
      candle.createPriceLine({
        price: data.levels.support,
        color: "rgba(49,130,246,0.55)",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "지지",
      });
    }
  }
  chart.timeScale().fitContent();

  // Live OHLCV crosshair readout bar
  const ohlcvBar = document.getElementById("chart-ohlcv-bar");
  const lastCandle = candles[candles.length - 1];
  const renderOhlcv = (pt, v20, v60) => {
    if (!pt || !ohlcvBar) return;
    const chgCls = pt.close >= pt.open ? "up" : "down";
    ohlcvBar.innerHTML = `
      <strong>${pt.time}</strong>
      <span>시 ${fmtMoney(pt.open, data.currency)}</span>
      <span>고 ${fmtMoney(pt.high, data.currency)}</span>
      <span>저 ${fmtMoney(pt.low, data.currency)}</span>
      <span class="${chgCls}">종 <strong>${fmtMoney(pt.close, data.currency)}</strong></span>
      ${v20 != null ? `<span style="color:#f59e0b">20일 ${fmtMoney(v20, data.currency)}</span>` : ""}
      ${v60 != null ? `<span style="color:#3182f6">60일 ${fmtMoney(v60, data.currency)}</span>` : ""}
    `;
  };
  if (lastCandle) renderOhlcv(lastCandle, data.indicators?.sma20, data.indicators?.sma60);
  chart.subscribeCrosshairMove((param) => {
    if (!param || !param.time) {
      if (lastCandle) renderOhlcv(lastCandle, data.indicators?.sma20, data.indicators?.sma60);
      return;
    }
    const cd = param.seriesData.get(candle);
    const v20 = s20Series ? param.seriesData.get(s20Series)?.value : null;
    const v60 = s60Series ? param.seriesData.get(s60Series)?.value : null;
    if (cd) renderOhlcv({ time: param.time, ...cd }, v20, v60);
  });

  const showRsi = document.getElementById("toggle-rsi").checked;
  const rsiWrap = document.getElementById("rsi-section");
  rsiWrap.classList.toggle("hidden", !showRsi);
  if (showRsi) {
    const rsiChart = mountChart("an-rsi", "analysis-rsi-chart", 130);
    const rsiMap = new Map(dedupeByTime(c.rsi14).map((p) => [p.time, p.value]));
    // Align exact candle timestamps (whitespace where RSI missing) so X-axes lock 1:1
    const alignedRsi = candles.map((pt) =>
      rsiMap.has(pt.time) ? { time: pt.time, value: rsiMap.get(pt.time) } : { time: pt.time }
    );
    const rs = rsiChart.addLineSeries({
      color: "#7c3aed",
      lineWidth: 1.6,
      priceLineVisible: false,
      priceFormat: { type: "custom", minMove: 0.1, formatter: (v) => v.toFixed(1) },
    });
    rs.setData(alignedRsi);
    rs.createPriceLine({ price: 70, color: "rgba(240,68,82,0.45)", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
    rs.createPriceLine({ price: 30, color: "rgba(49,130,246,0.45)", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
    rsiChart.timeScale().fitContent();

    let syncing = false;
    chart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
      if (syncing || !r) return;
      syncing = true;
      rsiChart.timeScale().setVisibleLogicalRange(r);
      syncing = false;
    });
    rsiChart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
      if (syncing || !r) return;
      syncing = true;
      chart.timeScale().setVisibleLogicalRange(r);
      syncing = false;
    });
  }
}

function renderAnalysisScorecard(sc) {
  const card = document.getElementById("an-scorecard-card");
  if (!sc || !sc.checks) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  const badge = document.getElementById("an-score-badge");
  badge.textContent = sc.grade;
  badge.className = `pill ${sc.grade_tone}`;
  document.getElementById("an-score-total").textContent = `${sc.score} / 100`;

  document.getElementById("an-score-checks").innerHTML = sc.checks
    .map((c) => {
      const pct = Math.min(100, Math.round((c.score / c.max) * 100));
      return `
      <div class="score-item">
        <div class="score-item-top">
          <span>${c.factor}</span>
          <span class="mono">${c.score}/${c.max}</span>
        </div>
        <div class="score-bar-track">
          <div class="score-bar-fill ${c.status}" style="width:${pct}%"></div>
        </div>
        <div class="score-item-desc">${c.detail}</div>
      </div>`;
    })
    .join("");

  document.getElementById("an-score-tips").innerHTML = (sc.tips || [])
    .map((t) => `<div class="tip-line">· ${t}</div>`)
    .join("");
}

function renderAnalysisNote(note) {
  const n = note || {};
  document.getElementById("note-target-buy").value = n.target_buy != null ? n.target_buy : "";
  document.getElementById("note-target-sell").value = n.target_sell != null ? n.target_sell : "";
  document.getElementById("note-memo").value = n.memo || "";
  document.getElementById("note-updated-at").textContent = n.updated_at ? `마지막 저장: ${n.updated_at}` : "아직 저장된 메모 없음";
}

function renderAnalysisReport(data) {
  const body = document.getElementById("an-report-body");
  const meta = document.getElementById("an-report-meta");
  if (!data.reports || data.reports.length === 0) {
    meta.textContent = "리포트 없음";
    body.innerHTML = `<div class="empty">아직 AI 리포트가 없습니다. 상단의 [AI 분석 실행]을 눌러 리포트를 생성해 보세요.</div>`;
    return;
  }
  const r = data.reports[0];
  meta.textContent = `${r.analyzed_at} · ${r.model_name}`;
  const map = {
    BUY: { label: "매수 우위", cls: "buy" },
    SELL: { label: "주의 · 매도", cls: "sell" },
    HOLD: { label: "중립 · 관망", cls: "hold" },
  };
  const act = map[r.action] || map.HOLD;
  body.innerHTML = `
    <div class="report-box">
      <div class="report-summary-bar">
        <span class="pill ${act.cls}" style="font-size:13px;padding:5px 11px">${act.label}</span>
        <div class="report-metrics mono">
          <span>확신도 <strong>${r.confidence}%</strong></span>
          <span>점수 <strong class="${pctClass(r.score)}">${r.score >= 0 ? "+" : ""}${r.score}</strong></span>
        </div>
      </div>
      <div class="report-sec">
        <div class="report-sec-k">핵심 요약</div>
        <div class="report-sec-v">${r.summary}</div>
      </div>
      <div class="report-grid">
        <div class="report-sec">
          <div class="report-sec-k">기술적 분석</div>
          <div class="report-sec-v">${r.technical_view || "-"}</div>
        </div>
        <div class="report-sec">
          <div class="report-sec-k">뉴스 · 펀더멘털</div>
          <div class="report-sec-v">${r.news_view || "-"}</div>
        </div>
      </div>
      <div class="report-sec">
        <div class="report-sec-k">리스크 요인</div>
        <div class="report-sec-v sub">${r.risks || "-"}</div>
      </div>
    </div>`;
}

function renderAnalysisNews(data) {
  const list = document.getElementById("an-news-list");
  if (!data.news || data.news.length === 0) {
    list.innerHTML = `<li class="empty">수집된 최신 뉴스가 없습니다.</li>`;
    return;
  }
  list.innerHTML = data.news
    .map(
      (n) => `
      <li class="news-item">
        <a href="${n.link || "#"}" target="_blank" rel="noopener noreferrer">${n.title}</a>
        <div class="sub">${n.source || ""} ${n.published ? `· ${n.published}` : ""}</div>
      </li>`
    )
    .join("");
}

function renderAnalysisHistory(data) {
  const tbody = document.getElementById("an-history-body");
  if (!data.reports || data.reports.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty">저장된 분석 기록이 없습니다.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.reports
    .map((r) => {
      const cls = r.action === "BUY" ? "buy" : r.action === "SELL" ? "sell" : "hold";
      return `
      <tr>
        <td class="mono sub" style="white-space:nowrap">${r.analyzed_at}</td>
        <td><span class="pill ${cls}">${r.action}</span></td>
        <td class="num">${r.confidence}%</td>
        <td class="num ${pctClass(r.score)}">${r.score >= 0 ? "+" : ""}${r.score}</td>
        <td class="num">${fmtMoney(r.price_at_analysis, data.currency)}</td>
        <td class="num ${pctClass(r.since_return_pct)}">${fmtPct(r.since_return_pct)}</td>
        <td class="reason">${r.summary}</td>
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
      <div class="field"><label>단기 이평선 (일)</label><input id="p-sw" class="input mono" type="number" value="20" min="3" max="100" /></div>
      <div class="field"><label>장기 이평선 (일)</label><input id="p-lw" class="input mono" type="number" value="60" min="10" max="250" /></div>`;
  } else if (strat === "RSI_REVERSAL") {
    box.innerHTML = `
      <div class="field"><label>매수 RSI 이하</label><input id="p-rb" class="input mono" type="number" value="32" min="10" max="50" /></div>
      <div class="field"><label>매도 RSI 이상</label><input id="p-rs" class="input mono" type="number" value="70" min="50" max="90" /></div>`;
  } else if (strat === "BB_REVERSION") {
    box.innerHTML = `
      <div class="field"><label>볼린저 기간 (일)</label><input id="p-bw" class="input mono" type="number" value="20" min="10" max="50" /></div>
      <div class="field"><label>표준편차 배수</label><input id="p-bs" class="input mono" type="number" value="2.0" step="0.1" min="1.0" max="3.5" /></div>`;
  } else {
    box.innerHTML = `<div class="sub" style="grid-column:span 2;padding-bottom:8px">매월 첫 거래일 동일 금액 분할 매수</div>`;
  }
}

function renderBacktestCharts(res) {
  const eqActive = document.getElementById("bt-tab-equity").classList.contains("active");
  const cnActive = document.getElementById("bt-tab-candles").classList.contains("active");
  const legendEl = document.getElementById("bt-eq-legend");
  if (legendEl) legendEl.classList.toggle("hidden", !eqActive);

  if (eqActive) {
    const eqChart = mountChart("bt-eq", "bt-equity-chart", 360);
    const pctFmt = priceFormatFor("PCT");
    eqChart
      .addLineSeries({ color: "#f04452", lineWidth: 2.2, priceFormat: pctFmt })
      .setData(dedupeByTime(res.equity_curve.strategy));
    eqChart
      .addLineSeries({ color: "#8b95a1", lineWidth: 1.6, lineStyle: 2, priceFormat: pctFmt, priceLineVisible: false })
      .setData(dedupeByTime(res.equity_curve.benchmark));
    eqChart.timeScale().fitContent();
  }

  if (cnActive) {
    const pf = priceFormatFor(res.currency);
    const cChart = mountChart("bt-candle", "bt-candle-chart", 400);
    const cs = cChart.addCandlestickSeries({
      upColor: "#f04452",
      downColor: "#3182f6",
      borderUpColor: "#f04452",
      borderDownColor: "#3182f6",
      wickUpColor: "#f04452",
      wickDownColor: "#3182f6",
      priceFormat: pf,
    });
    cs.setData(dedupeByTime(res.chart.candles));

    const ov = res.overlays || {};
    if (ov.fast && ov.fast.length) {
      cChart
        .addLineSeries({ color: "#f59e0b", lineWidth: 1.4, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
        .setData(dedupeByTime(ov.fast));
    }
    if (ov.slow && ov.slow.length) {
      cChart
        .addLineSeries({ color: "#3182f6", lineWidth: 1.4, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
        .setData(dedupeByTime(ov.slow));
    }
    if (ov.bb_up && ov.bb_up.length) {
      cChart
        .addLineSeries({ color: "#94a3b8", lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
        .setData(dedupeByTime(ov.bb_up));
      cChart
        .addLineSeries({ color: "#94a3b8", lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
        .setData(dedupeByTime(ov.bb_low));
    }

    const sorted = [...(res.markers || [])].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    cs.setMarkers(sorted);
    cChart.timeScale().fitContent();
  }
}

async function handleBacktestSubmit(e) {
  e.preventDefault();
  const btn = document.getElementById("btn-run-backtest");
  btn.disabled = true;
  btn.textContent = "계산 중...";

  const strat = document.getElementById("bt-strategy").value;
  const params = {};
  if (strat === "SMA_CROSS") {
    params.short_window = Number(document.getElementById("p-sw")?.value || 20);
    params.long_window = Number(document.getElementById("p-lw")?.value || 60);
  } else if (strat === "RSI_REVERSAL") {
    params.rsi_buy = Number(document.getElementById("p-rb")?.value || 32);
    params.rsi_sell = Number(document.getElementById("p-rs")?.value || 70);
  } else if (strat === "BB_REVERSION") {
    params.bb_window = Number(document.getElementById("p-bw")?.value || 20);
    params.bb_std = Number(document.getElementById("p-bs")?.value || 2.0);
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
    state.backtestData = res;
    const m = res.metrics;

    document.getElementById("bt-kpi-grid").innerHTML = `
      <div class="card kpi">
        <span class="kpi-k">전략 수익률</span>
        <span class="kpi-v mono ${pctClass(m.total_return_pct)}">${fmtPct(m.total_return_pct)}</span>
        <span class="kpi-sub">보유 대비 ${m.alpha_pct >= 0 ? "+" : ""}${m.alpha_pct}%p · 연 ${fmtPct(m.cagr_pct)}</span>
      </div>
      <div class="card kpi">
        <span class="kpi-k">단순 보유</span>
        <span class="kpi-v mono ${pctClass(m.bh_return_pct)}">${fmtPct(m.bh_return_pct)}</span>
        <span class="kpi-sub">동일 기간 매수 후 보유</span>
      </div>
      <div class="card kpi">
        <span class="kpi-k">최대낙폭 (MDD)</span>
        <span class="kpi-v mono down">${m.mdd_pct.toFixed(2)}%</span>
        <span class="kpi-sub">고점 대비 최대 하락폭</span>
      </div>
      <div class="card kpi">
        <span class="kpi-k">승률 · 매매 횟수</span>
        <span class="kpi-v mono">${m.win_rate_pct !== null ? `${m.win_rate_pct}%` : "-"} · ${m.num_trades}회</span>
        <span class="kpi-sub">샤프 비율 ${m.sharpe}</span>
      </div>`;

    document.getElementById("bt-eq-title").textContent = `${res.name} (${res.ticker})`;
    renderBacktestCharts(res);

    document.getElementById("bt-trades-count").textContent = res.trades.length;
    document.getElementById("bt-trades-body").innerHTML = res.trades.length
      ? res.trades
          .map(
            (t) => `
          <tr>
            <td class="mono sub">${t.date}</td>
            <td><span class="pill ${t.side === "BUY" ? "buy" : "sell"}">${t.side === "BUY" ? "매수" : "매도"}</span></td>
            <td class="num">${fmtMoney(t.price, res.currency)}</td>
            <td class="num">${t.quantity}</td>
            <td class="num ${pctClass(t.pnl_pct)}">${t.pnl_pct !== null ? fmtPct(t.pnl_pct) : "-"}</td>
            <td class="reason">${t.reason}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty">조건에 해당하는 체결 내역이 없습니다.</td></tr>`;

    toast(`${res.name} 백테스팅 완료`);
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
        <td><span class="tag">${w.market}</span></td>
        <td class="num"><button class="btn-text-del" data-del="${w.ticker}">삭제</button></td>
      </tr>`
    )
    .join("");
  tbody.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/watchlist/${encodeURIComponent(btn.dataset.del)}`, { method: "DELETE" });
        toast("종목을 삭제했습니다.");
        await loadMetaAndWatchlist();
        renderSettings();
      } catch (e) {
        toast(e.message, "err");
      }
    });
  });

  if (state.meta) {
    document.getElementById("set-model").value = state.meta.gemini_model || "gemini-2.5-flash";
    const st = state.meta.db_stats || {};
    const rangeTxt = st.oldest_price_date && st.newest_price_date
      ? `${st.oldest_price_date} ~ ${st.newest_price_date}`
      : "-";
    document.getElementById("settings-db-stats").innerHTML = `
      <div class="job-row"><span>보존 기간</span><span class="mono">최근 ${st.retention_days || 90}일</span></div>
      <div class="job-row"><span>저장된 일봉 시세</span><span class="mono">${(st.price_rows || 0).toLocaleString()}건 (${rangeTxt})</span></div>
      <div class="job-row"><span>지식 그래프 · 뉴스</span><span class="mono">노드 ${st.kg_nodes || 0} · 관계 ${st.kg_edges || 0} · 뉴스 ${st.kg_news || 0}건</span></div>
      <div class="job-row"><span>AI 리포트 · DB 용량</span><span class="mono">${(st.report_rows || 0).toLocaleString()}건 · ${st.db_size_mb || 0}MB</span></div>
    `;
    document.getElementById("settings-jobs-list").innerHTML = (state.meta.jobs || [])
      .map(
        (j) => `
        <div class="job-row">
          <span>${j.id === "kr_close_job" ? "국내장 자동 동기화 (평일 16:00)" : "미국장 자동 동기화 (화~토 06:30)"}</span>
          <span class="mono">${(j.next_run || "-").slice(0, 16)}</span>
        </div>`
      )
      .join("");

    // Alert settings state
    const enEl = document.getElementById("set-alert-enabled");
    if (enEl) enEl.checked = Boolean(state.meta.alert_enabled);
    const lowEl = document.getElementById("set-alert-rsi-low");
    if (lowEl) lowEl.value = state.meta.alert_rsi_low ?? 30;
    const highEl = document.getElementById("set-alert-rsi-high");
    if (highEl) highEl.value = state.meta.alert_rsi_high ?? 70;
    const chip = document.getElementById("alert-status-chip");
    if (chip) {
      const chs = state.meta.alert_channels || {};
      const activeNames = [chs.discord ? "Discord" : null, chs.telegram ? "Telegram" : null].filter(Boolean);
      if (state.meta.alert_enabled && activeNames.length) {
        chip.textContent = `활성 · ${activeNames.join("+")}`;
        chip.className = "meta-chip on";
      } else if (activeNames.length) {
        chip.textContent = `연결됨 (${activeNames.join("+")}) · 비활성`;
        chip.className = "meta-chip off";
      } else {
        chip.textContent = "웹훅 미설정";
        chip.className = "meta-chip off";
      }
    }
    loadRecentAlerts();
  }
}

async function loadRecentAlerts() {
  const el = document.getElementById("settings-alert-logs");
  if (!el) return;
  try {
    const res = await apiFetch("/api/alerts/recent");
    const items = res.items || [];
    el.innerHTML = items.length
      ? items
          .slice(0, 5)
          .map(
            (a) => `
          <div class="job-row">
            <span>${a.message}</span>
            <span class="mono sub">${a.sent_at} · ${a.channel}</span>
          </div>`
          )
          .join("")
      : `<div class="sub">최근 발송·기록된 알림이 없습니다.</div>`;
  } catch {
    el.innerHTML = "";
  }
}

// ─── VIEW 2.5: GRAPHRAG NETWORK ───────────────────────────────────────────────
function renderGraphChips() {
  const el = document.getElementById("graph-chips");
  if (!el) return;
  const allChip = `<button class="chip ${!state.graphFocusTicker ? "active" : ""}" data-gticker="">전체 네트워크</button>`;
  const stockChips = state.watchlist
    .map(
      (w) => `
      <button class="chip ${state.graphFocusTicker === w.ticker ? "active" : ""}" data-gticker="${w.ticker}">
        <span>${w.name}</span>
        <span class="chip-tk mono">${w.ticker}</span>
      </button>`
    )
    .join("");
  el.innerHTML = allChip + stockChips;
  el.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.graphFocusTicker = btn.dataset.gticker || null;
      renderGraphChips();
      loadGraph(state.graphFocusTicker);
    });
  });
}

async function loadGraph(focusTicker = null) {
  try {
    const url = focusTicker ? `/api/graph?ticker=${encodeURIComponent(focusTicker)}` : "/api/graph";
    const data = await apiFetch(url);
    state.graphData = data;
    document.getElementById("graph-stats-text").textContent =
      `노드 ${data.nodes.length} · 관계 ${data.edges.length} · 연결 뉴스 ${data.total_news}건`;
    renderCytoscapeGraph(data);

    // When focusing a specific ticker, select it; on full network keep all nodes bright & show recent news
    if (focusTicker) {
      selectGraphNode(`ticker:${focusTicker}`);
    } else {
      document.getElementById("insp-title").textContent = "전체 네트워크 최신 뉴스";
      const typeEl = document.getElementById("insp-type");
      typeEl.textContent = `${data.nodes.length}개 노드`;
      typeEl.classList.remove("hidden");
      document.getElementById("insp-sub").textContent = "그래프에서 종목·테마·연결선을 클릭하면 상세 관계와 뉴스로 필터링됩니다";
      document.getElementById("btn-insp-open-stock").classList.add("hidden");
      renderInspectorNews(data.recent_news || []);
      renderInspectorRels(
        (data.nodes || [])
          .filter((n) => n.node_type === "TICKER")
          .map((n) => ({
            id: n.id,
            label: n.label,
            node_type: n.node_type,
            relation: `연결 뉴스 ${n.news_count}건`,
            evidence: n.ticker || "",
          }))
      );
    }
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderCytoscapeGraph(data) {
  if (state.cy) {
    state.cy.destroy();
    state.cy = null;
  }
  const container = document.getElementById("cy-container");
  if (!data.nodes || data.nodes.length === 0) {
    container.innerHTML = `<div class="empty">그래프 데이터가 없습니다. 상단의 [그래프 · 뉴스 동기화]를 눌러 구축해 보세요.</div>`;
    return;
  }
  container.innerHTML = "";

  const isDark = state.theme === "dark";
  const textCol = isDark ? "#e2e8f0" : "#191f28";
  const edgeCol = isDark ? "#3b475e" : "#cbd5e1";
  const edgeLabelCol = isDark ? "#94a3b8" : "#64748b";
  const labelBg = isDark ? "#141923" : "#ffffff";

  const filteredEdges =
    state.graphEvFilter === "ALL"
      ? data.edges
      : data.edges.filter((e) => {
          if (state.graphEvFilter === "news") return e.evidence_type === "news" || e.evidence_type === "ai_news";
          return e.evidence_type === state.graphEvFilter;
        });

  const usedNodeIds = new Set(
    state.graphEvFilter === "ALL"
      ? data.nodes.map((n) => n.id)
      : filteredEdges.flatMap((e) => [e.source, e.target])
  );
  const filteredNodes =
    state.graphEvFilter === "ALL"
      ? data.nodes
      : data.nodes.filter((n) => usedNodeIds.has(n.id) || n.node_type === "TICKER");

  document.getElementById("graph-stats-text").textContent =
    `노드 ${filteredNodes.length} · 관계 ${filteredEdges.length} · 연결 뉴스 ${data.total_news}건`;

  const elements = [
    ...filteredNodes.map((n) => ({
      data: {
        id: n.id,
        label: n.news_count > 0 ? `${n.label} (${n.news_count})` : n.label,
        rawLabel: n.label,
        nodeType: n.node_type,
        ticker: n.ticker || "",
      },
    })),
    ...filteredEdges.map((e) => ({
      data: {
        id: e.id,
        source: e.source,
        target: e.target,
        label: e.relation,
        weight: e.weight,
        sentiment: e.sentiment,
        evidence: e.evidence,
      },
    })),
  ];

  const cy = cytoscape({
    container,
    elements,
    minZoom: 0.4,
    maxZoom: 2.2,
    wheelSensitivity: 0.25,
    style: [
      {
        selector: "node",
        style: {
          label: "data(label)",
          "font-family": "Pretendard Variable, Pretendard, sans-serif",
          "font-size": 11.5,
          "font-weight": 600,
          color: textCol,
          "text-valign": "center",
          "text-halign": "center",
          shape: "round-rectangle",
          width: "label",
          height: 30,
          padding: "10px",
          "border-width": 1.5,
          "transition-property": "opacity, border-width",
          "transition-duration": "0.15s",
        },
      },
      {
        selector: 'node[nodeType = "TICKER"]',
        style: {
          "background-color": isDark ? "#1b2b48" : "#eef5ff",
          "border-color": "#3182f6",
          color: isDark ? "#93c5fd" : "#1b64da",
          "font-weight": 700,
          height: 34,
        },
      },
      {
        selector: 'node[nodeType = "THEME"]',
        style: {
          "background-color": isDark ? "#122938" : "#f0f9ff",
          "border-color": "#0ea5e9",
          color: isDark ? "#7dd3fc" : "#0369a1",
        },
      },
      {
        selector: 'node[nodeType = "COMPANY"]',
        style: {
          "background-color": isDark ? "#231d38" : "#f5f3ff",
          "border-color": "#8b5cf6",
          color: isDark ? "#c4b5fd" : "#6d28d9",
        },
      },
      {
        selector: 'node[nodeType = "SECTOR"], node[nodeType = "MACRO"]',
        style: {
          "background-color": isDark ? "#1c2330" : "#f2f4f6",
          "border-color": isDark ? "#475569" : "#94a3b8",
          "border-style": "dashed",
          color: isDark ? "#cbd5e1" : "#4e5968",
          "font-weight": 500,
        },
      },
      {
        selector: "edge",
        style: {
          width: "mapData(weight, 1, 3.2, 1.3, 3.4)",
          "line-color": edgeCol,
          "curve-style": "bezier",
          "target-arrow-shape": "none",
          label: "",
          "font-family": "Pretendard Variable, Pretendard, sans-serif",
          "font-size": 10.5,
          "font-weight": 500,
          color: edgeLabelCol,
          "text-background-color": labelBg,
          "text-background-opacity": 0.94,
          "text-background-padding": "3px",
          "text-background-shape": "roundrectangle",
          "text-rotation": "autorotate",
          "transition-property": "opacity, line-color, width",
          "transition-duration": "0.15s",
        },
      },
      {
        selector: 'edge[sentiment = "positive"]',
        style: { "line-color": "rgba(240, 68, 82, 0.55)" },
      },
      {
        selector: 'edge[sentiment = "negative"]',
        style: { "line-color": "rgba(49, 130, 246, 0.55)" },
      },
      {
        selector: ".dim",
        style: { opacity: 0.16 },
      },
      {
        selector: ".focused",
        style: {
          "border-width": 2.5,
          "z-index": 20,
        },
      },
      {
        selector: "edge.highlighted",
        style: {
          label: "data(label)",
          width: 2.4,
          "line-color": "#3182f6",
          color: textCol,
          "z-index": 15,
        },
      },
    ],
    layout: {
      name: "cose",
      animate: false,
      padding: 20,
      nodeRepulsion: 24000,
      idealEdgeLength: 160,
      edgeElasticity: 90,
      gravity: 0.14,
      componentSpacing: 70,
    },
  });

  cy.on("mouseover", "edge", (evt) => {
    evt.target.addClass("highlighted");
  });
  cy.on("mouseout", "edge", (evt) => {
    if (!evt.target.source().hasClass("focused") && !evt.target.target().hasClass("focused")) {
      evt.target.removeClass("highlighted");
    }
  });

  cy.on("tap", "node", (evt) => {
    selectGraphNode(evt.target.id());
  });

  cy.on("tap", "edge", (evt) => {
    const edge = evt.target;
    const src = edge.source();
    const tgt = edge.target();
    cy.elements().addClass("dim").removeClass("focused highlighted");
    edge.removeClass("dim").addClass("highlighted");
    src.removeClass("dim").addClass("focused");
    tgt.removeClass("dim").addClass("focused");
    selectGraphEdge(src.id(), tgt.id(), edge.data("label"), edge.data("evidence"));
  });

  cy.on("tap", (evt) => {
    if (evt.target === cy) {
      cy.elements().removeClass("dim focused highlighted");
    }
  });

  state.cy = cy;
}

function highlightNodeInCy(nodeId) {
  if (!state.cy) return;
  const node = state.cy.getElementById(nodeId);
  if (!node || node.empty()) return;
  state.cy.elements().addClass("dim").removeClass("focused highlighted");
  const hood = node.closedNeighborhood();
  hood.removeClass("dim");
  node.addClass("focused");
  node.connectedEdges().addClass("highlighted");
}

async function selectGraphNode(nodeId) {
  highlightNodeInCy(nodeId);
  try {
    const detail = await apiFetch(`/api/graph/node?node_id=${encodeURIComponent(nodeId)}`);
    const n = detail.node;
    document.getElementById("insp-title").textContent = n.label;
    const typeEl = document.getElementById("insp-type");
    const typeNames = { TICKER: "종목", THEME: "테마", COMPANY: "연관 기업", SECTOR: "섹터", MACRO: "거시" };
    typeEl.textContent = typeNames[n.node_type] || n.node_type;
    typeEl.classList.remove("hidden");
    document.getElementById("insp-sub").textContent = n.ticker ? `티커 ${n.ticker}` : `노드 ID · ${n.id}`;

    const openBtn = document.getElementById("btn-insp-open-stock");
    if (n.ticker) {
      openBtn.classList.remove("hidden");
      openBtn.onclick = () => {
        state.analysisTicker = n.ticker;
        switchView("analysis");
      };
    } else {
      openBtn.classList.add("hidden");
    }

    renderInspectorNews(detail.news || []);
    renderInspectorRels(detail.neighbors || []);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function selectGraphEdge(srcId, tgtId, relation, evidence) {
  try {
    const detail = await apiFetch(
      `/api/graph/edge?source_id=${encodeURIComponent(srcId)}&target_id=${encodeURIComponent(tgtId)}`
    );
    const evTypeNames = {
      stat: "실측 90일 통계",
      meta: "공식 섹터 분류",
      news: "실제 뉴스 근거",
      ai_news: "AI 뉴스 인용",
    };
    const evs = detail.evidences || [];
    const primaryType = evs[0] ? evTypeNames[evs[0].evidence_type] || evs[0].evidence_type : relation;

    document.getElementById("insp-title").textContent = `${detail.source.label} ↔ ${detail.target.label}`;
    const typeEl = document.getElementById("insp-type");
    typeEl.textContent = primaryType;
    typeEl.classList.remove("hidden");
    document.getElementById("insp-sub").textContent = evs[0]?.evidence || evidence || "연결 근거 상세";
    document.getElementById("btn-insp-open-stock").classList.add("hidden");

    renderInspectorNews(detail.news || []);
    renderInspectorRels(
      evs.map((e) => ({
        id: detail.target.id,
        label: e.relation,
        relation: evTypeNames[e.evidence_type] || e.evidence_type,
        evidence: e.evidence,
      }))
    );
  } catch (e) {
    toast(e.message, "err");
  }
}

function renderInspectorNews(newsList) {
  document.getElementById("insp-news-count").textContent = newsList.length;
  const ul = document.getElementById("insp-news-list");
  if (!newsList.length) {
    ul.innerHTML = `<li class="empty">이 노드에 연결된 뉴스가 아직 없습니다. [그래프 · 뉴스 동기화]를 실행해 보세요.</li>`;
    return;
  }
  ul.innerHTML = newsList
    .map(
      (nw) => `
      <li class="news-item">
        <a href="${nw.link || "#"}" target="_blank" rel="noopener noreferrer">
          <span class="sent-dot ${nw.sentiment || "neutral"}"></span>${nw.title}
        </a>
        <div class="sub">${nw.source || ""} ${nw.published ? `· ${nw.published}` : ""}</div>
      </li>`
    )
    .join("");
}

function renderInspectorRels(rels) {
  document.getElementById("insp-rel-count").textContent = rels.length;
  const el = document.getElementById("insp-rel-list");
  if (!rels.length) {
    el.innerHTML = `<div class="empty">연결된 관계가 없습니다.</div>`;
    return;
  }
  const evTypeMap = { stat: "실측 통계", meta: "공식 섹터", news: "실제 뉴스", ai_news: "AI 인용" };
  el.innerHTML = rels
    .map(
      (r) => `
      <div class="rel-item" data-jump-node="${r.id}">
        <div class="rel-item-top">
          <strong>${r.label}</strong>
          <div style="display:flex;gap:4px;align-items:center">
            ${r.evidence_type ? `<span class="ev-badge">${evTypeMap[r.evidence_type] || r.evidence_type}</span>` : ""}
            <span class="tag">${r.relation}</span>
          </div>
        </div>
        ${r.evidence ? `<div class="rel-evidence">${r.evidence}</div>` : ""}
      </div>`
    )
    .join("");
  el.querySelectorAll("[data-jump-node]").forEach((div) => {
    div.addEventListener("click", () => selectGraphNode(div.dataset.jumpNode));
  });
}

async function runGraphSync(useAi) {
  const btn = document.getElementById(useAi ? "btn-graph-ai" : "btn-graph-sync");
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = useAi ? "AI 관계 추출 중..." : "그래프 동기화 중...";
  try {
    const res = await apiFetch("/api/graph/sync", {
      method: "POST",
      body: JSON.stringify({ use_ai: useAi }),
    });
    toast(`완료 · 종목 ${res.nodes_synced}개 · 뉴스 ${res.news_synced}건 · AI 관계 ${res.ai_relations}건`);
    await loadGraph(state.graphFocusTicker);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function runGraphAsk(question) {
  const q = question.trim();
  if (!q) return;
  const btn = document.getElementById("btn-graph-ask");
  const box = document.getElementById("graph-ask-result");
  btn.disabled = true;
  btn.textContent = "탐색 중...";
  try {
    const res = await apiFetch("/api/graph/ask", {
      method: "POST",
      body: JSON.stringify({ question: q, focus_ticker: state.graphFocusTicker }),
    });
    const nodeChips = (res.matched_nodes || [])
      .map((n) => `<span class="tag">${n.label}</span>`)
      .join("");
    const newsHtml = (res.news || []).length
      ? `<ul class="news-list">${res.news
          .map(
            (nw) => `
          <li class="news-item">
            <a href="${nw.link || "#"}" target="_blank" rel="noopener noreferrer">
              <span class="sent-dot ${nw.sentiment || "neutral"}"></span>${nw.title}
            </a>
            <div class="sub">${nw.source || ""}</div>
          </li>`
          )
          .join("")}</ul>`
      : "";
    box.classList.remove("hidden");
    box.innerHTML = `
      <div class="rag-nodes">
        <span class="sub">참조 노드 (${res.relations_count}개 관계):</span>
        ${nodeChips}
      </div>
      <div class="rag-answer">${res.answer}</div>
      ${newsHtml}
    `;
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "질문하기";
  }
}

async function handleCompareAllStrategies() {
  const btn = document.getElementById("btn-compare-strategies");
  btn.disabled = true;
  btn.textContent = "비교 중...";
  const ticker =
    document.getElementById("bt-ticker-custom").value.trim() ||
    document.getElementById("bt-ticker-select").value;
  try {
    const res = await apiFetch("/api/backtest/compare", {
      method: "POST",
      body: JSON.stringify({
        ticker,
        period: document.getElementById("bt-period").value,
        initial_capital: Number(document.getElementById("bt-capital").value || 10000000),
        stop_loss_pct: Number(document.getElementById("bt-sl").value || 0),
        take_profit_pct: Number(document.getElementById("bt-tp").value || 0),
      }),
    });
    document.getElementById("bt-eq-title").textContent = `${res.name} (${res.ticker}) · ${res.period} 전략 일괄 비교`;
    document.getElementById("bt-compare-body").innerHTML = (res.rows || [])
      .map(
        (r, i) => `
        <tr>
          <td class="mono"><strong>${i + 1}위</strong></td>
          <td><strong>${r.label}</strong></td>
          <td class="num ${pctClass(r.total_return_pct)}"><strong>${fmtPct(r.total_return_pct)}</strong></td>
          <td class="num ${pctClass(r.alpha_pct)}">${r.alpha_pct >= 0 ? "+" : ""}${r.alpha_pct}%p</td>
          <td class="num down">${r.mdd_pct.toFixed(2)}%</td>
          <td class="num">${r.sharpe}</td>
          <td class="num">${r.win_rate_pct !== null ? `${r.win_rate_pct}%` : "-"} · ${r.num_trades}회</td>
        </tr>`
      )
      .join("");
    // Activate the compare subtab automatically
    const group = document.querySelector('[data-group="bt-detail"]');
    group.querySelectorAll(".subtab").forEach((b) => b.classList.toggle("active", b.dataset.target === "bt-tab-compare"));
    const card = group.closest(".card");
    card.querySelectorAll(".subpanel").forEach((p) => p.classList.toggle("active", p.id === "bt-tab-compare"));
    const leg = document.getElementById("bt-eq-legend");
    if (leg) leg.classList.add("hidden");
    toast(`${res.name} 4개 전략 + 단순 보유 비교 완료`);
  } catch (e) {
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "전체 비교";
  }
}

function exportBacktestTradesCsv() {
  if (!state.backtestData || !state.backtestData.trades || !state.backtestData.trades.length) {
    toast("내보낼 체결 내역이 없습니다.", "err");
    return;
  }
  const header = ["date", "side", "price", "quantity", "pnl_pct", "reason"];
  const lines = [
    header.join(","),
    ...state.backtestData.trades.map((t) =>
      [t.date, t.side, t.price, t.quantity, t.pnl_pct ?? "", `"${String(t.reason || "").replace(/"/g, '""')}"`].join(",")
    ),
  ];
  const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `stocklab_backtest_${state.backtestData.ticker}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ─── Init ─────────────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", async () => {
  applyTheme(state.theme);
  wireSubtabs();

  document.getElementById("btn-theme-toggle").addEventListener("click", () => {
    applyTheme(state.theme === "light" ? "dark" : "light");
  });

  document.getElementById("brand-home").addEventListener("click", (e) => {
    e.preventDefault();
    switchView("dashboard");
  });

  document.querySelectorAll(".nav-link").forEach((b) => {
    b.addEventListener("click", () => switchView(b.dataset.view));
  });

  document.getElementById("quick-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = document.getElementById("quick-search-input").value.trim();
    if (!val) return;
    state.analysisTicker = val;
    document.getElementById("quick-search-input").value = "";
    switchView("analysis");
  });

  document.getElementById("btn-sync-prices").addEventListener("click", () => runSync(false));
  document.getElementById("btn-sync-ai").addEventListener("click", () => runSync(true));

  // GraphRAG controls
  document.getElementById("btn-graph-sync").addEventListener("click", () => runGraphSync(false));
  document.getElementById("btn-graph-ai").addEventListener("click", () => runGraphSync(true));
  document.getElementById("btn-cy-in").addEventListener("click", () => state.cy && state.cy.zoom(state.cy.zoom() * 1.2));
  document.getElementById("btn-cy-out").addEventListener("click", () => state.cy && state.cy.zoom(state.cy.zoom() * 0.82));
  document.getElementById("btn-cy-fit").addEventListener("click", () => state.cy && state.cy.fit(undefined, 30));
  document.getElementById("graph-ask-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runGraphAsk(document.getElementById("graph-ask-input").value);
  });
  document.querySelectorAll(".prompt-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("graph-ask-input").value = btn.dataset.q;
      runGraphAsk(btn.dataset.q);
    });
  });

  document.querySelectorAll("#analysis-period-group .seg").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#analysis-period-group .seg").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      if (state.analysisTicker) loadAnalysis(state.analysisTicker, b.dataset.period);
    });
  });

  ["toggle-sma20", "toggle-sma60", "toggle-bb", "toggle-sr", "toggle-rsi"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", () => {
      if (state.analysisData) renderAnalysisCharts(state.analysisData);
    });
  });

  // Dashboard market filter & sort
  document.querySelectorAll("#dash-market-filter .seg").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#dash-market-filter .seg").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.dashMarketFilter = b.dataset.market;
      renderDashboardTable();
    });
  });
  document.getElementById("dash-sort-select").addEventListener("change", (e) => {
    state.dashSort = e.target.value;
    renderDashboardTable();
  });

  // Stock investment note save
  document.getElementById("stock-note-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.analysisTicker) return;
    const tbRaw = document.getElementById("note-target-buy").value.trim();
    const tsRaw = document.getElementById("note-target-sell").value.trim();
    try {
      await apiFetch(`/api/stock/${encodeURIComponent(state.analysisTicker)}/note`, {
        method: "POST",
        body: JSON.stringify({
          target_buy: tbRaw ? Number(tbRaw) : null,
          target_sell: tsRaw ? Number(tsRaw) : null,
          memo: document.getElementById("note-memo").value,
        }),
      });
      toast("투자 메모가 저장되었습니다.");
      document.getElementById("note-updated-at").textContent = "방금 저장됨";
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Graph evidence type filter
  document.querySelectorAll("#graph-ev-filter .seg").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#graph-ev-filter .seg").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.graphEvFilter = b.dataset.ev;
      if (state.graphData) renderCytoscapeGraph(state.graphData);
    });
  });

  // Backtest compare & CSV export
  document.getElementById("btn-compare-strategies").addEventListener("click", handleCompareAllStrategies);
  document.getElementById("btn-export-csv").addEventListener("click", exportBacktestTradesCsv);

  // Settings quick presets & JSON config backup
  document.querySelectorAll(".preset-ticker").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const added = await apiFetch("/api/watchlist", {
          method: "POST",
          body: JSON.stringify({ ticker: btn.dataset.tk, name: btn.dataset.nm }),
        });
        toast(`추가 완료: ${added.name} (${added.ticker})`);
        await loadMetaAndWatchlist();
        renderSettings();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  document.getElementById("btn-export-config").addEventListener("click", async () => {
    try {
      const cfg = await apiFetch("/api/export/config");
      const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "stocklab_backup.json";
      a.click();
      URL.revokeObjectURL(a.href);
      toast("관심종목·메모 백업 파일을 다운로드했습니다.");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btn-run-ai-analysis").addEventListener("click", async () => {
    if (!state.analysisTicker) return;
    const btn = document.getElementById("btn-run-ai-analysis");
    btn.disabled = true;
    btn.textContent = "분석 중...";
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
      btn.textContent = "AI 분석 실행";
    }
  });

  renderBacktestParams();
  document.getElementById("bt-strategy").addEventListener("change", renderBacktestParams);
  document.getElementById("backtest-form").addEventListener("submit", handleBacktestSubmit);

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
      toast(`추가 완료: ${added.name}`);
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

  document.getElementById("btn-purge-db").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/db/purge", { method: "POST" });
      const p = res.purged;
      toast(`정리 완료 · 시세 ${p.deleted_prices}건 · 리포트 ${p.deleted_reports}건 삭제`);
      await loadMetaAndWatchlist();
      renderSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Alert webhook settings & test
  const readAlertPayload = () => ({
    enabled: document.getElementById("set-alert-enabled").checked,
    discord_webhook: document.getElementById("set-alert-discord").value.trim(),
    telegram_token: document.getElementById("set-alert-tg-token").value.trim(),
    telegram_chat_id: document.getElementById("set-alert-tg-chat").value.trim(),
    rsi_low: Number(document.getElementById("set-alert-rsi-low").value || 30),
    rsi_high: Number(document.getElementById("set-alert-rsi-high").value || 70),
  });

  document.getElementById("alert-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/settings/alerts", {
        method: "POST",
        body: JSON.stringify(readAlertPayload()),
      });
      document.getElementById("set-alert-discord").value = "";
      document.getElementById("set-alert-tg-token").value = "";
      toast("알림 설정을 저장했습니다.");
      await loadMetaAndWatchlist();
      renderSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btn-test-alert").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/settings/alerts/test", {
        method: "POST",
        body: JSON.stringify(readAlertPayload()),
      });
      toast(res.message, res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("btn-check-alerts").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/alerts/check", { method: "POST" });
      toast(`조건 점검 완료 · 감지 ${res.matched || 0}건 · 신규 발송 ${res.sent || 0}건`);
      await loadRecentAlerts();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  try {
    await loadMetaAndWatchlist();
    await loadDashboard();
  } catch (e) {
    toast(e.message, "err");
  }
});
