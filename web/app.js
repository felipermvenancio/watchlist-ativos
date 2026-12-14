/* CoreAssets — Radar (S&P 500, US ETFs & Crypto) + 3 Horizons + Search + Simulator */

const VIEW_MODE_STORAGE_KEY = "watchlist_view_mode";
const AUTH_EMAIL_STORAGE_KEY = "watchlist_user_email";
const AUTH_TOKEN_STORAGE_KEY = "watchlist_user_token";
const AUTH_USER_ID_STORAGE_KEY = "watchlist_user_id";
const API_FETCH_TIMEOUT_MS = 15000;
const API_ASSET_FALLBACK_MSG =
  "Unable to load this asset right now. Please try again.";
const API_FRIENDLY_ERROR_MSG =
  "Service temporarily unavailable. Please try again shortly.";
const API_ERROR_STATE_HTML =
  `<div class="error-state">${API_FRIENDLY_ERROR_MSG}</div>`;

function isTimeoutOrServerError(err, resp = null) {
  if (resp && resp.status >= 500) return true;
  if (!err) return false;
  return (
    err.name === "AbortError" ||
    err.isTimeout === true ||
    err.status >= 500 ||
    err.isServerError === true
  );
}

function getFriendlyErrorMessage(err, fallback = API_ASSET_FALLBACK_MSG) {
  if (typeof err === "string" && err.trim()) return err.trim();
  if (err && typeof err.friendlyMessage === "string" && err.friendlyMessage.trim()) {
    return err.friendlyMessage.trim();
  }
  if (err && (err.isTimeout || err.isNetworkError || err.isServerError)) {
    return API_FRIENDLY_ERROR_MSG;
  }
  return fallback;
}

function renderApiErrorState(containerEl, errOrMsg = API_FRIENDLY_ERROR_MSG) {
  if (!containerEl) return;
  containerEl.querySelectorAll(".spinner, .loading-spinner, .svc-spinner").forEach((sp) => sp.remove());
  const msg = getFriendlyErrorMessage(errOrMsg, API_FRIENDLY_ERROR_MSG);
  containerEl.innerHTML = `<div class="error-state">${escapeHtml(msg)}</div>`;
}

async function extractApiErrorMessage(resp, fallback = API_ASSET_FALLBACK_MSG) {
  if (!resp) return fallback;
  try {
    const payload = await resp.clone().json();
    const msg = payload?.message || payload?.error || payload?.detail;
    if (typeof msg === "string" && msg.trim()) {
      return msg.trim();
    }
  } catch {
    // Corpo não é JSON válido
  }
  return fallback;
}

function waitDelayWithSignal(ms, externalSignal) {
  return new Promise((resolve, reject) => {
    if (externalSignal && externalSignal.aborted) {
      const cErr = new Error("Request cancelled.");
      cErr.name = "AbortError";
      cErr.isCancelled = true;
      reject(cErr);
      return;
    }
    const timer = setTimeout(() => {
      if (externalSignal) externalSignal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      const cErr = new Error("Request cancelled.");
      cErr.name = "AbortError";
      cErr.isCancelled = true;
      reject(cErr);
    }
    if (externalSignal) {
      externalSignal.addEventListener("abort", onAbort, { once: true });
    }
  });
}

async function fetchWithTimeoutOnce(url, options = {}, timeoutMs = API_FETCH_TIMEOUT_MS) {
  const controller = new AbortController();
  const externalSignal = options && options.signal ? options.signal : null;
  let cancelledExternally = false;
  const onExternalAbort = () => {
    cancelledExternally = true;
    controller.abort();
  };
  if (externalSignal) {
    if (externalSignal.aborted) {
      cancelledExternally = true;
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timerId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { ...options, signal: controller.signal });
    if (resp.status >= 500) {
      const msg = await extractApiErrorMessage(resp, API_ASSET_FALLBACK_MSG);
      const serverErr = new Error(msg);
      serverErr.status = resp.status;
      serverErr.isServerError = true;
      serverErr.friendlyMessage = msg;
      serverErr.response = resp;
      throw serverErr;
    }
    return resp;
  } catch (err) {
    if (err && err.name === "AbortError") {
      if (cancelledExternally) {
        const cancelErr = new Error("Request cancelled.");
        cancelErr.name = "AbortError";
        cancelErr.isCancelled = true;
        throw cancelErr;
      }
      const timeoutErr = new Error("15s timeout exceeded.");
      timeoutErr.name = "AbortError";
      timeoutErr.isTimeout = true;
      throw timeoutErr;
    }
    if (err && !err.status && !err.isCancelled) {
      err.isNetworkError = true;
    }
    throw err;
  } finally {
    clearTimeout(timerId);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

async function fetchWithTimeout(url, options = {}, timeoutMs = API_FETCH_TIMEOUT_MS) {
  try {
    return await fetchWithTimeoutOnce(url, options, timeoutMs);
  } catch (err) {
    if (err && !err.isCancelled && (err.isTimeout || err.isNetworkError)) {
      await waitDelayWithSignal(2000, options && options.signal ? options.signal : null);
      return await fetchWithTimeoutOnce(url, options, timeoutMs);
    }
    throw err;
  }
}

// Remove qualquer resquício legado de watchlist em localStorage/sessionStorage (fonte da verdade é o servidor)
function purgeLegacyWatchlistStorage() {
  try {
    localStorage.removeItem("watchlist_ativos");
    localStorage.removeItem("myWatchlist");
    sessionStorage.removeItem("watchlist_ativos");
    sessionStorage.removeItem("myWatchlist");
  } catch {
    // Fallback silencioso
  }
}

function loadViewModeFromStorage() {
  try {
    const saved = localStorage.getItem(VIEW_MODE_STORAGE_KEY);
    return saved === "beginner" ? "beginner" : "advanced";
  } catch {
    return "advanced";
  }
}

const state = {
  markets: {
    US: null,
    CRYPTO: null,
    US_ETFS: null,
  },
  liveAnalysis: null,
  globalCache: {}, // Cache of on-demand assets outside the Top 50 (e.g. PLTR, AMD)
  watchlist: [], // Single source of truth: authenticated account (/api/watchlist)
  watchlistData: {}, // Real-time cache for the Watchlist tab
  watchlistLoading: false,
  viewMode: loadViewModeFromStorage(), // "advanced" (default) | "beginner"
  acItems: [],
  acActiveIndex: -1,
  activeMarket: "US", // "US" | "CRYPTO" | "US_ETFS" — strict market isolation
  activeTab: "curto_prazo", // "curto_prazo" | "medio_prazo" | "longo_prazo" | "watchlist" | "exit_radar" | "simulator" | "alerts"
  lastAssetTab: "curto_prazo",
  searchHorizon: "curto_prazo",
  publicConfig: {
    support_email: "support@coreassets.com",
    alerts_from_email: "alerts@coreassets.com",
    smtp_configured: false,
  },
  alertPrefs: {
    notification_email: "",
    email_alerts_enabled: true,
  },
  userAlerts: [],
  portalNotifications: [],
  unreadNotificationsCount: 0,
};

const API_ORIGIN =
  typeof window !== "undefined" &&
  window.location &&
  window.location.origin &&
  window.location.origin !== "null"
    ? window.location.origin
    : "";

const RADAR_US_URL = `${API_ORIGIN}/data/radar_us.json`;
const RADAR_CRYPTO_URL = `${API_ORIGIN}/data/radar_crypto.json`;
const RADAR_US_ETFS_URL = `${API_ORIGIN}/data/radar_us_etfs.json`;
const API_ANALYZE_BASE = `${API_ORIGIN}/api/analyze`;
const API_SIMULATE_BASE = `${API_ORIGIN}/api/simulate`;
const API_MARKET_TICKER_URL = `${API_ORIGIN}/api/market-ticker`;
const API_REGISTER_URL = `${API_ORIGIN}/api/register`;
const API_LOGIN_URL = `${API_ORIGIN}/api/login`;
const API_WATCHLIST_URL = `${API_ORIGIN}/api/watchlist`;
const API_PUBLIC_CONFIG_URL = `${API_ORIGIN}/api/config/public`;
const API_ALERTS_URL = `${API_ORIGIN}/api/alerts`;
const API_ALERTS_PREFS_URL = `${API_ORIGIN}/api/alerts/preferences`;
const API_NOTIFICATIONS_URL = `${API_ORIGIN}/api/notifications`;
const API_NOTIFICATIONS_READ_URL = `${API_ORIGIN}/api/notifications/read`;

const MARKET_CONFIG = {
  US: {
    btnId: "toggle-us",
    file: "data/radar_us.json",
    title: "Global Market (S&P 500)",
    shortLabel: "US / S&P 500 (USD)",
    badgePrefix: "S&P 500 (USD)",
    kicker: "TOP 10 · S&P 500 (USD)",
    currency: "USD",
    currSym: "$",
    volKey: "avg_daily_volume_usd",
    kpiDiscoveryLabel: "Auto Discovery (S&P 500)",
    sentKey: "Stock EUA",
    sentLabel: "US Stock Sentiment",
    usdFoot: "S&P 500 stocks are priced strictly in US dollars (USD).",
    currencyFoot: "Multiples and prices in USD",
    isolationLabel: "Top 10 US (USD)",
  },
  CRYPTO: {
    btnId: "filter-cripto",
    file: "data/radar_crypto.json",
    title: "Crypto Market (USD)",
    shortLabel: "Crypto Market (USD)",
    badgePrefix: "CRYPTO MARKET (USD)",
    kicker: "CRYPTO · USD",
    currency: "USD",
    currSym: "$",
    volKey: "avg_daily_volume_usd",
    kpiDiscoveryLabel: "Crypto Market (USD)",
    sentKey: "Stock EUA",
    sentLabel: "Global Sentiment",
    usdFoot: "Crypto pairs (BTC-USD, ETH-USD, SOL-USD) priced strictly in US dollars (USD).",
    currencyFoot: "Prices and zones in USD",
    isolationLabel: "Crypto Market (USD)",
  },
  US_ETFS: {
    btnId: "filter-us-etfs",
    file: "data/radar_us_etfs.json",
    title: "US ETFs",
    shortLabel: "US ETFs (USD)",
    badgePrefix: "US ETFs (USD)",
    kicker: "NYSE/NASDAQ · USD",
    currency: "USD",
    currSym: "$",
    volKey: "avg_daily_volume_usd",
    kpiDiscoveryLabel: "US ETFs",
    sentKey: "Stock EUA",
    sentLabel: "Global Sentiment",
    usdFoot: "US ETFs (SPY, VOO, QQQ) traded in New York in US dollars (USD).",
    currencyFoot: "Global exposure in USD",
    isolationLabel: "US ETFs (USD)",
  },
};

function getMarketCfg(marketCode) {
  return MARKET_CONFIG[marketCode] || MARKET_CONFIG.US;
}

const HORIZON_META = {
  curto_prazo: {
    badge: "SHORT TERM · TOP 10",
    title: "Top 10 — Short Term",
    shortLabel: "Short",
  },
  medio_prazo: {
    badge: "MEDIUM TERM · TOP 10",
    title: "Top 10 — Medium Term",
    shortLabel: "Medium",
  },
  longo_prazo: {
    badge: "LONG TERM · TOP 10",
    title: "Top 10 — Long Term",
    shortLabel: "Long",
  },
};

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtNumber(val, digits = 2, suffix = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return `${Number(val).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}${suffix}`;
}

const USD_FORMATTER = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function fmtMoney(val, currency = "USD") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return USD_FORMATTER.format(Number(val));
}

function parseCurrencyInput(rawValue, fallback = 0) {
  if (rawValue === null || rawValue === undefined) return fallback;
  let str = String(rawValue).trim();
  if (!str) return fallback;
  // Strip currency symbols and spaces
  str = str.replace(/[^\d.,-]/g, "");
  if (!str) return fallback;
  // en-US: commas are thousands separators
  str = str.replaceAll(",", "");
  const num = Number(str);
  return Number.isFinite(num) ? num : fallback;
}

function formatCurrencyInputEl(el, currency = "USD") {
  if (!el) return;
  const val = parseCurrencyInput(el.value, 0);
  el.value = fmtMoney(Math.max(0, val), currency);
}

function fmtCompactMoney(val, currency = "USD") {
  if (!val || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  const prefix = "$";
  if (n >= 1e12) return `${prefix}${(n / 1e12).toFixed(2)}T`;
  if (n >= 1e9) return `${prefix}${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `${prefix}${(n / 1e6).toFixed(1)}M`;
  return fmtMoney(n, currency);
}

function fmtSignedPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const num = Number(val);
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}%`;
}

function fmtDateTime(isoStr) {
  if (!isoStr) return "—";
  try {
    return new Date(isoStr).toLocaleString("en-US", {
      dateStyle: "short",
      timeStyle: "medium",
    });
  } catch {
    return isoStr;
  }
}

function scoreColor(score) {
  if (score > 80) return "#34d399";
  if (score >= 65) return "#38bdf8";
  if (score >= 45) return "#fbbf24";
  return "#f87171";
}

const CRYPTO_MEDIO_TOOLTIP = "Crypto operates on Short and Long term horizons";

function getConfidenceInfo(data, horizonKey = null) {
  if (!data || typeof data !== "object") return { level: null, coverage: null };
  const hData = horizonKey ? data.risk?.horizons?.[horizonKey] : null;
  const level =
    data.confidence_level ??
    data.risk?.confidence_level ??
    hData?.confidence_level ??
    null;
  const rawCov =
    data.data_coverage_pct ??
    data.risk?.data_coverage_pct ??
    hData?.data_coverage_pct ??
    null;
  const coverage =
    rawCov !== null && rawCov !== undefined && !Number.isNaN(Number(rawCov))
      ? Math.round(Number(rawCov))
      : null;
  return { level, coverage };
}

function renderConfidenceBadge(data, horizonKey = null) {
  const { level, coverage } = getConfidenceInfo(data, horizonKey);
  if (!level && coverage === null) return "";
  const parts = [];
  if (level) parts.push(`Confidence: ${level}`);
  if (coverage !== null) parts.push(`${coverage}% data`);
  const levelStr = String(level || "").toLowerCase();
  const toneCls =
    levelStr.includes("alta") || levelStr.includes("high") || (coverage !== null && coverage >= 80)
      ? "conf-high"
      : levelStr.includes("baixa") || levelStr.includes("low") || (coverage !== null && coverage < 55)
        ? "conf-low"
        : "conf-med";
  return `<span class="confidence-pill ${toneCls}" title="Confidence level and data coverage">${escapeHtml(parts.join(" · "))}</span>`;
}

function renderEngineScoresBlock(data) {
  if (!data || typeof data !== "object") return "";
  const opp = data.opportunity_score ?? data.risk?.opportunity_score ?? null;
  const boom = data.boom_potential_score ?? data.risk?.boom_potential_score ?? null;
  const sec = data.security_score ?? data.risk?.security_score ?? null;
  const { level, coverage } = getConfidenceInfo(data);

  const hasAny = [opp, boom, sec, level, coverage].some((v) => v !== null && v !== undefined && v !== "");
  if (!hasAny) return "";

  const fmtScoreVal = (v) =>
    v !== null && v !== undefined && !Number.isNaN(Number(v)) ? `${Math.round(Number(v))}/100` : "—";
  const fmtScoreColor = (v) =>
    v !== null && v !== undefined && !Number.isNaN(Number(v)) ? scoreColor(Number(v)) : "var(--text-muted)";

  return `
    <div class="engine-scores-card" aria-label="Quantitative Engine Indicators">
      <div class="engine-scores-head">
        <span class="engine-scores-title">Engine Indicators</span>
        ${
          coverage !== null
            ? `<span class="coverage-chip">Data coverage: <strong>${coverage}%</strong></span>`
            : ""
        }
      </div>
      <div class="engine-scores-grid">
        <div class="engine-kpi">
          <span>Opportunity</span>
          <strong style="color:${fmtScoreColor(opp)};">${fmtScoreVal(opp)}</strong>
        </div>
        <div class="engine-kpi">
          <span>Boom Potential</span>
          <strong style="color:${fmtScoreColor(boom)};">${fmtScoreVal(boom)}</strong>
        </div>
        <div class="engine-kpi">
          <span>Safety</span>
          <strong style="color:${fmtScoreColor(sec)};">${fmtScoreVal(sec)}</strong>
        </div>
        <div class="engine-kpi">
          <span>Confidence</span>
          <strong class="engine-conf-val">${level ? escapeHtml(String(level)) : "—"}</strong>
        </div>
      </div>
    </div>`;
}

function normalizePillars(data, horizonKey = null) {
  if (!data || typeof data !== "object") return [];
  const raw =
    (horizonKey && data.risk?.horizons?.[horizonKey]?.pillars) ||
    data.pillars ||
    data.risk?.pillars ||
    data.quant?.pillars ||
    null;
  if (!raw) return [];

  const list = Array.isArray(raw)
    ? raw.map((item, idx) => ({ key: item?.id || item?.key || `p${idx}`, ...(item || {}) }))
    : typeof raw === "object"
      ? Object.entries(raw).map(([key, item]) => ({ key, ...(typeof item === "object" && item ? item : { score: item }) }))
      : [];

  return list
    .map((p) => {
      const rawScore = Number(p.score ?? p.nota ?? p.value ?? 0);
      const score = Number.isFinite(rawScore) ? Math.max(0, Math.min(100, Math.round(rawScore))) : 0;
      const rawWeight = p.weight_pct ?? p.weight ?? p.peso ?? null;
      let weightLabel = "";
      if (rawWeight !== null && rawWeight !== undefined && !Number.isNaN(Number(rawWeight))) {
        const wNum = Number(rawWeight);
        const pct = wNum > 0 && wNum <= 1 ? Math.round(wNum * 100) : Math.round(wNum);
        weightLabel = `Weight ${pct}%`;
      }
      const name = p.label || p.name || p.title || String(p.key || "").replaceAll("_", " ");
      const summary = p.summary || p.resumo || p.description || "";
      return { name, score, weightLabel, summary };
    })
    .slice(0, 5);
}

function renderPillarsBlock(data, horizonKey = null) {
  const pillars = normalizePillars(data, horizonKey);
  if (!pillars.length) return "";
  const rows = pillars
    .map((p) => {
      const col = scoreColor(p.score);
      const subParts = [p.weightLabel, p.summary].filter(Boolean).join(" · ");
      return `
        <div class="pillar-row">
          <div class="pillar-row-top">
            <span class="pillar-name">${escapeHtml(p.name)}</span>
            <span class="pillar-score" style="color:${col};">${p.score}/100</span>
          </div>
          <div class="pillar-track" role="progressbar" aria-valuenow="${p.score}" aria-valuemin="0" aria-valuemax="100">
            <div class="pillar-fill" style="width:${p.score}%; background:${col};"></div>
          </div>
          ${subParts ? `<div class="pillar-sub">${escapeHtml(subParts)}</div>` : ""}
        </div>`;
    })
    .join("");

  return `
    <div class="pillars-card" aria-label="The 5 Quantitative Pillars">
      <div class="pillars-head">
        <span class="pillars-title">5 Evaluation Pillars</span>
        <span class="muted" style="font-size:0.7rem;">Scale 0–100</span>
      </div>
      <div class="pillars-list">${rows}</div>
    </div>`;
}

function getFallbackCacheMessage(data) {
  if (!data || typeof data !== "object") return "";
  const isFallback = Boolean(
    data.from_fallback_cache ||
      data.is_fallback ||
      data.fallback_cache ||
      data.cache_fallback ||
      data.stale_cache ||
      data.cache_warning ||
      data.fallback_warning
  );
  if (!isFallback) return "";
  return (
    data.cache_warning ||
    data.fallback_warning ||
    data.warning_message ||
    data.warning ||
    "Showing fallback cached data while external providers refresh."
  );
}

function renderFallbackCacheBanner(data) {
  const msg = getFallbackCacheMessage(data);
  if (!msg) return "";
  return `<div class="fallback-cache-banner" role="status"><span class="fallback-cache-tag">CACHE FALLBACK</span><span>${escapeHtml(msg)}</span></div>`;
}

function renderMemoriaTransparenteBlock(data, horizonKey = null) {
  if (!data || typeof data !== "object") return "";
  const mem =
    data.memoria_transparente ||
    data.risk?.memoria_transparente ||
    (horizonKey ? data.risk?.horizons?.[horizonKey] : null) ||
    null;
  if (!mem) return "";
  const aFavor = Array.isArray(mem.a_favor) ? mem.a_favor : [];
  const riscos = Array.isArray(mem.riscos_premissas) ? mem.riscos_premissas : [];
  if (!aFavor.length && !riscos.length) return "";

  return `
    <section class="memoria-transparente-card" aria-label="Transparent Memory — SEC Compliance">
      <div class="memoria-head">
        <span class="memoria-title">Transparent Memory</span>
        <span class="memoria-badge">SEC</span>
      </div>
      <div class="parecer-cols memoria-cols">
        <div class="parecer-box parecer-pro">
          <h4>Strengths</h4>
          <ul>${aFavor.length ? aFavor.map((x) => `<li>${escapeHtml(x)}</li>`).join("") : '<li class="muted">No highlighted strengths.</li>'}</ul>
        </div>
        <div class="parecer-box parecer-risk">
          <h4>Risks and Assumptions</h4>
          <ul>${riscos.length ? riscos.map((x) => `<li>${escapeHtml(x)}</li>`).join("") : '<li class="muted">No additional risks listed.</li>'}</ul>
        </div>
      </div>
    </section>`;
}

const _refreshTimers = { radar: null, modal: null };

function clearRefreshCountdown(slotKey) {
  if (_refreshTimers[slotKey]) {
    clearInterval(_refreshTimers[slotKey]);
    _refreshTimers[slotKey] = null;
  }
}

function fmtCountdownSeconds(totalSec) {
  const sec = Math.max(0, Math.floor(totalSec));
  const hrs = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  const rem = sec % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hrs > 0 ? `${pad(hrs)}:${pad(mins)}:${pad(rem)}` : `${pad(mins)}:${pad(rem)}`;
}

function startRefreshCountdown(elId, meta, isCrypto, slotKey) {
  clearRefreshCountdown(slotKey);
  const el = document.getElementById(elId);
  if (!el) return;
  if (!meta || typeof meta !== "object") {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }

  const is247 = Boolean(
    isCrypto ||
      meta.is_24_7 ||
      String(meta.cycle || "").includes("24/7") ||
      String(meta.market || "").toUpperCase() === "CRYPTO"
  );
  const isClosed =
    !is247 &&
    (meta.market_open === false || meta.is_market_open === false || meta.is_open === false);

  if (isClosed) {
    const statusTxt =
      meta.status_label ||
      meta.friendly_status ||
      meta.status_text ||
      meta.market_status ||
      meta.message ||
      "Outside trading hours";
    el.className = "refresh-status-badge is-closed";
    el.textContent = statusTxt;
    return;
  }

  let targetMs = null;
  if (meta.next_refresh_at) {
    const parsed = Date.parse(meta.next_refresh_at);
    if (!Number.isNaN(parsed)) targetMs = parsed;
  }
  if (targetMs === null) {
    const remSec = meta.seconds_to_next_refresh ?? meta.remaining_seconds ?? meta.ttl_seconds ?? null;
    if (remSec !== null && remSec !== undefined && !Number.isNaN(Number(remSec))) {
      targetMs = Date.now() + Math.max(0, Number(remSec)) * 1000;
    }
  }

  if (targetMs === null) {
    const fallbackLabel = is247
      ? "24/7 cycle active"
      : meta.status_label || meta.friendly_status || "Market open";
    el.className = `refresh-status-badge ${is247 ? "is-crypto" : "is-live"}`;
    el.textContent = fallbackLabel;
    return;
  }

  const prefix = is247 ? "24/7 cycle · Next update in " : "Next update in ";
  const renderTick = () => {
    const targetEl = document.getElementById(elId);
    if (!targetEl) {
      clearRefreshCountdown(slotKey);
      return;
    }
    const diffSec = Math.max(0, Math.ceil((targetMs - Date.now()) / 1000));
    targetEl.className = `refresh-status-badge ${is247 ? "is-crypto" : "is-live"}`;
    if (diffSec <= 0) {
      targetEl.textContent = is247 ? "24/7 cycle · Update available" : "Update available";
      clearRefreshCountdown(slotKey);
      return;
    }
    targetEl.textContent = `${prefix}${fmtCountdownSeconds(diffSec)}`;
  };

  renderTick();
  _refreshTimers[slotKey] = setInterval(renderTick, 1000);
}

function getActiveRadar() {
  return state.markets[state.activeMarket];
}

function showNotice(html) {
  const el = document.getElementById("load-notice");
  if (!html) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.innerHTML = html;
  el.classList.remove("hidden");
}

function updateMarketButtons() {
  const active = state.activeMarket;
  const cfg = getMarketCfg(active);

  Object.entries(MARKET_CONFIG).forEach(([mktKey, mktCfg]) => {
    const btn = document.getElementById(mktCfg.btnId);
    if (!btn) return;
    const isSelected = active === mktKey;
    btn.classList.toggle("active", isSelected);
    btn.setAttribute("aria-selected", String(isSelected));
  });

  const kickerCurto = document.getElementById("kicker-curto");
  const kickerMedio = document.getElementById("kicker-medio");
  const kickerLongo = document.getElementById("kicker-longo");
  if (kickerCurto) kickerCurto.textContent = cfg.kicker;
  if (kickerMedio) kickerMedio.textContent = cfg.kicker;
  if (kickerLongo) kickerLongo.textContent = cfg.kicker;

  const subCurto = document.getElementById("tab-sub-curto");
  const subMedio = document.getElementById("tab-sub-medio");
  const subLongo = document.getElementById("tab-sub-longo");
  if (active === "CRYPTO") {
    if (subCurto) subCurto.textContent = "Price Action · EMAs 9/21 · RSI · Flow";
    if (subMedio) subMedio.textContent = "Disabled for Crypto";
    if (subLongo) subLongo.textContent = "Tokenomics · Market Cap · ATH Cycle";
  } else {
    if (subCurto) subCurto.textContent = "80% RSI · News · Volatility";
    if (subMedio) subMedio.textContent = "80% SMA 50/200 · Smart Money";
    if (subLongo) {
      subLongo.textContent =
        active === "US_ETFS"
          ? "Technical Path (SMA 50/200 · DD) / Fund."
          : "80% P/E · P/B · ROE · DY";
    }
  }

  const simAmtLbl = document.getElementById("sim-amount-label");
  const simMonLbl = document.getElementById("sim-monthly-label");
  if (simAmtLbl) simAmtLbl.textContent = `Initial Investment (${cfg.currSym})`;
  if (simMonLbl) simMonLbl.textContent = `Optional Monthly Contribution (${cfg.currSym})`;

  const cryptoWarnEl = document.getElementById("crypto-global-warning");
  if (cryptoWarnEl) {
    cryptoWarnEl.classList.toggle("hidden", active !== "CRYPTO");
  }
}

/* ================= COMPACT / ADVANCED VIEW & WATCHLIST ================= */
function applyViewMode(rootEl = document) {
  const isBeginner = state.viewMode === "beginner";
  document.body.classList.toggle("mode-beginner", isBeginner);

  const toggleBtn = document.getElementById("btn-view-mode");
  const labelEl = document.getElementById("view-mode-label");
  if (toggleBtn) {
    toggleBtn.classList.toggle("is-beginner", isBeginner);
    toggleBtn.setAttribute("aria-pressed", String(isBeginner));
  }
  if (labelEl) {
    labelEl.textContent = isBeginner ? "View: Compact" : "View: Advanced";
  }

  // Aplica display: none explicitamente via JS nos blocos técnicos/fórmulas em Modo Iniciante
  const scope = rootEl && typeof rootEl.querySelectorAll === "function" ? rootEl : document;
  scope
    .querySelectorAll(".breakdown-box, .mini-metrics, .tactical-grid, .parecer-cols, .links-strip, .advanced-only")
    .forEach((el) => {
      el.style.display = isBeginner ? "none" : "";
    });
}

function toggleViewMode() {
  state.viewMode = state.viewMode === "beginner" ? "advanced" : "beginner";
  try {
    localStorage.setItem(VIEW_MODE_STORAGE_KEY, state.viewMode);
  } catch {
    // ignore
  }
  applyViewMode(document);
}

function normalizeWatchlistTicker(ticker) {
  return String(ticker || "").trim().toUpperCase();
}

function isInWatchlist(ticker) {
  const norm = normalizeWatchlistTicker(ticker);
  return state.watchlist.includes(norm);
}

function updateWatchlistCountBadge() {
  const countStr = String(state.watchlist.length);
  const pill = document.getElementById("watchlist-count");
  if (pill) pill.textContent = countStr;
  const navPill = document.getElementById("nav-watchlist-count");
  if (navPill) navPill.textContent = countStr;
}

function renderStarButton(ticker) {
  const norm = normalizeWatchlistTicker(ticker);
  const starred = isInWatchlist(norm);
  return `<button class="star-btn ${starred ? "is-starred" : ""}" data-star-ticker="${escapeHtml(norm)}" type="button" aria-pressed="${starred}" title="${starred ? "Remove from Watchlist" : "Save to Watchlist"}">${starred ? "★" : "☆"}</button>`;
}

function syncAllStarButtons() {
  document.querySelectorAll(".star-btn[data-star-ticker]").forEach((btn) => {
    const t = normalizeWatchlistTicker(btn.dataset.starTicker);
    const starred = isInWatchlist(t);
    btn.classList.toggle("is-starred", starred);
    btn.setAttribute("aria-pressed", String(starred));
    btn.title = starred ? "Remove from Watchlist" : "Save to Watchlist";
    btn.textContent = starred ? "★" : "☆";
  });
  updateWatchlistCountBadge();
}

async function toggleWatchlist(ticker) {
  const userEmail = getSavedUserEmail();
  if (!userEmail) {
    openAuthModal("login");
    showAuthFeedback(
      "🔒 Sign in or sign up to save assets to your Watchlist and receive VIP alerts.",
      "error"
    );
    return;
  }

  const norm = normalizeWatchlistTicker(ticker);
  if (!norm) return;

  try {
    const userId = getSavedUserId();
    const resp = await fetchWithTimeout(API_WATCHLIST_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: userEmail, user_id: userId, ticker: norm, action: "toggle" }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.status !== "ok") {
      if (resp.status === 401) {
        logoutUserSession();
        openAuthModal("login");
        showAuthFeedback(
          data.message || "Session expired. Please sign in again.",
          "error"
        );
      }
      return;
    }

    if (getSavedUserEmail() !== userEmail) return;

    if (data.user_id) {
      saveUserSession(userEmail, "", data.user_id);
    }

    const updatedList = Array.isArray(data.tickers)
      ? [...new Set(data.tickers.map((t) => normalizeWatchlistTicker(t)).filter(Boolean))]
      : [];
    state.watchlist = updatedList;
    if (!data.saved) {
      delete state.watchlistData[norm];
    }
    syncAllStarButtons();

    if (state.activeTab === "watchlist") {
      await renderWatchlist(false);
    }
  } catch (err) {
    console.warn("Failed to sync Watchlist with backend:", err);
  }
}

const toggleWatchlistTicker = toggleWatchlist;
window.toggleWatchlist = toggleWatchlist;

function wireStarButtons(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll(".star-btn[data-star-ticker]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      toggleWatchlistTicker(btn.dataset.starTicker);
    });
  });
}

function wireTacticalOpenButtons(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll(".btn-open-tactical").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ticker = btn.dataset.ticker;
      if (!ticker) return;
      const searchInput = document.getElementById("ondemand-search-input");
      if (searchInput) searchInput.value = ticker;
      runOnDemandSearch(ticker);
      document.getElementById("ondemand-result-section")?.scrollIntoView({ behavior: "smooth" });
    });
  });
}

function isCryptoAsset(dataOrTicker, market = "") {
  if (dataOrTicker && typeof dataOrTicker === "object") {
    const t = String(dataOrTicker.ticker || "").trim().toUpperCase();
    const m = String(dataOrTicker.market || market || "").trim().toUpperCase();
    return t.endsWith("-USD") || m === "CRYPTO" || dataOrTicker.is_crypto === true;
  }
  const t = String(dataOrTicker || "").trim().toUpperCase();
  const m = String(market || "").trim().toUpperCase();
  return t.endsWith("-USD") || m === "CRYPTO";
}

function syncDashboardMediumTermUI(isCryptoMarket) {
  const tabMedio = document.getElementById("tab-btn-medio");
  if (tabMedio) {
    tabMedio.style.display = "flex";
    tabMedio.classList.remove("hidden");
    tabMedio.disabled = Boolean(isCryptoMarket);
    tabMedio.classList.toggle("is-disabled-crypto", Boolean(isCryptoMarket));
    tabMedio.setAttribute("aria-disabled", String(Boolean(isCryptoMarket)));
    if (isCryptoMarket) {
      tabMedio.title = CRYPTO_MEDIO_TOOLTIP;
      tabMedio.setAttribute("data-tooltip", CRYPTO_MEDIO_TOOLTIP);
    } else {
      tabMedio.removeAttribute("title");
      tabMedio.removeAttribute("data-tooltip");
    }
  }
  const kpiMedio = document.getElementById("kpi-card-medio");
  if (kpiMedio) {
    kpiMedio.style.display = isCryptoMarket ? "none" : "flex";
    kpiMedio.classList.toggle("hidden", isCryptoMarket);
  }
  if (isCryptoMarket && state.activeTab === "medio_prazo") {
    state.activeTab = "curto_prazo";
  }
}

/**
 * Fonte única de verdade no frontend: quando `/api/analyze/{ticker}` retorna os scores
 * oficiais (Modal ou Busca ao Vivo), sincroniza imediatamente o ativo correspondente
 * em `state.markets[*].assets` para que os cards da listagem exibam EXATAMENTE a mesma
 * nota da análise detalhada.
 */
const CRYPTO_SOURCES_GUIDANCE_UI =
  "For crypto assets, cross-check on-chain data, derivatives, TVL, and institutional research on these dedicated platforms rather than traditional equity tools.";

const CRYPTO_RESEARCH_CATEGORIES_UI = [
  {
    id: "onchain",
    title: "On-Chain Behavior (Cycles & Flow)",
    horizon: "both",
    tools: [
      { label: "Glassnode", url: "https://studio.glassnode.com/" },
      { label: "CryptoQuant", url: "https://cryptoquant.com/" },
      { label: "Dune Analytics", url: "https://dune.com/" },
      { label: "Arkham Intelligence", url: "https://platform.arkhamintelligence.com/" },
      { label: "Nansen", url: "https://www.nansen.ai/" },
    ],
  },
  {
    id: "derivatives",
    title: "Leverage & Derivatives (Short Term)",
    horizon: "curto_prazo",
    tools: [{ label: "CoinGlass", url: "https://www.coinglass.com/" }],
  },
  {
    id: "defi",
    title: "Fundamentals & TVL (DeFi)",
    horizon: "longo_prazo",
    tools: [
      { label: "DeFiLlama", url: "https://defillama.com/" },
      { label: "Token Terminal", url: "https://tokenterminal.com/" },
    ],
  },
  {
    id: "macro_inst",
    title: "Macro & Institutional",
    horizon: "longo_prazo",
    tools: [
      { label: "Messari", url: "https://messari.io/" },
      { label: "The Block Research", url: "https://www.theblock.co/research" },
      { label: "Delphi Digital", url: "https://members.delphidigital.io/" },
    ],
  },
];

function getCryptoOndeAcompanharLinks(assetOrData) {
  const bundle =
    assetOrData?.crypto_research_links ||
    assetOrData?.risk?.crypto_research_links ||
    null;
  if (bundle && Array.isArray(bundle.categories) && bundle.categories.length) {
    return {
      guidance: bundle.guidance || CRYPTO_SOURCES_GUIDANCE_UI,
      categories: bundle.categories,
      longo_prazo: Array.isArray(bundle.longo_prazo)
        ? bundle.longo_prazo
        : bundle.categories.filter((c) => c.horizon === "longo_prazo" || c.horizon === "both").flatMap((c) => c.tools || []),
      curto_prazo: Array.isArray(bundle.curto_prazo)
        ? bundle.curto_prazo
        : bundle.categories.filter((c) => c.horizon === "curto_prazo" || c.horizon === "both").flatMap((c) => c.tools || []),
    };
  }
  return {
    guidance: CRYPTO_SOURCES_GUIDANCE_UI,
    categories: CRYPTO_RESEARCH_CATEGORIES_UI,
    longo_prazo: CRYPTO_RESEARCH_CATEGORIES_UI.filter((c) => c.horizon === "longo_prazo" || c.horizon === "both").flatMap(
      (c) => c.tools
    ),
    curto_prazo: CRYPTO_RESEARCH_CATEGORIES_UI.filter((c) => c.horizon === "curto_prazo" || c.horizon === "both").flatMap(
      (c) => c.tools
    ),
  };
}

function syncAssetScoresAcrossViews(livePayload) {
  if (!livePayload || livePayload.status !== "ok" || !livePayload.ticker) return;
  const targetTicker = String(livePayload.ticker).trim().toUpperCase();
  const liveScores = livePayload.scores || livePayload.risk?.scores_summary;
  if (!liveScores) return;

  let touchedActiveMarket = false;
  Object.entries(state.markets).forEach(([mktKey, radar]) => {
    const assets = radar?.assets;
    if (!Array.isArray(assets)) return;
    assets.forEach((asset) => {
      if (String(asset?.ticker || "").trim().toUpperCase() !== targetTicker) return;
      if (mktKey === state.activeMarket) touchedActiveMarket = true;

      asset.scores = { ...(asset.scores || {}), ...liveScores };
      [
        "opportunity_score",
        "boom_potential_score",
        "security_score",
        "confidence_level",
        "data_coverage_pct",
        "pillars",
        "memoria_transparente",
        "refresh_metadata",
      ].forEach((field) => {
        if (livePayload[field] !== undefined) {
          asset[field] = livePayload[field];
        }
      });
      if (livePayload.score_venda !== undefined) {
        asset.score_venda = livePayload.score_venda;
      }
      if (livePayload.contextual_verdicts) {
        asset.contextual_verdicts = livePayload.contextual_verdicts;
      }
      if (livePayload.crypto_research_links) {
        asset.crypto_research_links = livePayload.crypto_research_links;
      }
      if (livePayload.risk) {
        const mergedHorizons = { ...(asset.risk?.horizons || {}), ...(livePayload.risk.horizons || {}) };
        ["curto_prazo", "medio_prazo", "longo_prazo"].forEach((hk) => {
          if (mergedHorizons[hk] && liveScores[hk] !== undefined && liveScores[hk] !== null) {
            mergedHorizons[hk] = { ...mergedHorizons[hk], score: liveScores[hk] };
          }
        });
        asset.risk = {
          ...(asset.risk || {}),
          ...livePayload.risk,
          horizons: mergedHorizons,
          scores_summary: { ...(asset.risk?.scores_summary || {}), ...liveScores },
        };
      }
      if (livePayload.quant?.price) {
        asset.quant = asset.quant || {};
        asset.quant.price = { ...(asset.quant.price || {}), ...livePayload.quant.price };
      }
      if (livePayload.quant?.indicators) {
        asset.quant = asset.quant || {};
        asset.quant.indicators = { ...(asset.quant.indicators || {}), ...livePayload.quant.indicators };
      }
    });
  });

  if (state.watchlistData && state.watchlistData[targetTicker]) {
    state.watchlistData[targetTicker] = livePayload;
  }

  if (touchedActiveMarket) {
    if (["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)) {
      renderActiveHorizonTop10(state.activeTab);
    } else if (state.activeTab === "exit_radar") {
      renderExitRadarTop10();
    }
  }
}

function syncTopNavActive() {
  let navKey = "ativos";
  if (state.activeTab === "watchlist") navKey = "watchlist";
  else if (state.activeTab === "alerts") navKey = "alerts";
  else if (state.activeTab === "simulator") navKey = "simulator";

  document.querySelectorAll(".top-nav-link[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.nav === navKey);
  });
}

function applyTabVisibility() {
  const isCryptoMarket = state.activeMarket === "CRYPTO";
  syncDashboardMediumTermUI(isCryptoMarket);
  const isHorizon = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab);
  if (isHorizon || state.activeTab === "exit_radar") {
    state.lastAssetTab = state.activeTab;
  }

  document.querySelectorAll(".horizon-tab, .aux-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === state.activeTab);
  });
  syncTopNavActive();

  document.getElementById("section-horizon")?.classList.toggle("hidden", !isHorizon);
  document.getElementById("section-watchlist")?.classList.toggle("hidden", state.activeTab !== "watchlist");
  document.getElementById("section-exit")?.classList.toggle("hidden", state.activeTab !== "exit_radar");
  document.getElementById("section-simulator")?.classList.toggle("hidden", state.activeTab !== "simulator");
  document.getElementById("section-alerts")?.classList.toggle("hidden", state.activeTab !== "alerts");

  if (isHorizon) {
    renderActiveHorizonTop10(state.activeTab);
  } else if (state.activeTab === "exit_radar") {
    renderExitRadarTop10();
  } else if (state.activeTab === "watchlist") {
    loadAndRenderWatchlist(false);
  } else if (state.activeTab === "alerts") {
    loadAlertsAndNotifications(false);
  }
  applyViewMode(document);
}

function renderActiveMarket() {
  updateMarketButtons();
  const isCryptoMarket = state.activeMarket === "CRYPTO";
  syncDashboardMediumTermUI(isCryptoMarket);
  const cfg = getMarketCfg(state.activeMarket);
  const radar = getActiveRadar();

  if (!radar) {
    showNotice(
      `Data for <strong>${escapeHtml(cfg.title)}</strong> is temporarily unavailable. Please refresh shortly.`
    );
    const grid = document.getElementById("horizon-top10-grid");
    if (grid) {
      grid.innerHTML = `<div class="card muted">${API_FRIENDLY_ERROR_MSG}</div>`;
    }
    return;
  }

  showNotice("");
  renderHero(radar);
  populateSimulatorSelect(radar);
  applyTabVisibility();
}

function renderHero(radar) {
  const mkt = radar.market || state.activeMarket;
  const cfg = getMarketCfg(mkt);
  const summary = radar.summary || {};
  const counts = summary.horizon_status_counts || {};
  const avgs = summary.avg_scores || {};
  const disc = radar.discovery || {};

  const titleEl = document.getElementById("watchlist-title");
  if (titleEl) titleEl.textContent = "CoreAssets";
  const lastUpdEl = document.getElementById("last-updated");
  if (lastUpdEl) {
    lastUpdEl.innerHTML =
      `Active market: <strong>${escapeHtml(cfg.shortLabel)}</strong> · ` +
      `Updated: <strong>${escapeHtml(fmtDateTime(radar.generated_at))}</strong> · ` +
      `Source: <strong>${escapeHtml(disc.source || "Automated Radar")}</strong>`;
  }
  startRefreshCountdown("refresh-status-badge", radar.refresh_metadata, mkt === "CRYPTO", "radar");

  if (radar.disclaimer) {
    const discEl = document.getElementById("global-disclaimer");
    if (discEl) discEl.textContent = radar.disclaimer;
  }

  const mktLabelEl = document.getElementById("kpi-market-label");
  if (mktLabelEl) mktLabelEl.textContent = cfg.kpiDiscoveryLabel;
  const discValEl = document.getElementById("kpi-discovered");
  if (discValEl) {
    discValEl.textContent = `${summary.total_assets ?? 0} / ${disc.total_universe_found ?? summary.total_assets ?? 0}`;
  }
  const discSrcEl = document.getElementById("kpi-discovery-source");
  if (discSrcEl) discSrcEl.textContent = disc.source || "Automated Radar";

  const avgLabel = summary.total_assets && summary.total_assets < 15 ? `Avg (${summary.total_assets} assets)` : "Top 50 Avg";
  document.getElementById("kpi-janela-curto").textContent = counts.curto_prazo?.janela_aporte ?? 0;
  document.getElementById("kpi-avg-curto").textContent = `${avgLabel}: ${avgs.curto_prazo ?? "—"}/100`;

  document.getElementById("kpi-janela-medio").textContent = counts.medio_prazo?.janela_aporte ?? 0;
  document.getElementById("kpi-avg-medio").textContent = `${avgLabel}: ${avgs.medio_prazo ?? "—"}/100`;

  document.getElementById("kpi-janela-longo").textContent = counts.longo_prazo?.janela_aporte ?? 0;
  document.getElementById("kpi-avg-longo").textContent = `${avgLabel}: ${avgs.longo_prazo ?? "—"}/100`;

  const sentMap = radar.macro?.sentiment_by_asset_class || {};
  const sentVal =
    sentMap[cfg.sentKey]?.impact ||
    sentMap["US Stock"]?.impact ||
    sentMap["US Stocks"]?.impact ||
    "Neutral";
  document.getElementById("kpi-sent-label").textContent = cfg.sentLabel;
  document.getElementById("kpi-sent-val").textContent = sentVal;
  document.getElementById("kpi-macro-sources").textContent =
    `${summary.macro_sources_ok ?? 0}/${summary.macro_sources_total ?? 0} feeds · ${summary.macro_headlines_collected ?? 0} headlines`;

  document.getElementById("kpi-sectors").textContent = Object.keys(radar.sector_trends || {}).length;
  document.getElementById("kpi-currency-foot").textContent = cfg.currencyFoot;
}

function getTop10ForHorizon(radar, horizonKey) {
  const assets = radar?.assets || [];
  const cfg = getMarketCfg(radar?.market || state.activeMarket);
  const volKey = cfg.volKey;
  const limit = radar?.market === "CRYPTO" ? 15 : 10;
  return [...assets]
    .sort((a, b) => {
      const scoreA =
        a.opportunity_score ??
        a.risk?.horizons?.[horizonKey]?.opportunity_score ??
        a.risk?.horizons?.[horizonKey]?.score ??
        a.scores?.[horizonKey] ??
        0;
      const scoreB =
        b.opportunity_score ??
        b.risk?.horizons?.[horizonKey]?.opportunity_score ??
        b.risk?.horizons?.[horizonKey]?.score ??
        b.scores?.[horizonKey] ??
        0;
      if (scoreB !== scoreA) return scoreB - scoreA;
      return (b[volKey] || 0) - (a[volKey] || 0);
    })
    .slice(0, limit);
}

function isCryptoAssetUi(asset) {
  const t = String(asset?.ticker || "").trim().toUpperCase();
  const m = String(asset?.market || "").trim().toUpperCase();
  const ac = String(asset?.asset_class || "").trim().toLowerCase();
  return t.endsWith("-USD") || m === "CRYPTO" || ac.includes("cripto") || asset?.risk?.is_crypto === true;
}

function renderHorizonSpecificMetrics(horizonKey, asset) {
  const q = asset.quant || {};
  const p = q.price || {};
  const ind = q.indicators || {};
  const f = q.fundamentals || {};
  const fair = q.fair_price || {};
  const curr = asset.currency || q.currency || "USD";
  const volVal = asset.avg_daily_volume_usd;
  const sent = asset.risk?.macro_class_sentiment?.impact || "Neutral";
  const sec = asset.sector_trend || {};

  // CRYPTO VISUAL ISOLATION: never display P/E, P/B, ROE, Dividend Yield, or corporate Smart Money
  if (isCryptoAssetUi(asset)) {
    const cMetrics = asset.risk?.horizons?.curto_prazo?.metrics || {};
    const lMetrics = asset.risk?.horizons?.longo_prazo?.metrics || {};
    const ema9 = cMetrics.ema_9 ?? ind.ema_9;
    const ema21 = cMetrics.ema_21 ?? ind.ema_21;
    const high20 = cMetrics.recent_high_20d ?? ind.recent_high_20d;
    const low20 = cMetrics.recent_low_20d ?? ind.recent_low_20d;
    const mcapVal = lMetrics.market_cap ?? f.market_cap ?? q.company_profile?.market_cap;
    const circPct = lMetrics.circulating_pct;
    const athDd = lMetrics.drawdown_from_peak_pct ?? ind.max_drawdown_12m_pct;

    if (horizonKey === "curto_prazo") {
      return `
        <div class="mini-metric"><span>Current Price (${curr})</span><strong>${fmtMoney(p.last, curr)}</strong></div>
        <div class="mini-metric"><span>RSI (14)</span><strong class="${ind.rsi_14 < 35 ? "num-pos" : ind.rsi_14 >= 70 ? "num-neg" : ""}">${fmtNumber(ind.rsi_14, 1)}</strong></div>
        <div class="mini-metric"><span>EMA 9 (Fast)</span><strong>${fmtMoney(ema9, curr)}</strong></div>
        <div class="mini-metric"><span>EMA 21 (Short)</span><strong>${fmtMoney(ema21, curr)}</strong></div>
        <div class="mini-metric"><span>20d High / Low</span><strong>${fmtMoney(high20, curr)} / ${fmtMoney(low20, curr)}</strong></div>
        <div class="mini-metric"><span>24h / 1m Chg</span><strong>${fmtSignedPct(p.daily_change_pct)} / ${fmtSignedPct(p.return_1m_pct)}</strong></div>
        <div class="mini-metric"><span>SMA 20</span><strong>${fmtMoney(ind.sma_20, curr)}</strong></div>
        <div class="mini-metric"><span>Crypto Engine</span><strong style="color:#06B6D4;">Flow &amp; Price Action</strong></div>
      `;
    }

    // Long Term Crypto: Tokenomics (Circulating Supply %), Market Cap, ATH Cycle, and SMA 200
    return `
      <div class="mini-metric"><span>Market Cap</span><strong>${fmtCompactMoney(mcapVal, curr)}</strong></div>
      <div class="mini-metric"><span>Circulating Supply</span><strong>${circPct !== null && circPct !== undefined ? fmtNumber(circPct, 1, "%") : "Check Vesting"}</strong></div>
      <div class="mini-metric"><span>Drawdown vs ATH</span><strong class="${athDd !== null && athDd !== undefined && athDd >= -20 ? "num-pos" : "num-neg"}">${fmtSignedPct(athDd)}</strong></div>
      <div class="mini-metric"><span>SMA 200</span><strong>${fmtMoney(ind.sma_200, curr)}</strong></div>
      <div class="mini-metric"><span>Current Price (${curr})</span><strong>${fmtMoney(p.last, curr)}</strong></div>
      <div class="mini-metric"><span>12m Return</span><strong class="${p.return_12m_pct > 0 ? "num-pos" : "num-neg"}">${fmtSignedPct(p.return_12m_pct)}</strong></div>
      <div class="mini-metric"><span>Annual Volatility</span><strong>${fmtNumber(ind.volatility_annualized_pct, 1, "%")}</strong></div>
      <div class="mini-metric"><span>Crypto Engine</span><strong style="color:#F59E0B;">Tokenomics &amp; On-Chain</strong></div>
    `;
  }

  if (horizonKey === "curto_prazo") {
    return `
      <div class="mini-metric"><span>Current Price (${curr})</span><strong>${fmtMoney(p.last, curr)}</strong></div>
      <div class="mini-metric"><span>RSI (14)</span><strong class="${ind.rsi_14 <= 35 ? "num-pos" : ind.rsi_14 >= 70 ? "num-neg" : ""}">${fmtNumber(ind.rsi_14, 1)}</strong></div>
      <div class="mini-metric"><span>Daily Sentiment</span><strong>${escapeHtml(sent)}</strong></div>
      <div class="mini-metric"><span>Volat. (21d/Annual)</span><strong>${fmtNumber(ind.volatility_21d_pct ?? ind.volatility_annualized_pct, 1, "%")}</strong></div>
      <div class="mini-metric"><span>SMA 20</span><strong>${fmtMoney(ind.sma_20, curr)}</strong></div>
      <div class="mini-metric"><span>Daily Chg</span><strong class="${p.daily_change_pct > 0 ? "num-pos" : p.daily_change_pct < 0 ? "num-neg" : ""}">${fmtSignedPct(p.daily_change_pct)}</strong></div>
      <div class="mini-metric"><span>1m Return</span><strong class="${p.return_1m_pct > 0 ? "num-pos" : p.return_1m_pct < 0 ? "num-neg" : ""}">${fmtSignedPct(p.return_1m_pct)}</strong></div>
      <div class="mini-metric"><span>Daily Liquidity</span><strong>${fmtCompactMoney(volVal, curr)}</strong></div>
    `;
  }

  if (horizonKey === "medio_prazo") {
    return `
      <div class="mini-metric"><span>Current Price (${curr})</span><strong>${fmtMoney(p.last, curr)}</strong></div>
      <div class="mini-metric"><span>SMA 50</span><strong>${fmtMoney(ind.sma_50, curr)}</strong></div>
      <div class="mini-metric"><span>SMA 200</span><strong>${fmtMoney(ind.sma_200, curr)}</strong></div>
      <div class="mini-metric"><span>Volume Flow 20/60</span><strong>${fmtNumber(ind.volume_ratio_20_60, 2, "x")}</strong></div>
      <div class="mini-metric"><span>Sector (Smart Money)</span><strong>${escapeHtml(sec.trend_label || "—")}</strong></div>
      <div class="mini-metric"><span>Sector Peers &gt;SMA50</span><strong>${fmtNumber(sec.pct_above_sma50, 0, "%")}</strong></div>
      <div class="mini-metric"><span>3m / 6m Return</span><strong>${fmtSignedPct(p.return_3m_pct)} / ${fmtSignedPct(p.return_6m_pct)}</strong></div>
      <div class="mini-metric"><span>12m Drawdown</span><strong class="num-neg">${fmtSignedPct(ind.max_drawdown_12m_pct)}</strong></div>
    `;
  }

  // Long Term: Technical Path (Crypto/ETF/No P/E) vs Fundamental Path
  const longH = asset.risk?.horizons?.longo_prazo || {};
  const isTechLong = longH.scoring_mode === "technical" || longH.is_technical_long_term === true || asset.risk?.use_technical_path === true;

  if (isTechLong) {
    const m = longH.metrics || {};
    const sma50 = m.sma_50 ?? ind.sma_50;
    const sma200 = m.sma_200 ?? ind.sma_200;
    const lastP = m.last_price ?? p.last;
    const smaSpread =
      m.sma50_vs_sma200_pct ??
      (sma50 && sma200 && sma200 > 0 ? ((sma50 - sma200) / sma200) * 100 : null);
    const goldenCross = m.golden_cross ?? (sma50 && sma200 ? sma50 > sma200 : false);
    const dist200 =
      m.dist_sma200_pct ??
      (lastP && sma200 && sma200 > 0 ? ((lastP - sma200) / sma200) * 100 : null);
    const above200 = m.above_sma200 ?? (lastP && sma200 ? lastP > sma200 : false);
    const dd12m = m.max_drawdown_12m_pct ?? ind.max_drawdown_12m_pct;
    const resilientDd = m.resilient_dd ?? (dd12m !== null && dd12m !== undefined ? dd12m > -20 : false);

    return `
      <div class="mini-metric">
        <span>SMA 50 vs SMA 200</span>
        <strong class="${goldenCross ? "num-pos" : "num-neg"}">${goldenCross ? "Golden (+40)" : "Below (0)"} · ${fmtSignedPct(smaSpread)}</strong>
      </div>
      <div class="mini-metric">
        <span>Distance from SMA 200</span>
        <strong class="${above200 ? "num-pos" : "num-neg"}">${fmtSignedPct(dist200)} (${above200 ? "+30" : "0"})</strong>
      </div>
      <div class="mini-metric">
        <span>12m Drawdown</span>
        <strong class="${resilientDd ? "num-pos" : "num-neg"}">${fmtSignedPct(dd12m)} (${resilientDd ? "+30" : "0"})</strong>
      </div>
      <div class="mini-metric"><span>Evaluation Path</span><strong style="color:var(--accent);">Technical / Resilience</strong></div>
      <div class="mini-metric"><span>Current Price (${curr})</span><strong>${fmtMoney(lastP, curr)}</strong></div>
      <div class="mini-metric"><span>SMA 50 (${curr})</span><strong>${fmtMoney(sma50, curr)}</strong></div>
      <div class="mini-metric"><span>SMA 200 (${curr})</span><strong>${fmtMoney(sma200, curr)}</strong></div>
      <div class="mini-metric"><span>12m Return</span><strong class="${p.return_12m_pct > 0 ? "num-pos" : "num-neg"}">${fmtSignedPct(p.return_12m_pct)}</strong></div>
    `;
  }

  // Traditional Fundamental Path (equities with P/E, P/B, ROE, DY)
  return `
    <div class="mini-metric"><span>P/E (${curr})</span><strong>${fmtNumber(f.p_l, 2)}</strong></div>
    <div class="mini-metric"><span>P/B (${curr})</span><strong>${fmtNumber(f.p_vp, 2)}</strong></div>
    <div class="mini-metric"><span>ROE</span><strong class="${f.roe_pct >= 15 ? "num-pos" : ""}">${fmtNumber(f.roe_pct, 1, "%")}</strong></div>
    <div class="mini-metric"><span>Dividend Yield</span><strong class="${f.div_yield_pct >= 2.5 ? "num-pos" : ""}">${fmtNumber(f.div_yield_pct, 2, "%")}</strong></div>
    <div class="mini-metric"><span>Net Margin</span><strong>${fmtNumber(f.net_margin_pct, 1, "%")}</strong></div>
    <div class="mini-metric"><span>Current Price</span><strong>${fmtMoney(p.last, curr)}</strong></div>
    <div class="mini-metric"><span>Hist. Fair Price</span><strong>${fmtMoney(fair.estimated_fair_price, curr)}</strong></div>
    <div class="mini-metric"><span>Discount vs Fair</span><strong class="${fair.discount_pct > 0 ? "num-pos" : "num-neg"}">${fmtSignedPct(fair.discount_pct)}</strong></div>
  `;
}

function renderBreakdown(hData) {
  const bd = hData.breakdown || {};
  const comps = bd.components || [];
  if (!comps.length) return "";
  return `
    <details class="breakdown-box">
      <summary>Transparent Memory — ${escapeHtml(hData.horizon_label)} (${bd.final_score}/100)</summary>
      <table class="breakdown-table">
        <thead>
          <tr><th>Criteria (Weight)</th><th>Pts</th><th>Observed</th><th>Rationale</th></tr>
        </thead>
        <tbody>
          ${comps
            .map(
              (c) => `
            <tr>
              <td><strong>${escapeHtml(c.component)}</strong> <span class="muted">(${c.weight_pct ?? c.max_points}%)</span></td>
              <td class="num-pos">${c.points}/${c.max_points}</td>
              <td><code>${escapeHtml(c.observed_value ?? "—")}</code></td>
              <td class="muted">${escapeHtml(c.reason)}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
      <div class="muted" style="font-size:0.74rem; margin-top:6px;">${escapeHtml(hData.disclaimer || "")}</div>
    </details>`;
}

function resolveContextualVerdict(asset, horizonKey = null) {
  let effectiveHorizon = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(horizonKey)
    ? horizonKey
    : ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)
      ? state.activeTab
      : state.searchHorizon || "curto_prazo";
  if (isCryptoAsset(asset) && effectiveHorizon === "medio_prazo") {
    effectiveHorizon = "curto_prazo";
  }

  const fieldMap = {
    curto_prazo: "verdict_curto",
    medio_prazo: "verdict_medio",
    longo_prazo: "verdict_longo",
  };
  const labelMap = {
    curto_prazo: "Short Term",
    medio_prazo: "Medium Term",
    longo_prazo: "Long Term",
  };

  const cv = asset?.contextual_verdicts || asset?.risk?.contextual_verdicts;
  const chosen = cv?.[fieldMap[effectiveHorizon]];
  if (chosen && chosen.verdict) {
    return {
      ...chosen,
      horizon: effectiveHorizon,
      horizon_label: chosen.horizon_label || labelMap[effectiveHorizon],
    };
  }

  // Client fallback (always personalized with real asset metrics)
  const scores = asset?.scores || asset?.risk?.scores_summary || {};
  const sc = scores.curto_prazo;
  const sm = scores.medio_prazo;
  const sl = scores.longo_prazo;
  const sv = asset?.score_venda ?? scores.take_profit ?? asset?.risk?.sell_signal?.sell_score ?? 0;
  const q = asset?.quant || {};
  const p = q.price || {};
  const ind = q.indicators || {};
  const f = q.fundamentals || {};
  const curr = asset?.currency || q.currency || "USD";
  const nome = `${String(asset?.longName || asset?.name || asset?.ticker || "Asset").replace(/\s+/g, " ").trim()} (${asset?.ticker || ""})`;
  const preco = p.last !== null && p.last !== undefined ? fmtMoney(p.last, curr) : "-";
  const rsi = ind.rsi_14 !== null && ind.rsi_14 !== undefined ? fmtNumber(ind.rsi_14, 1) : "-";
  const sma50 = ind.sma_50 !== null && ind.sma_50 !== undefined ? fmtMoney(ind.sma_50, curr) : "-";
  const sma200 = ind.sma_200 !== null && ind.sma_200 !== undefined ? fmtMoney(ind.sma_200, curr) : "-";
  const dd = ind.max_drawdown_12m_pct !== null && ind.max_drawdown_12m_pct !== undefined ? fmtSignedPct(ind.max_drawdown_12m_pct) : "-";
  const pl = f.p_l !== null && f.p_l !== undefined ? fmtNumber(f.p_l, 2) : "-";
  const dy = f.div_yield_pct !== null && f.div_yield_pct !== undefined ? fmtNumber(f.div_yield_pct, 2) : "-";

  if (effectiveHorizon === "curto_prazo") {
    if (sv > 70) {
      return { horizon: "curto_prazo", horizon_label: "Short Term", action: "TOP ALERT", tone: "red", verdict: `TOP ALERT. ${nome} at ${preco} shows RSI at ${rsi}. Elevated short-term pullback risk.` };
    }
    if (sc > 70) {
      return { horizon: "curto_prazo", horizon_label: "Short Term", action: "TACTICAL BUY", tone: "emerald", verdict: `TACTICAL BUY. ${nome} trades at ${preco} with discounted RSI at ${rsi}. Favorable asymmetry for a technical rebound.` };
    }
    if (sc < 40) {
      return { horizon: "curto_prazo", horizon_label: "Short Term", action: "STAY OUT", tone: "red", verdict: `STAY OUT. ${nome} at ${preco} prints RSI of ${rsi}. Lacking upward momentum or asymmetry.` };
    }
    return { horizon: "curto_prazo", horizon_label: "Short Term", action: "WAIT / MONITOR", tone: "amber", verdict: `MONITOR. ${nome} trades at ${preco} with RSI at ${rsi}. Wait for a better technical entry trigger.` };
  }

  if (effectiveHorizon === "medio_prazo") {
    if (sm > 70) {
      return { horizon: "medio_prazo", horizon_label: "Medium Term", action: "UPTREND", tone: "emerald", verdict: `UPTREND. ${nome} at ${preco} trades above SMA 50 (${sma50}) and SMA 200 (${sma200}), with 12m Drawdown of ${dd}.` };
    }
    if (sm < 50) {
      return { horizon: "medio_prazo", horizon_label: "Medium Term", action: "WEAK TREND", tone: sm < 35 ? "red" : "amber", verdict: `WEAK TREND. ${nome} at ${preco} vs SMA 50 (${sma50}) and SMA 200 (${sma200}), 12m Drawdown of ${dd}.` };
    }
    return { horizon: "medio_prazo", horizon_label: "Medium Term", action: "TRANSITION TREND", tone: "sky", verdict: `TRANSITION TREND. ${nome} at ${preco} is consolidating around SMA 50 (${sma50}) and SMA 200 (${sma200}).` };
  }

  if (sl > 80) {
    return { horizon: "longo_prazo", horizon_label: "Long Term", action: "ACCUMULATION OPPORTUNITY", tone: "emerald", verdict: `ACCUMULATION OPPORTUNITY. ${nome} trades at P/E of ${pl}x and DY of ${dy}%. Current price of ${preco} offers a margin of safety.` };
  }
  if (sl < 50) {
    return { horizon: "longo_prazo", horizon_label: "Long Term", action: "DO NOT ACCUMULATE", tone: "red", verdict: `DO NOT ACCUMULATE. ${nome} trades at P/E of ${pl}x, DY of ${dy}% and 12m Drawdown of ${dd} (price ${preco}).` };
  }
  return { horizon: "longo_prazo", horizon_label: "Long Term", action: "SELECTIVE ACCUMULATION", tone: "sky", verdict: `SELECTIVE ACCUMULATION. ${nome} trades at P/E of ${pl}x and DY of ${dy}% at ${preco}.` };
}

const WIKI_INVESTORS_CLIENT_MAP = {
  "Ray Dalio": "Ray_Dalio",
  "Warren Buffett": "Warren_Buffett",
  "Charlie Munger": "Charlie_Munger",
  "Stanley Druckenmiller": "Stanley_Druckenmiller",
  "Bill Ackman": "Bill_Ackman",
  "Howard Marks": "Howard_Marks",
  "Michael Burry": "Michael_Burry",
  "George Soros": "George_Soros",
  "Peter Lynch": "Peter_Lynch",
  "Benjamin Graham": "Benjamin_Graham",
  "Cathie Wood": "Cathie_Wood",
  "Carl Icahn": "Carl_Icahn",
  "Jim Simons": "Jim_Simons",
  "Ken Griffin": "Kenneth_C._Griffin",
  "Nancy Pelosi": "Nancy_Pelosi",
  "Elon Musk": "Elon_Musk",
  "Jensen Huang": "Jensen_Huang",
  "Satoshi Nakamoto": "Satoshi_Nakamoto",
  "Vitalik Buterin": "Vitalik_Buterin",
};

const _WIKI_INV_KEYS_SORTED = Object.keys(WIKI_INVESTORS_CLIENT_MAP).sort((a, b) => b.length - a.length);
const _WIKI_INV_RE = new RegExp(
  `\\b(${_WIKI_INV_KEYS_SORTED.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})\\b`,
  "gi"
);
const _WIKI_INV_LOWER = Object.fromEntries(
  Object.entries(WIKI_INVESTORS_CLIENT_MAP).map(([k, v]) => [k.toLowerCase(), v])
);
const _BACKEND_WIKI_ANCHOR_RE =
  /<a\s+href="(https:\/\/(?:en|pt)\.wikipedia\.org\/wiki\/[^"]+)"[^>]*class="investor-link"[^>]*>([^<]+)<\/a>/gi;

/**
 * Safely escapes arbitrary HTML while preserving official Wikipedia links
 * generated by the backend (`class="investor-link"`) and linkifying notable investor names.
 */
function renderSafeRichText(rawText) {
  const str = String(rawText || "");
  if (!str) return "";
  const placeholders = [];
  const tokenized = str.replace(_BACKEND_WIKI_ANCHOR_RE, (_, url, label) => {
    const idx = placeholders.length;
    placeholders.push(
      `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="investor-link">${escapeHtml(label)}</a>`
    );
    return `@@WIKILINK_${idx}@@`;
  });

  let safe = escapeHtml(tokenized);
  safe = safe.replace(_WIKI_INV_RE, (match) => {
    const slug = _WIKI_INV_LOWER[match.toLowerCase()];
    if (!slug) return match;
    return `<a href="https://en.wikipedia.org/wiki/${slug}" target="_blank" rel="noopener noreferrer" class="investor-link">${match}</a>`;
  });

  return safe.replace(/@@WIKILINK_(\d+)@@/g, (_, idx) => placeholders[Number(idx)] || "");
}

function formatVerdictAsBullets(rawText) {
  const clean = String(rawText || "").trim();
  if (!clean) return "";
  const parts = clean
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 2);
  if (parts.length <= 1) {
    return `<ul class="verdict-bullets"><li>${renderSafeRichText(clean)}</li></ul>`;
  }
  return `<ul class="verdict-bullets">${parts.map((p) => `<li>${renderSafeRichText(p)}</li>`).join("")}</ul>`;
}

function renderContextualVerdictBanner(asset, horizonKey = null) {
  const cv = resolveContextualVerdict(asset, horizonKey);
  if (!cv || !cv.verdict) return "";
  const tone = cv.tone || "neutral";
  const hTag = cv.horizon_label ? ` · ${cv.horizon_label.toUpperCase()}` : "";
  return `
    <div class="ai-verdict-banner tone-${escapeHtml(tone)}" data-verdict-horizon="${escapeHtml(cv.horizon || "")}" role="status">
      <div class="ai-verdict-head">
        <span class="ai-verdict-label">INSTITUTIONAL VERDICT${escapeHtml(hTag)}</span>
        <span class="ai-verdict-action">${escapeHtml(cv.action || "")}</span>
      </div>
      ${formatVerdictAsBullets(cv.verdict)}
    </div>`;
}

function renderSingleHorizonCard(asset, horizonKey, rankIndex = null, includeVerdict = true, includePriceStrip = true) {
  const hData = asset.risk?.horizons?.[horizonKey];
  if (!hData) return "";
  const meta = HORIZON_META[horizonKey];
  const score = Math.round(
    asset.opportunity_score ?? hData.opportunity_score ?? asset.scores?.[horizonKey] ?? hData.score ?? 0
  );
  const color = scoreColor(score);
  const confBadgeHtml = renderConfidenceBadge(asset, horizonKey);
  const isJanela = hData.status_atencao === "janela_aporte";
  const q = asset.quant || {};
  const curr = asset.currency || q.currency || "USD";
  const isCryptoCard = isCryptoAssetUi(asset);

  let linksStripHtml = "";
  if (isCryptoCard) {
    const cLinks = getCryptoOndeAcompanharLinks(asset);
    const listForHorizon = horizonKey === "longo_prazo" ? cLinks.longo_prazo : cLinks.curto_prazo;
    const hLabel = horizonKey === "longo_prazo" ? "Where to Track (Long Term):" : "Where to Track (Short Term):";
    linksStripHtml =
      `<span class="card-onde-acompanhar-label">${escapeHtml(hLabel)}</span>` +
      listForHorizon
        .map(
          (l) =>
            `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.label || l.site || l.source)} ↗</a>`
        )
        .join("");
  } else {
    const methodLinks = (q.methodology_links || [])
      .map((l) => `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.site)} ↗</a>`)
      .join("");
    const macroLinks = (asset.macro_research_links || [])
      .map((l) => `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.source)} ↗</a>`)
      .join("");
    linksStripHtml = `${methodLinks}${macroLinks}`;
  }

  const p = q.price || {};
  const fair = q.fair_price || {};
  const ta = asset.tactical_advice || asset.tactical_zones || null;
  const hasTactical = ta && ta.status === "ok";
  const buyZone = ta?.buy_zone || {};
  const sellZone = ta?.sell_zone || ta?.resistance_zone || {};

  const priceOrTacticalStrip = hasTactical
    ? `
    <div class="tactical-prices-hero three-cols">
      <div class="tactical-price-pill pill-price">
        <span>CURRENT PRICE (${escapeHtml(curr)})</span>
        <strong>${fmtMoney(ta.last_price ?? p.last, curr)}</strong>
        <small>${escapeHtml(ta.position_status || "Trend " + (ta.trend || "Evaluated"))}</small>
      </div>
      <div class="tactical-price-pill pill-buy">
        <span>IDEAL BUY ZONE</span>
        <strong>${escapeHtml(buyZone.label || "—")}</strong>
        <small>${escapeHtml(buyZone.basis || "Bollinger/Fib Support")}</small>
      </div>
      <div class="tactical-price-pill pill-sell">
        <span>SELL ZONE (TARGET)</span>
        <strong>${escapeHtml(sellZone.label || "—")}</strong>
        <small>Tactical target: ${fmtSignedPct(ta.upside_to_target_pct)}</small>
      </div>
    </div>`
    : `
    <div class="beginner-price-strip">
      <div class="beginner-price-cell">
        <span>Current Price (${curr})</span>
        <strong>${fmtMoney(p.last, curr)}</strong>
      </div>
      <div class="beginner-price-cell">
        <span>Reference (Hist. Fair Price)</span>
        <strong style="color:var(--accent);">${fair.estimated_fair_price !== null && fair.estimated_fair_price !== undefined ? fmtMoney(fair.estimated_fair_price, curr) : "—"}</strong>
      </div>
    </div>`;

  return `
  <article class="horizon-card ${isJanela ? "is-janela" : ""}">
    ${includeVerdict ? renderContextualVerdictBanner(asset, horizonKey) : ""}
    <div class="horizon-card-top">
      <div class="rank-and-title">
        <div style="display:flex; align-items:center; flex-wrap:wrap; gap:4px;">
          ${rankIndex !== null ? `<span class="rank-badge">#${rankIndex}</span>` : `<span class="rank-badge">${escapeHtml(asset.market || curr)}</span>`}
          <span class="ticker-title">${escapeHtml(asset.ticker)}</span>
          ${renderStarButton(asset.ticker)}
        </div>
        <div class="asset-sub">
          ${escapeHtml(asset.name)} · Sector: <strong>${escapeHtml(asset.sector || "Other")}</strong>
          ${asset.liquidity_rank ? `· Liq. #${asset.liquidity_rank}` : ""}
          · Currency: <strong>${escapeHtml(curr)}</strong>
        </div>
        <div style="margin-top:8px; display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
          <span class="status-badge status-${escapeHtml(hData.status_atencao)} advanced-only">${escapeHtml(hData.status_label)}</span>
          ${confBadgeHtml}
          <button class="btn btn-sm btn-detalhes" onclick="openAssetModal('${escapeHtml(asset.ticker)}')" type="button">
            View Full Analysis
          </button>
          <button class="btn btn-ghost btn-sm btn-open-sim" data-ticker="${escapeHtml(asset.ticker)}" data-market="${escapeHtml(asset.market || state.activeMarket)}" type="button">
            Simulate Investment
          </button>
        </div>
      </div>

      <div class="score-gauge-block advanced-only">
        <div class="conviction-gauge" style="background: conic-gradient(${color} ${score * 3.6}deg, #213047 0deg);">
          <div class="conviction-gauge-inner">
            <span class="conviction-score-giant" style="color:${color};">${score}</span>
            <span class="conviction-score-sub">${escapeHtml(meta.shortLabel)} / 100</span>
          </div>
        </div>
      </div>
    </div>

    ${includePriceStrip ? priceOrTacticalStrip : ""}

    <p class="advanced-only" style="margin:0; font-size:0.86rem;">${escapeHtml(hData.resumo)}</p>

    <div class="mini-metrics">
      ${renderHorizonSpecificMetrics(horizonKey, asset)}
    </div>

    ${renderBreakdown(hData)}

    <div class="parecer-cols">
      <div class="parecer-box parecer-pro">
        <h4>Strengths (${escapeHtml(hData.horizon_label)})</h4>
        <ul>${(hData.a_favor || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
      </div>
      <div class="parecer-box parecer-risk">
        <h4>Risks &amp; Assumptions</h4>
        <ul>${(hData.riscos_premissas || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
      </div>
    </div>

    <div class="links-strip">
      ${linksStripHtml}
    </div>
  </article>`;
}

function wireSimulateButtons(rootEl) {
  rootEl.querySelectorAll(".btn-open-sim").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetMarket = btn.dataset.market;
      const ticker = btn.dataset.ticker;
      if (targetMarket && targetMarket !== state.activeMarket && state.markets[targetMarket]) {
        state.activeMarket = targetMarket;
        renderActiveMarket();
      }
      const previousHorizon = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)
        ? state.activeTab
        : state.searchHorizon;
      state.activeTab = "simulator";
      applyTabVisibility();
      // Ajusta automaticamente os dias iniciais ao horizonte de origem (≤90 Curto, 180 Médio, 730 Longo)
      const daysSel = document.getElementById("sim-horizon");
      if (daysSel) {
        if (previousHorizon === "curto_prazo") daysSel.value = "90";
        else if (previousHorizon === "longo_prazo") daysSel.value = "730";
        else daysSel.value = "180";
      }
      const inputEl = document.getElementById("sim-ticker-input");
      if (inputEl) {
        if (state.liveAnalysis?.ticker === ticker) {
          state.globalCache[ticker.toUpperCase()] = state.liveAnalysis;
        }
        inputEl.value = ticker;
        hideAutocomplete();
        runInteractiveSimulation();
      }
      document.getElementById("section-simulator").scrollIntoView({ behavior: "smooth" });
    });
  });
}

function renderActiveHorizonTop10(horizonKey) {
  const radar = getActiveRadar();
  if (!radar) return;
  const mkt = radar.market || state.activeMarket;
  const cfg = getMarketCfg(mkt);
  const meta = HORIZON_META[horizonKey];
  const formula = radar.horizon_methodology?.formulas?.[horizonKey] || "";

  const techFormula =
    radar.horizon_methodology?.technical_long_term_formula ||
    "Technical_Long_Score (0-100) = SMA 50 > SMA 200 (+40) + Current Price > SMA 200 (+30) + 12m Drawdown > -20% (+30).";
  const top10 = getTop10ForHorizon(radar, horizonKey);
  const isCryptoMkt = mkt === "CRYPTO";
  const hasTechLong =
    !isCryptoMkt &&
    horizonKey === "longo_prazo" &&
    top10.some((a) => a.risk?.horizons?.longo_prazo?.scoring_mode === "technical" || a.risk?.use_technical_path);

  document.getElementById("horizon-badge").textContent = `${cfg.badgePrefix} · ${meta.badge}`;
  document.getElementById("horizon-title").textContent = isCryptoMkt
    ? `Top ${top10.length} Crypto — ${meta.shortLabel} Term`
    : `${meta.title} — ${cfg.title}`;
  document.getElementById("horizon-isolation-note").innerHTML = isCryptoMkt
    ? `Isolated Crypto Engine: <strong>100% Technical (${meta.shortLabel} Term)</strong> · No corporate metrics`
    : `Strict isolation: <strong>${escapeHtml(cfg.isolationLabel)}</strong> and <strong>${meta.shortLabel} Term Score</strong> only`;
  document.getElementById("horizon-formula").innerHTML = isCryptoMkt
    ? `<strong>Pure Crypto Formula (USD base):</strong> <code>${escapeHtml(formula)}</code>`
    : hasTechLong
      ? `<strong>Technical Path (ETF / No P/E · ${escapeHtml(cfg.currency)}):</strong> <code>${escapeHtml(techFormula)}</code>`
      : `<strong>Transparent formula (${escapeHtml(cfg.currency)} base):</strong> <code>${escapeHtml(formula)}</code>`;

  const grid = document.getElementById("horizon-top10-grid");
  if (!top10.length) {
    grid.innerHTML = `<div class="card muted">No assets available for this market/horizon.</div>`;
    return;
  }

  // ONE NEVER: nunca mistura mercados diferentes nem notas de outros horizontes!
  grid.innerHTML = top10.map((asset, i) => renderSingleHorizonCard(asset, horizonKey, i + 1)).join("");
  wireSimulateButtons(grid);
  wireStarButtons(grid);
  wireTacticalOpenButtons(grid);
  applyViewMode(grid);
}

/* ================= RADAR DE SAÍDA (REALIZAÇÃO DE LUCROS / TAKE PROFIT) ================= */
function sellColor(score) {
  if (score >= 75) return "#f87171";
  if (score >= 55) return "#fbbf24";
  if (score >= 35) return "#38bdf8";
  return "#34d399";
}

function exhaustionBarGradient(score) {
  if (score >= 75) return "linear-gradient(90deg, #fbbf24 0%, #f97316 55%, #ef4444 100%)";
  if (score >= 55) return "linear-gradient(90deg, #38bdf8 0%, #fbbf24 70%, #f97316 100%)";
  return "linear-gradient(90deg, #34d399 0%, #38bdf8 100%)";
}

function renderExitRadarTop10() {
  const radar = getActiveRadar();
  const grid = document.getElementById("exit-top10-grid");
  if (!radar || !grid) return;

  const mkt = radar.market || state.activeMarket;
  const cfg = getMarketCfg(mkt);
  const volKey = cfg.volKey;
  const tpFormula =
    radar.horizon_methodology?.take_profit_formula ||
    "Exit_Score (0-100) = Institutional Target (40) + RSI > 70 (30) + Stretch vs SMA 20 (20) + Consensus/52w High (10).";

  document.getElementById("exit-badge").textContent = `${cfg.badgePrefix} · TOP EXIT / TAKE PROFIT`;
  document.getElementById("exit-title").textContent = `Exit Radar (Profit-Taking) — ${cfg.title}`;
  document.getElementById("exit-isolation-note").innerHTML =
    `Strict isolation: most overextended assets in <strong>${escapeHtml(cfg.isolationLabel)}</strong>`;
  document.getElementById("exit-formula").innerHTML = `<strong>Take Profit Formula:</strong> <code>${escapeHtml(tpFormula)}</code>`;

  const top10Venda = [...(radar.assets || [])]
    .sort((a, b) => {
      const sA = a.risk?.sell_signal?.sell_score ?? a.scores?.take_profit ?? 0;
      const sB = b.risk?.sell_signal?.sell_score ?? b.scores?.take_profit ?? 0;
      if (sB !== sA) return sB - sA;
      return (b[volKey] || 0) - (a[volKey] || 0);
    })
    .slice(0, 10);

  if (!top10Venda.length) {
    grid.innerHTML = `<div class="card muted">No assets available for Exit Radar.</div>`;
    return;
  }

  grid.innerHTML = top10Venda
    .map((asset, idx) => {
      const q = asset.quant || {};
      const p = q.price || {};
      const ind = q.indicators || {};
      const inst = q.institutional || {};
      const ss = asset.risk?.sell_signal || {};
      const curr = asset.currency || q.currency || "USD";

      const sellScore = ss.sell_score ?? asset.scores?.take_profit ?? 0;
      const color = sellColor(sellScore);
      const isPeak = sellScore >= 75;
      const upside = inst.institutional_upside_pct;
      const upsideCls = upside !== null && upside !== undefined ? (upside <= 0 ? "num-neg" : upside <= 6 ? "num-warn" : "num-pos") : "";

      const statusBadgeCls =
        sellScore >= 75 ? "status-cautela" : sellScore >= 55 ? "status-monitorar" : "status-foco_estudo";

      const methodLinks = (q.methodology_links || [])
        .map((l) => `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.site)} ↗</a>`)
        .join("");

      const bdComps = ss.breakdown?.components || [];
      const breakdownHtml = bdComps.length
        ? `
        <details class="breakdown-box">
          <summary>Transparent Memory — Exit Score (${sellScore}/100)</summary>
          <table class="breakdown-table">
            <thead><tr><th>Criteria</th><th>Pts</th><th>Observed</th><th>Rationale</th></tr></thead>
            <tbody>
              ${bdComps
                .map(
                  (c) => `
                <tr>
                  <td><strong>${escapeHtml(c.component)}</strong></td>
                  <td style="color:${color}; font-weight:700;">${c.points}/${c.max_points}</td>
                  <td><code>${escapeHtml(c.observed_value ?? "—")}</code></td>
                  <td class="muted">${escapeHtml(c.reason)}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </details>`
        : "";

      return `
      <article class="exit-card ${isPeak ? "is-peak" : ""}">
        ${renderContextualVerdictBanner(asset, "curto_prazo")}
        <div class="horizon-card-top">
          <div class="rank-and-title">
            <div style="display:flex; align-items:center; flex-wrap:wrap; gap:4px;">
              <span class="rank-badge" style="color:#fca5a5; background:var(--red-soft); border-color:rgba(248,113,113,0.4);">#${idx + 1}</span>
              <span class="ticker-title">${escapeHtml(asset.ticker)}</span>
              ${renderStarButton(asset.ticker)}
            </div>
            <div class="asset-sub">
              ${escapeHtml(asset.name)} · Sector: <strong>${escapeHtml(asset.sector || "Other")}</strong> · Currency: <strong>${escapeHtml(curr)}</strong>
            </div>
            <div style="margin-top:8px; display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
              <span class="status-badge ${statusBadgeCls}">${escapeHtml(ss.status_label || "Take Profit")}</span>
              <span class="chip advanced-only">Consensus: <strong>${escapeHtml(inst.recommendation_label || "No Consensus")}</strong>${inst.analyst_count ? ` (${inst.analyst_count} analysts)` : ""}</span>
              <button class="btn btn-sm btn-detalhes" onclick="openAssetModal('${escapeHtml(asset.ticker)}')" type="button">View Full Analysis</button>
              <button class="btn btn-ghost btn-sm btn-open-sim" data-ticker="${escapeHtml(asset.ticker)}" data-market="${escapeHtml(asset.market || state.activeMarket)}" type="button">Simulate Investment</button>
            </div>
          </div>

          <div class="score-gauge-block advanced-only">
            <div class="conviction-gauge" style="background: conic-gradient(${color} ${sellScore * 3.6}deg, #213047 0deg);">
              <div class="conviction-gauge-inner">
                <span class="conviction-score-giant" style="color:${color};">${sellScore}</span>
                <span class="conviction-score-sub">Exit / 100</span>
              </div>
            </div>
          </div>
        </div>

        <!-- Exhaustion level progress bar -->
        <div class="exhaustion-wrap">
          <div class="exhaustion-head">
            <span><strong>Exhaustion / Overextension Level</strong></span>
            <strong style="color:${color};">${sellScore}%</strong>
          </div>
          <div class="exhaustion-track">
            <div class="exhaustion-fill" style="width:${Math.min(100, Math.max(4, sellScore))}%; background:${exhaustionBarGradient(sellScore)};"></div>
          </div>
        </div>

        <!-- Current Price vs Institutional Target (12m) -->
        <div class="inst-compare-strip">
          <div class="mini-metric">
            <span>Current Price (${curr})</span>
            <strong>${fmtMoney(p.last, curr)}</strong>
          </div>
          <div class="mini-metric">
            <span>Institutional Target (12m)</span>
            <strong style="color:var(--accent);">${fmtMoney(inst.target_mean_price, curr)}</strong>
          </div>
          <div class="mini-metric">
            <span>Institutional Upside</span>
            <strong class="${upsideCls}">${upside !== null && upside !== undefined ? fmtSignedPct(upside) : "No target"}</strong>
          </div>
        </div>

        <div class="mini-metrics">
          <div class="mini-metric"><span>Inst. High Target</span><strong>${fmtMoney(inst.target_high_price, curr)}</strong></div>
          <div class="mini-metric"><span>RSI (14)</span><strong class="${ind.rsi_14 >= 70 ? "num-neg" : ind.rsi_14 >= 64 ? "num-warn" : ""}">${fmtNumber(ind.rsi_14, 1)}</strong></div>
          <div class="mini-metric"><span>Stretch vs SMA 20</span><strong class="${ss.stretch_vs_sma20_pct >= 6 ? "num-neg" : ""}">${fmtSignedPct(ss.stretch_vs_sma20_pct)}</strong></div>
          <div class="mini-metric"><span>52w High Dist.</span><strong>${fmtSignedPct(p.distance_from_high_52w_pct)}</strong></div>
        </div>

        <div class="parecer-box parecer-risk advanced-only">
          <h4>Profit-Taking / Top Signals</h4>
          <ul>${(ss.signals || []).map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>
        </div>

        ${breakdownHtml}

        <div class="links-strip">${methodLinks}</div>
      </article>`;
    })
    .join("");
  wireStarButtons(grid);
  wireSimulateButtons(grid);
  wireTacticalOpenButtons(grid);
  applyViewMode(grid);
}

/* ================= ON-DEMAND LIVE ANALYSIS (/api/analyze/<ticker>) ================= */
function renderTacticalZonesBlock(ta) {
  if (!ta) return "";
  const disclaimerText =
    ta.disclaimer || "Mathematical price levels based on recent volatility. Not financial advice.";

  if (ta.status !== "ok") {
    return `
      <div class="tactical-alert-box" style="border-color: var(--amber);">
        <div class="tactical-alert-head">
          <span class="role-badge role-janela" style="margin:0;">TACTICAL ACTION (TRADING RANGE)</span>
          <span class="tactical-pos-badge near_resistance">Limited History</span>
        </div>
        <div class="tactical-alert-main">${escapeHtml(ta.recommendation || ta.alert_text || "Tactical zones unavailable.")}</div>
        <div class="muted" style="font-size:0.8rem;">${escapeHtml(ta.warning || "")}</div>
        <div style="font-size:0.78rem; color:#fde68a; font-weight:600;">${escapeHtml(disclaimerText)}</div>
      </div>`;
  }

  const curr = ta.currency || "USD";
  const bb = ta.bollinger || {};
  const fib = ta.fibonacci || {};
  const buyZone = ta.buy_zone || {};
  const sellZone = ta.sell_zone || ta.resistance_zone || {};

  return `
    <div class="tactical-alert-box">
      <div class="tactical-alert-head">
        <div>
          <span class="role-badge role-janela" style="margin:0;">TACTICAL ACTION (TRADING RANGE)</span>
          <h3 style="margin:6px 0 2px; font-size:1.12rem;">Tactical Action (Trading Range) · Trend ${escapeHtml(ta.trend || "Evaluated")}</h3>
        </div>
        <span class="tactical-pos-badge ${escapeHtml(ta.position_code || "")}">${escapeHtml(ta.position_status || "")}</span>
      </div>

      <div class="tactical-alert-main">${escapeHtml(ta.recommendation || ta.alert_text)}</div>

      ${
        ta.history_warning
          ? `<div style="font-size:0.8rem; color:#fde68a;">Notice: ${escapeHtml(ta.history_warning)}</div>`
          : ""
      }

      <div class="tactical-prices-hero three-cols">
        <div class="tactical-price-pill pill-price">
          <span>CURRENT PRICE (${escapeHtml(curr)})</span>
          <strong>${fmtMoney(ta.last_price, curr)}</strong>
          <small>${escapeHtml(ta.position_status || "Real-time quote")}</small>
        </div>
        <div class="tactical-price-pill pill-buy">
          <span>IDEAL BUY ZONE (SUPPORT)</span>
          <strong>${escapeHtml(buyZone.label || "—")}</strong>
          <small>${escapeHtml(buyZone.basis || "Lower Bollinger (-2σ) / Fibonacci 61.8%")}</small>
        </div>
        <div class="tactical-price-pill pill-sell">
          <span>SELL ZONE (TARGET / RESISTANCE)</span>
          <strong>${escapeHtml(sellZone.label || "—")}</strong>
          <small>Upside to target: ${fmtSignedPct(ta.upside_to_target_pct)} · R/R: ${
            ta.risk_reward_ratio !== null && ta.risk_reward_ratio !== undefined
              ? `${fmtNumber(ta.risk_reward_ratio, 2)}x`
              : "—"
          }</small>
        </div>
      </div>

      <div class="tactical-grid">
        <div class="mini-metric"><span>Current Price</span><strong>${fmtMoney(ta.last_price, curr)}</strong></div>
        <div class="mini-metric"><span>Bollinger -2σ / SMA20 / +2σ</span><strong>${fmtMoney(bb.lower, curr)} · ${fmtMoney(bb.middle, curr)} · ${fmtMoney(bb.upper, curr)}</strong></div>
        <div class="mini-metric"><span>Fibonacci 61.8% / 50%</span><strong>${fmtMoney(fib.retracement_618, curr)} / ${fmtMoney(fib.retracement_500, curr)}</strong></div>
        <div class="mini-metric"><span>6m Low / High</span><strong>${fmtMoney(fib.abs_low_6m, curr)} / ${fmtMoney(fib.abs_high_6m, curr)}</strong></div>
      </div>

      <div style="font-size:0.78rem; color:#fde68a; border-top:1px solid rgba(251,191,36,0.28); padding-top:8px;">
        <strong>Notice:</strong> ${escapeHtml(disclaimerText)}
        <span class="muted"> (${escapeHtml(ta.methodology || "")})</span>
      </div>
    </div>`;
}

function renderLiveExitPanel(data) {
  const q = data.quant || {};
  const p = q.price || {};
  const ind = q.indicators || {};
  const inst = data.institutional || q.institutional || {};
  const ss = data.sell_signal || data.risk?.sell_signal || {};
  const curr = data.currency || q.currency || "USD";

  const sellScore = ss.sell_score ?? data.score_venda ?? data.scores?.take_profit ?? 0;
  const color = sellColor(sellScore);
  const isPeak = sellScore >= 70;
  const targetMean = inst.target_mean_price ?? data.target_mean_price;
  const targetHigh = inst.target_high_price ?? data.target_high_price;
  const upside = inst.institutional_upside_pct ?? data.institutional_upside_pct;
  const upsideCls =
    upside !== null && upside !== undefined ? (upside <= 0 ? "num-neg" : upside <= 6 ? "num-warn" : "num-pos") : "";
  const statusBadgeCls =
    sellScore >= 75 ? "status-cautela" : sellScore >= 55 ? "status-monitorar" : "status-foco_estudo";

  const bdComps = ss.breakdown?.components || [];
  const breakdownHtml = bdComps.length
    ? `
      <details class="breakdown-box">
        <summary>Transparent Memory — Exit Score (${sellScore}/100)</summary>
        <table class="breakdown-table">
          <thead><tr><th>Criteria</th><th>Pts</th><th>Observed</th><th>Rationale</th></tr></thead>
          <tbody>
            ${bdComps
              .map(
                (c) => `
              <tr>
                <td><strong>${escapeHtml(c.component)}</strong></td>
                <td style="color:${color}; font-weight:700;">${c.points}/${c.max_points}</td>
                <td><code>${escapeHtml(c.observed_value ?? "—")}</code></td>
                <td class="muted">${escapeHtml(c.reason)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </details>`
    : "";

  const signalsList = ss.signals || [];
  const signalsHtml = signalsList.length
    ? `
      <div class="parecer-box parecer-risk">
        <h4>Profit-Taking / Exhaustion Signals</h4>
        <ul>${signalsList.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>
      </div>`
    : "";

  return `
    <div class="exit-card ${isPeak ? "is-peak" : ""}">
      <div class="horizon-card-top">
        <div class="rank-and-title">
          <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
            <span class="status-badge ${statusBadgeCls}">EXIT RADAR · ${escapeHtml(ss.status_label || "Take Profit")}</span>
            <span class="chip">Wall Street Consensus: <strong>${escapeHtml(inst.recommendation_label || "No Consensus")}</strong>${inst.analyst_count ? ` (${inst.analyst_count} analysts)` : ""}</span>
          </div>
          <h3 style="margin:8px 0 2px; font-size:1.05rem;">Exhaustion / Profit-Taking Level</h3>
          <div class="muted" style="font-size:0.8rem;">
            Quantitative cross-check of Current Price, Institutional Target (12m), RSI (14), and stretch vs SMA 20.
          </div>
        </div>

        <div class="score-gauge-block">
          <div class="conviction-gauge" style="background: conic-gradient(${color} ${sellScore * 3.6}deg, #213047 0deg);">
            <div class="conviction-gauge-inner">
              <span class="conviction-score-giant" style="color:${color};">${sellScore}</span>
              <span class="conviction-score-sub">Exit / 100</span>
            </div>
          </div>
        </div>
      </div>

      <div class="exhaustion-wrap">
        <div class="exhaustion-head">
          <span><strong>Exhaustion / Overextension Level</strong></span>
          <strong style="color:${color};">${sellScore}%</strong>
        </div>
        <div class="exhaustion-track">
          <div class="exhaustion-fill" style="width:${Math.min(100, Math.max(4, sellScore))}%; background:${exhaustionBarGradient(sellScore)};"></div>
        </div>
      </div>

      <div class="inst-compare-strip">
        <div class="mini-metric">
          <span>Current Price (${curr})</span>
          <strong>${fmtMoney(p.last, curr)}</strong>
        </div>
        <div class="mini-metric">
          <span>Institutional Target (12m)</span>
          <strong style="color:var(--accent);">${targetMean !== null && targetMean !== undefined ? fmtMoney(targetMean, curr) : "No target"}</strong>
        </div>
        <div class="mini-metric">
          <span>Institutional Upside</span>
          <strong class="${upsideCls}">${upside !== null && upside !== undefined ? fmtSignedPct(upside) : "No target"}</strong>
        </div>
      </div>

      <div class="mini-metrics">
        <div class="mini-metric"><span>Inst. High Target</span><strong>${targetHigh !== null && targetHigh !== undefined ? fmtMoney(targetHigh, curr) : "—"}</strong></div>
        <div class="mini-metric"><span>RSI (14)</span><strong class="${ind.rsi_14 >= 70 ? "num-neg" : ind.rsi_14 >= 64 ? "num-warn" : ""}">${fmtNumber(ind.rsi_14, 1)}</strong></div>
        <div class="mini-metric"><span>Stretch vs SMA 20</span><strong class="${ss.stretch_vs_sma20_pct >= 6 ? "num-neg" : ""}">${fmtSignedPct(ss.stretch_vs_sma20_pct)}</strong></div>
        <div class="mini-metric"><span>52w High Dist.</span><strong>${fmtSignedPct(p.distance_from_high_52w_pct)}</strong></div>
      </div>

      ${signalsHtml}
      ${breakdownHtml}

      <div class="exit-warning-box">
        <strong>Educational Notice:</strong> Markets can remain irrational longer than expected. Use these zones as references for staged risk management.
      </div>
    </div>`;
}

/* ================= INTERACTIVE TRADINGVIEW CHART ================= */
function toTradingViewSymbol(rawTicker, market = "") {
  const clean = String(rawTicker || "").trim().toUpperCase();
  const mkt = String(market || "").trim().toUpperCase();
  if (!clean) return "AMEX:SPY";

  if (clean.endsWith("-USD") || mkt === "CRYPTO") {
    const base = clean.replace(/-USD$/i, "");
    const binanceBase = base === "MATIC" ? "POL" : base;
    return `BINANCE:${binanceBase}USDT`;
  }
  // US Equities & ETFs (e.g. AAPL, NVDA, SPY, QQQ)
  return clean.replace("-", ".");
}

function mountTradingViewWidget(ticker, market = "", containerId = "tradingview-modal-container") {
  const container = document.getElementById(containerId);
  if (!container) return;

  const formattedSymbol = toTradingViewSymbol(ticker, market);
  container.innerHTML = "";

  if (typeof TradingView === "undefined" || typeof TradingView.widget !== "function") {
    container.innerHTML = `<div class="muted" style="padding:24px; text-align:center;">Interactive chart temporarily unavailable. Check your connection and try again.</div>`;
    return;
  }

  new TradingView.widget({
    autosize: true,
    symbol: formattedSymbol,
    interval: "D",
    timezone: "America/New_York",
    theme: "dark",
    style: "1",
    locale: "en",
    enable_publishing: false,
    hide_top_toolbar: false,
    save_image: false,
    container_id: containerId,
  });
}

/* ================= MASTER-DETAIL MODAL ================= */
function fmtMarketCap(val, currency = "USD") {
  if (val === null || val === undefined || Number.isNaN(Number(val)) || Number(val) <= 0) return "N/A";
  const n = Number(val);
  const prefix = "$";
  if (n >= 1e12) return `${prefix}${(n / 1e12).toFixed(2)}T`;
  if (n >= 1e9) return `${prefix}${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `${prefix}${(n / 1e6).toFixed(1)}M`;
  return fmtMoney(n, currency);
}

let _activeModalData = null;
let _activeModalHorizon = "curto_prazo";
let _activeModalChartDays = 90;

function syncModalMediumTermUI(isCryptoModal) {
  const modalBtnMedio = document.getElementById("modal-btn-medio");
  if (modalBtnMedio) {
    modalBtnMedio.style.display = "inline-flex";
    modalBtnMedio.classList.remove("hidden");
    modalBtnMedio.disabled = Boolean(isCryptoModal);
    modalBtnMedio.classList.toggle("is-disabled-crypto", Boolean(isCryptoModal));
    modalBtnMedio.setAttribute("aria-disabled", String(Boolean(isCryptoModal)));
    if (isCryptoModal) {
      modalBtnMedio.title = CRYPTO_MEDIO_TOOLTIP;
      modalBtnMedio.setAttribute("data-tooltip", CRYPTO_MEDIO_TOOLTIP);
    } else {
      modalBtnMedio.removeAttribute("title");
      modalBtnMedio.removeAttribute("data-tooltip");
    }
  }
  document.querySelectorAll(".btn-modal-h[data-h='medio_prazo']").forEach((btn) => {
    btn.style.display = "inline-flex";
    btn.classList.remove("hidden");
    btn.disabled = Boolean(isCryptoModal);
    btn.classList.toggle("is-disabled-crypto", Boolean(isCryptoModal));
    btn.setAttribute("aria-disabled", String(Boolean(isCryptoModal)));
    if (isCryptoModal) {
      btn.title = CRYPTO_MEDIO_TOOLTIP;
    } else {
      btn.removeAttribute("title");
    }
  });
  const modalScoreMedio = document.getElementById("modal-score-medio");
  if (modalScoreMedio) {
    modalScoreMedio.style.display = isCryptoModal ? "none" : "flex";
    modalScoreMedio.classList.toggle("hidden", isCryptoModal);
  }
}

function updateModalHorizon(horizonKey) {
  if (!_activeModalData) return;
  const isCryptoModal = isCryptoAsset(_activeModalData);
  if (isCryptoModal && horizonKey === "medio_prazo") {
    return;
  }
  const hKey = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(horizonKey) ? horizonKey : "curto_prazo";
  _activeModalHorizon = hKey;

  syncModalMediumTermUI(isCryptoModal);

  const vSlot = document.getElementById("modal-verdict-slot");
  if (vSlot) {
    vSlot.innerHTML = renderContextualVerdictBanner(_activeModalData, hKey);
  }
  const pillarsSlot = document.getElementById("modal-pillars-slot");
  if (pillarsSlot) {
    pillarsSlot.innerHTML = renderPillarsBlock(_activeModalData, hKey);
  }
  const memoriaSlot = document.getElementById("modal-memoria-slot");
  if (memoriaSlot) {
    memoriaSlot.innerHTML = renderMemoriaTransparenteBlock(_activeModalData, hKey);
  }
  document.querySelectorAll(".btn-modal-h").forEach((b) => {
    const isAct = b.dataset.h === hKey;
    b.classList.toggle("btn-primary", isAct);
    b.classList.toggle("btn-ghost", !isAct);
  });
}

function closeAssetModal() {
  const modal = document.getElementById("asset-modal");
  if (!modal) return;
  clearRefreshCountdown("modal");
  modal.classList.add("hidden");
  document.body.classList.remove("modal-open");
  _activeModalData = null;
  const tvContainer = document.getElementById("tradingview-modal-container");
  if (tvContainer) tvContainer.innerHTML = "";
  const tvSymEl = document.getElementById("modal-tv-symbol");
  if (tvSymEl) tvSymEl.textContent = "—";
  const badgeEl = document.getElementById("modal-ticker-badge");
  if (badgeEl) badgeEl.textContent = "—";
  const cryptoBanner = document.getElementById("modal-crypto-warning-banner");
  if (cryptoBanner) cryptoBanner.classList.add("hidden");
  const fallbackBanner = document.getElementById("modal-fallback-banner");
  if (fallbackBanner) {
    fallbackBanner.classList.add("hidden");
    fallbackBanner.innerHTML = "";
  }
  const refreshBadge = document.getElementById("modal-refresh-badge");
  if (refreshBadge) {
    refreshBadge.classList.add("hidden");
    refreshBadge.textContent = "";
  }
  if (typeof window.resetAssetServicesModal === "function") {
    window.resetAssetServicesModal("");
  }
}

async function openAssetModal(rawTicker) {
  const ticker = String(rawTicker || "").trim().toUpperCase();
  const modal = document.getElementById("asset-modal");
  const loadingEl = document.getElementById("modal-loading-state");
  const bodyEl = document.getElementById("modal-content-body");
  if (!ticker || !modal || !loadingEl || !bodyEl) return;

  if (typeof window.resetAssetServicesModal === "function") {
    window.resetAssetServicesModal(ticker);
  }

  // Immediately open modal in loading state
  modal.classList.remove("hidden");
  document.body.classList.add("modal-open");
  loadingEl.innerHTML = `
    <div class="spinner" aria-hidden="true"></div>
    <div>
      <strong id="modal-loading-title" style="font-size:0.95rem;">Loading full analysis for ${escapeHtml(ticker)}…</strong>
      <div class="muted" style="font-size:0.8rem;">Fetching live quote, multiples, technical zones, and chart…</div>
    </div>`;
  loadingEl.classList.remove("hidden");
  bodyEl.classList.add("hidden");

  try {
    const isCryptoInitial = ticker.endsWith("-USD");
    let defaultH = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)
      ? state.activeTab
      : state.searchHorizon || "curto_prazo";
    if (isCryptoInitial && defaultH === "medio_prazo") {
      defaultH = "curto_prazo";
    }
    _activeModalChartDays = defaultH === "curto_prazo" ? 30 : defaultH === "longo_prazo" ? 365 : 90;
    const resp = await fetchWithTimeout(
      `${API_ANALYZE_BASE}/${encodeURIComponent(ticker)}?chart_days=${_activeModalChartDays}&horizon=${encodeURIComponent(defaultH)}&t=${Date.now()}`,
      { cache: "no-store" }
    );
    if (!resp.ok) {
      const msg = await extractApiErrorMessage(resp, API_ASSET_FALLBACK_MSG);
      const httpErr = new Error(msg);
      httpErr.status = resp.status;
      httpErr.friendlyMessage = msg;
      throw httpErr;
    }
    const data = await resp.json();
    if (data.status !== "ok") {
      throw new Error(data.message || `Asset ${ticker} not found.`);
    }

    _activeModalData = data;
    if (data.ticker) {
      state.globalCache[data.ticker.toUpperCase()] = data;
      syncAssetScoresAcrossViews(data);
    }

    const curr = data.currency || data.quant?.currency || "USD";
    const mktCfg = getMarketCfg(data.market || "US");
    const profile = data.company_profile || data.quant?.company_profile || {};
    const officialName = data.longName || profile.long_name || data.name || data.ticker;
    const p = data.quant?.price || {};
    const ta = data.tactical_advice || data.tactical_zones || {};
    const lastPrice = p.last ?? ta.last_price;
    const deltaPct = p.daily_change_pct;
    const scores = data.scores || {};
    const sellScore = data.score_venda ?? scores.take_profit ?? data.sell_signal?.sell_score ?? 0;

    // 1. Header
    document.getElementById("modal-ticker-badge").textContent = data.ticker;
    document.getElementById("modal-market-badge").textContent = `${mktCfg.badgePrefix} · LIVE`;
    document.getElementById("modal-asset-title").textContent = officialName;
    document.getElementById("modal-price").textContent = fmtMoney(lastPrice, curr);
    const deltaEl = document.getElementById("modal-delta");
    deltaEl.textContent = `Day: ${fmtSignedPct(deltaPct)}`;
    deltaEl.className = "live-price-delta " + (deltaPct > 0 ? "num-pos" : deltaPct < 0 ? "num-neg" : "");
    document.getElementById("modal-updated").textContent = `Updated: ${fmtDateTime(data.analyzed_at)}`;
    const isCryptoModal = isCryptoAsset(data);
    startRefreshCountdown("modal-refresh-badge", data.refresh_metadata, isCryptoModal, "modal");

    const fallbackMsg = getFallbackCacheMessage(data);
    const modalFallbackEl = document.getElementById("modal-fallback-banner");
    if (modalFallbackEl) {
      if (fallbackMsg) {
        modalFallbackEl.innerHTML = `<span class="fallback-cache-tag">CACHE FALLBACK</span><span>${escapeHtml(fallbackMsg)}</span>`;
        modalFallbackEl.classList.remove("hidden");
      } else {
        modalFallbackEl.classList.add("hidden");
        modalFallbackEl.innerHTML = "";
      }
    }

    const starSlot = document.getElementById("modal-star-slot");
    starSlot.innerHTML = renderStarButton(data.ticker);
    wireStarButtons(starSlot);

    const simBtn = document.getElementById("modal-btn-sim");
    simBtn.onclick = () => {
      closeAssetModal();
      state.activeTab = "simulator";
      applyTabVisibility();
      const inputEl = document.getElementById("sim-ticker-input");
      if (inputEl) {
        inputEl.value = data.ticker;
        hideAutocomplete();
        runInteractiveSimulation();
      }
      document.getElementById("section-simulator")?.scrollIntoView({ behavior: "smooth" });
    };

    // 2. Crypto methodological banner (when applicable)
    const modalCryptoBanner = document.getElementById("modal-crypto-warning-banner");
    if (modalCryptoBanner) {
      modalCryptoBanner.classList.toggle("hidden", !isCryptoModal);
    }

    // 3. Quant Score + Engine Indicators + 5 Pillars + Transparent Memory + Tactical Zones
    const engineScoresSlot = document.getElementById("modal-engine-scores-slot");
    if (engineScoresSlot) {
      engineScoresSlot.innerHTML = renderEngineScoresBlock(data);
    }
    const scoresStripEl = document.getElementById("modal-scores-strip");
    const canonicalCurto = scores.curto_prazo ?? data.risk?.horizons?.curto_prazo?.score ?? null;
    const canonicalMedio = scores.medio_prazo ?? data.risk?.horizons?.medio_prazo?.score ?? null;
    const canonicalLongo = scores.longo_prazo ?? data.risk?.horizons?.longo_prazo?.score ?? null;
    if (scoresStripEl) {
      scoresStripEl.innerHTML = `
        <div class="mini-metric" data-score-horizon="curto_prazo"><span>Short Term</span><strong style="color:${scoreColor(canonicalCurto ?? 0)};">${canonicalCurto ?? "—"}/100</strong></div>
        <div id="modal-score-medio" class="mini-metric" data-score-horizon="medio_prazo"><span>Medium Term</span><strong style="color:${scoreColor(canonicalMedio ?? 0)};">${canonicalMedio ?? "—"}/100</strong></div>
        <div class="mini-metric" data-score-horizon="longo_prazo"><span>Long Term</span><strong style="color:${scoreColor(canonicalLongo ?? 0)};">${canonicalLongo ?? "—"}/100</strong></div>
        <div class="mini-metric" data-score-horizon="take_profit"><span>Exit (Top)</span><strong style="color:${sellColor(sellScore)};">${sellScore}/100</strong></div>
      `;
    }
    syncModalMediumTermUI(isCryptoModal);
    updateModalHorizon(isCryptoModal && defaultH === "medio_prazo" ? "curto_prazo" : defaultH);

    const tacticalSlot = document.getElementById("modal-tactical-slot");
    if (tacticalSlot) tacticalSlot.innerHTML = renderTacticalZonesBlock(ta);
    const exitSlot = document.getElementById("modal-exit-slot");
    if (exitSlot) exitSlot.innerHTML = renderLiveExitPanel(data);

    // 5. Exibe o corpo do modal ANTES de montar o TradingView para garantir largura/altura reais
    const tvSymbol = toTradingViewSymbol(data.ticker, data.market);
    document.getElementById("modal-tv-symbol").textContent = tvSymbol;
    loadingEl.classList.add("hidden");
    bodyEl.classList.remove("hidden");
    applyViewMode(bodyEl);

    requestAnimationFrame(() => {
      setTimeout(() => {
        mountTradingViewWidget(data.ticker, data.market, "tradingview-modal-container");
      }, 40);
    });
  } catch (err) {
    if (isTimeoutOrServerError(err)) {
      renderApiErrorState(loadingEl, err);
    } else {
      const errMsg = getFriendlyErrorMessage(err, API_ASSET_FALLBACK_MSG);
      loadingEl.querySelectorAll(".spinner").forEach((sp) => sp.remove());
      loadingEl.innerHTML = `
        <div class="card" style="width:100%; border-color: rgba(239, 68, 68, 0.5);">
          <strong style="color:#FCA5A5;">Could not load ${escapeHtml(ticker)}</strong>
          <p class="muted" style="margin:6px 0 0; font-size:0.86rem;">${escapeHtml(errMsg)}</p>
        </div>`;
    }
  }
}

window.openAssetModal = openAssetModal;
window.closeAssetModal = closeAssetModal;

function updateLiveSearchHorizonView(data, horizonKey) {
  const sec = document.getElementById("ondemand-result-section");
  if (!sec || !data) return;
  const isCryptoLive = isCryptoAsset(data);
  if (isCryptoLive && horizonKey === "medio_prazo") {
    return;
  }
  const hKey = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(horizonKey) ? horizonKey : "curto_prazo";
  state.searchHorizon = hKey;

  const verdictSlot = document.getElementById("live-verdict-slot");
  if (verdictSlot) {
    verdictSlot.innerHTML = renderContextualVerdictBanner(data, hKey);
  }
  const pillarsSlot = document.getElementById("live-pillars-slot");
  if (pillarsSlot) {
    pillarsSlot.innerHTML = renderPillarsBlock(data, hKey);
  }
  const memoriaSlot = document.getElementById("live-memoria-slot");
  if (memoriaSlot) {
    memoriaSlot.innerHTML = renderMemoriaTransparenteBlock(data, hKey);
  }

  const horizonSlot = document.getElementById("live-horizon-slot");
  if (horizonSlot) {
    horizonSlot.innerHTML = renderSingleHorizonCard(data, hKey, null, false, false);
    wireSimulateButtons(horizonSlot);
    wireStarButtons(horizonSlot);
    applyViewMode(horizonSlot);
  }

  sec.querySelectorAll(".btn-live-h").forEach((b) => {
    if (b.dataset.h === "medio_prazo") {
      b.style.display = "inline-flex";
      b.classList.remove("hidden");
      b.disabled = isCryptoLive;
      b.classList.toggle("is-disabled-crypto", isCryptoLive);
      b.setAttribute("aria-disabled", String(isCryptoLive));
      if (isCryptoLive) {
        b.title = CRYPTO_MEDIO_TOOLTIP;
      } else {
        b.removeAttribute("title");
      }
    }
    const isAct = b.dataset.h === hKey;
    b.classList.toggle("btn-primary", isAct);
    b.classList.toggle("btn-ghost", !isAct);
  });
}

function renderLiveAnalysisCard(data) {
  const sec = document.getElementById("ondemand-result-section");
  const isCryptoLive = isCryptoAsset(data);
  let horizonKey = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.searchHorizon)
    ? state.searchHorizon
    : "curto_prazo";
  if (isCryptoLive && horizonKey === "medio_prazo") {
    horizonKey = "curto_prazo";
    state.searchHorizon = "curto_prazo";
  }
  const curr = data.currency || data.quant?.currency || "USD";
  const mktCfg = getMarketCfg(data.market || "US");
  const tacticalAdvice = data.tactical_advice || data.tactical_zones;
  const p = data.quant?.price || {};
  const lastPrice = p.last ?? tacticalAdvice?.last_price;
  const deltaPct = p.daily_change_pct;
  const deltaCls = deltaPct > 0 ? "num-pos" : deltaPct < 0 ? "num-neg" : "";
  const tvSymbol = toTradingViewSymbol(data.ticker, data.market);

  const fundLive = data.quant?.fundamentals || {};
  const fairLive = data.quant?.fair_price || {};
  const fmtXLive = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : `${Number(v).toFixed(2)}x`);
  const fmtPLive = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : `${Number(v).toFixed(2)}%`);
  const hasFundLive = !isCryptoLive && [fundLive.p_l, fundLive.p_vp, fundLive.div_yield_pct, fundLive.roe_pct].some((v) => v !== null && v !== undefined && !Number.isNaN(Number(v)));

  const liveFundamentalsHtml = hasFundLive
    ? `
      <div class="fundamentals-card" style="padding:10px 12px;">
        <div class="fundamentals-header">
          <h3 style="margin:0; font-size:0.86rem;">Fundamentals</h3>
          <span class="muted" style="font-size:0.7rem;">Multiples (${escapeHtml(curr)})</span>
        </div>
        <div class="fundamentals-sidebar-grid">
          <div class="fund-kpi"><span class="fund-kpi-label">P/E</span><strong class="fund-kpi-val">${fmtXLive(fundLive.p_l)}</strong></div>
          <div class="fund-kpi"><span class="fund-kpi-label">P/B</span><strong class="fund-kpi-val">${fmtXLive(fundLive.p_vp)}</strong></div>
          <div class="fund-kpi"><span class="fund-kpi-label">DY 12m</span><strong class="fund-kpi-val">${fmtPLive(fundLive.div_yield_pct)}</strong></div>
          <div class="fund-kpi"><span class="fund-kpi-label">ROE</span><strong class="fund-kpi-val">${fmtPLive(fundLive.roe_pct)}</strong></div>
          <div class="fund-kpi"><span class="fund-kpi-label">Net Margin</span><strong class="fund-kpi-val">${fmtPLive(fundLive.net_margin_pct)}</strong></div>
          <div class="fund-kpi"><span class="fund-kpi-label">Fair Price</span><strong class="fund-kpi-val">${fairLive.estimated_fair_price ? fmtMoney(fairLive.estimated_fair_price, curr) : "—"}</strong></div>
        </div>
      </div>`
    : "";

  // FMP layout in 2-column grid: chart on the left | institutional verdict + fundamentals on the right
  sec.innerHTML = `
    <div class="card" style="border-color: #2563EB;">
      <!-- COMPACT HEADER -->
      ${renderFallbackCacheBanner(data)}
      <div class="live-header-bar">
        <div>
          <span class="role-badge role-janela">LIVE · ${escapeHtml(mktCfg.badgePrefix)}</span>
          <h2 style="margin:2px 0; display:flex; align-items:center; flex-wrap:wrap; gap:6px;">
            <span>${escapeHtml(data.ticker)} — ${escapeHtml(data.longName || data.name)}</span>
            ${renderStarButton(data.ticker)}
          </h2>
          <div class="live-price-hero">
            <strong class="live-price-value">${fmtMoney(lastPrice, curr)}</strong>
            <span class="live-price-delta ${deltaCls}">${fmtSignedPct(deltaPct)}</span>
            <span class="muted" style="font-size:0.74rem;">${escapeHtml(fmtDateTime(data.analyzed_at))}</span>
          </div>
        </div>
        <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
          <button class="btn btn-sm ${horizonKey === "curto_prazo" ? "btn-primary" : "btn-ghost"} btn-live-h" data-h="curto_prazo" type="button">Short</button>
          <button id="live-btn-medio" class="btn btn-sm ${horizonKey === "medio_prazo" ? "btn-primary" : "btn-ghost"} btn-live-h" data-h="medio_prazo" type="button">Medium</button>
          <button class="btn btn-sm ${horizonKey === "longo_prazo" ? "btn-primary" : "btn-ghost"} btn-live-h" data-h="longo_prazo" type="button">Long</button>
          <button class="btn btn-sm btn-detalhes" onclick="openAssetModal('${escapeHtml(data.ticker)}')" type="button">
            Full Terminal
          </button>
          <button class="btn btn-action btn-sm btn-open-sim" data-ticker="${escapeHtml(data.ticker)}" data-market="${escapeHtml(data.market || state.activeMarket)}" type="button">
            Simulate Investment
          </button>
        </div>
      </div>

      <!-- FMP GRID: CHART ON THE LEFT | INSTITUTIONAL VERDICT & FUNDAMENTALS ON THE SIDE -->
      <div class="live-fmp-grid">
        <div class="tv-chart-shell">
          <div class="tv-chart-meta">
            <span><strong>Chart</strong> · Candlestick</span>
            <code>${escapeHtml(tvSymbol)}</code>
          </div>
          <div id="tradingview-widget-container" style="height: 410px; width: 100%; border-radius: 4px; overflow: hidden;"></div>
        </div>

        <div class="live-side-stack">
          <div id="live-verdict-slot">${renderContextualVerdictBanner(data, horizonKey)}</div>
          ${renderEngineScoresBlock(data)}
          <div id="live-pillars-slot">${renderPillarsBlock(data, horizonKey)}</div>
          ${liveFundamentalsHtml}
        </div>
      </div>

      <!-- TRANSPARENT MEMORY (SEC COMPLIANCE) -->
      <div id="live-memoria-slot" class="mt-16">${renderMemoriaTransparenteBlock(data, horizonKey)}</div>

      <!-- TACTICAL ZONES, EXIT RADAR AND DETAILS -->
      <div class="mt-16">${renderTacticalZonesBlock(tacticalAdvice)}</div>
      <div class="mt-16 advanced-only">${renderLiveExitPanel(data)}</div>
      <div id="live-horizon-slot" class="mt-16 advanced-only">
        ${renderSingleHorizonCard(data, horizonKey, null, false, false)}
      </div>
    </div>`;

  // Visually disable the "Medium Term" button for Crypto with a short tooltip
  const liveBtnMedio = sec.querySelector("#live-btn-medio, .btn-live-h[data-h='medio_prazo']");
  if (liveBtnMedio) {
    liveBtnMedio.style.display = "inline-flex";
    liveBtnMedio.classList.remove("hidden");
    liveBtnMedio.disabled = isCryptoLive;
    liveBtnMedio.classList.toggle("is-disabled-crypto", isCryptoLive);
    liveBtnMedio.setAttribute("aria-disabled", String(isCryptoLive));
    if (isCryptoLive) {
      liveBtnMedio.title = CRYPTO_MEDIO_TOOLTIP;
      liveBtnMedio.setAttribute("data-tooltip", CRYPTO_MEDIO_TOOLTIP);
    } else {
      liveBtnMedio.removeAttribute("title");
      liveBtnMedio.removeAttribute("data-tooltip");
    }
  }

  sec.classList.remove("hidden");
  requestAnimationFrame(() => {
    mountTradingViewWidget(data.ticker, data.market, "tradingview-widget-container");
  });
  wireSimulateButtons(sec);
  wireStarButtons(sec);
  applyViewMode(sec);

  sec.querySelectorAll(".btn-live-h").forEach((b) => {
    b.addEventListener("click", () => {
      // Update verdict and details instantly without reloading the TradingView iframe
      updateLiveSearchHorizonView(data, b.dataset.h);
    });
  });
}

/* ================= MINHA WATCHLIST (FAVORITOS EM TEMPO REAL VIA /api/analyze) ================= */
function renderWatchlistCard(ticker, data) {
  if (!data || data.status === "loading") {
    return `
      <article class="watchlist-card">
        <div class="horizon-card-top">
          <div style="display:flex; align-items:center; gap:6px;">
            <span class="ticker-title">${escapeHtml(ticker)}</span>
            ${renderStarButton(ticker)}
          </div>
          <div class="spinner" aria-hidden="true"></div>
        </div>
        <div class="muted" style="font-size:0.86rem;">Fetching live data for <strong>${escapeHtml(ticker)}</strong>…</div>
      </article>`;
  }

  if (data.status !== "ok") {
    const bodyHtml = data.isTimeoutOrServerError
      ? API_ERROR_STATE_HTML
      : `<p class="muted" style="margin:0; font-size:0.85rem;">${escapeHtml(data.message || API_FRIENDLY_ERROR_MSG)}</p>`;
    return `
      <article class="watchlist-card" style="border-color: rgba(248, 113, 113, 0.5);">
        <div class="horizon-card-top">
          <div style="display:flex; align-items:center; gap:6px;">
            <span class="ticker-title">${escapeHtml(ticker)}</span>
            ${renderStarButton(ticker)}
          </div>
          <span class="status-badge status-cautela">Unavailable</span>
        </div>
        ${bodyHtml}
      </article>`;
  }

  const curr = data.currency || data.quant?.currency || "USD";
  const p = data.quant?.price || {};
  const ta = data.tactical_advice || data.tactical_zones || {};
  const buyZone = ta.buy_zone || {};
  const sellZone = ta.sell_zone || ta.resistance_zone || {};
  const scores = data.scores || {};
  const inst = data.institutional || data.quant?.institutional || {};
  const ss = data.sell_signal || data.risk?.sell_signal || {};
  const sellScore = ss.sell_score ?? data.score_venda ?? scores.take_profit ?? 0;
  const sellCol = sellColor(sellScore);
  const upside = inst.institutional_upside_pct ?? data.institutional_upside_pct;

  const isCryptoWl = isCryptoAsset(data);
  let wlHorizon = ["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.searchHorizon)
    ? state.searchHorizon
    : "curto_prazo";
  if (isCryptoWl && wlHorizon === "medio_prazo") {
    wlHorizon = "curto_prazo";
  }

  return `
    <article class="watchlist-card">
      ${renderContextualVerdictBanner(data, wlHorizon)}

      <div class="horizon-card-top">
        <div class="rank-and-title">
          <div style="display:flex; align-items:center; flex-wrap:wrap; gap:4px;">
            <span class="rank-badge">${escapeHtml(data.market || curr)}</span>
            <span class="ticker-title">${escapeHtml(data.ticker)}</span>
            ${renderStarButton(data.ticker)}
          </div>
          <div class="asset-sub">
            ${escapeHtml(data.name)} · Sector: <strong>${escapeHtml(data.sector || "Other")}</strong> · Updated: <strong>${escapeHtml(fmtDateTime(data.analyzed_at))}</strong>
          </div>
          <div style="margin-top:8px; display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
            <button class="btn btn-sm btn-detalhes" onclick="openAssetModal('${escapeHtml(data.ticker)}')" type="button">
              View Full Analysis
            </button>
            <button class="btn btn-ghost btn-sm btn-open-sim" data-ticker="${escapeHtml(data.ticker)}" data-market="${escapeHtml(data.market || state.activeMarket)}" type="button">
              Simulate Investment
            </button>
          </div>
        </div>
      </div>

      <div class="tactical-prices-hero three-cols">
        <div class="tactical-price-pill pill-price">
          <span>CURRENT PRICE (${escapeHtml(curr)})</span>
          <strong>${fmtMoney(ta.last_price ?? p.last, curr)}</strong>
          <small>Day: ${fmtSignedPct(p.daily_change_pct)}</small>
        </div>
        <div class="tactical-price-pill pill-buy">
          <span>IDEAL BUY ZONE</span>
          <strong>${escapeHtml(buyZone.label || "—")}</strong>
          <small>${escapeHtml(ta.status === "ok" ? (buyZone.basis || "Bollinger/Fib Support") : "Limited history")}</small>
        </div>
        <div class="tactical-price-pill pill-sell">
          <span>SELL ZONE (TARGET)</span>
          <strong>${escapeHtml(sellZone.label || "—")}</strong>
          <small>Tactical target: ${fmtSignedPct(ta.upside_to_target_pct)}</small>
        </div>
      </div>

      <div class="advanced-only">
        <div class="watchlist-scores-strip">
          <div class="mini-metric"><span>Short Term</span><strong style="color:${scoreColor(scores.curto_prazo ?? 0)};">${scores.curto_prazo ?? "—"}/100</strong></div>
          ${
            String(data.ticker || "").toUpperCase().endsWith("-USD")
              ? ""
              : `<div class="mini-metric"><span>Medium Term</span><strong style="color:${scoreColor(scores.medio_prazo ?? 0)};">${scores.medio_prazo ?? "—"}/100</strong></div>`
          }
          <div class="mini-metric"><span>Long Term</span><strong style="color:${scoreColor(scores.longo_prazo ?? 0)};">${scores.longo_prazo ?? "—"}/100</strong></div>
          <div class="mini-metric"><span>Exit (Top)</span><strong style="color:${sellCol};">${sellScore}/100</strong></div>
        </div>

        <div class="exhaustion-wrap mt-16">
          <div class="exhaustion-head">
            <span><strong>Exhaustion / Inst. Target:</strong> ${inst.target_mean_price ? fmtMoney(inst.target_mean_price, curr) : "No target"} (${upside !== null && upside !== undefined ? fmtSignedPct(upside) : "—"})</span>
            <strong style="color:${sellCol};">${sellScore}%</strong>
          </div>
          <div class="exhaustion-track">
            <div class="exhaustion-fill" style="width:${Math.min(100, Math.max(4, sellScore))}%; background:${exhaustionBarGradient(sellScore)};"></div>
          </div>
        </div>
      </div>
    </article>`;
}

function renderWatchlistLockedState(grid, statusEl) {
  state.watchlist = [];
  state.watchlistData = {};
  state.watchlistLoading = false;
  syncAllStarButtons();

  if (statusEl) {
    statusEl.textContent = "Access restricted to logged-in users";
  }
  if (!grid) return;
  grid.innerHTML = "";
  grid.innerHTML = `
    <div
      class="card watchlist-empty-card"
      style="
        background: rgba(15, 23, 42, 0.72);
        backdrop-filter: blur(18px);
        -webkit-backdrop-filter: blur(18px);
        border: 1px solid rgba(56, 189, 248, 0.28);
        box-shadow: 0 18px 44px rgba(0, 0, 0, 0.45);
        padding: 32px 24px;
        text-align: center;
      "
    >
      <div style="font-size:2.1rem; line-height:1;">🔒</div>
      <h3 style="margin:6px 0 4px;">Protected Watchlist &amp; VIP Alerts</h3>
      <p class="muted" style="margin:0; max-width:520px; font-size:0.92rem; line-height:1.55;">
        🔒 Log in or sign up to create your personalized Watchlist and receive VIP alerts.
      </p>
      <div style="margin-top:12px;">
        <button class="btn btn-primary" type="button" onclick="openAuthModal('login')">
          Sign In / Sign Up
        </button>
      </div>
    </div>`;
}

function renderWatchlistGrid() {
  const grid = document.getElementById("watchlist-grid");
  const statusEl = document.getElementById("watchlist-status");
  if (!getSavedUserEmail()) {
    renderWatchlistLockedState(grid, statusEl);
    return;
  }
  if (!grid) return;

  const list = state.watchlist;
  updateWatchlistCountBadge();

  if (!list.length) {
    if (statusEl) statusEl.textContent = "0 saved assets";
    grid.innerHTML = `
      <div class="card watchlist-empty-card">
        <div style="font-size:2rem; color:#fbbf24;">☆</div>
        <h3 style="margin:0;">Your Watchlist is empty</h3>
        <p class="muted" style="margin:0; max-width:520px; font-size:0.88rem;">
          Click the star (<strong>☆</strong>) next to any asset in the Radar or On-Demand Search to save it to your account and enable the <strong>24/7 VIP Alerts Engine</strong>.
        </p>
        <div class="watchlist-quick-chips">
          <span class="muted" style="font-size:0.78rem; align-self:center;">Quick suggestions:</span>
          <button class="day-chip btn-quick-star" data-ticker="AAPL" type="button">+ ★ AAPL</button>
          <button class="day-chip btn-quick-star" data-ticker="NVDA" type="button">+ ★ NVDA</button>
          <button class="day-chip btn-quick-star" data-ticker="SPY" type="button">+ ★ SPY</button>
          <button class="day-chip btn-quick-star" data-ticker="BTC-USD" type="button">+ ★ BTC-USD</button>
        </div>
      </div>`;
    grid.querySelectorAll(".btn-quick-star").forEach((b) => {
      b.addEventListener("click", () => toggleWatchlist(b.dataset.ticker));
    });
    return;
  }

  grid.innerHTML = list.map((ticker) => renderWatchlistCard(ticker, state.watchlistData[ticker])).join("");
  wireStarButtons(grid);
  wireSimulateButtons(grid);
  wireTacticalOpenButtons(grid);
  applyViewMode(grid);
}

async function renderWatchlist(forceRefresh = false) {
  const userEmail = getSavedUserEmail();
  const grid = document.getElementById("watchlist-grid");
  const statusEl = document.getElementById("watchlist-status");
  const refreshBtn = document.getElementById("btn-refresh-watchlist");

  // 1. ABSOLUTE SHIELD: if not logged in, clear the container, show a glassmorphism card and stop
  if (!userEmail) {
    renderWatchlistLockedState(grid, statusEl);
    return;
  }

  // 2. SINGLE SOURCE OF TRUTH: fetch the authenticated user's Watchlist (/api/watchlist?email=...&user_id=...)
  try {
    const uid = getSavedUserId();
    const qs = new URLSearchParams({ email: userEmail, t: String(Date.now()) });
    if (uid !== null) qs.set("user_id", String(uid));
    const wlResp = await fetchWithTimeout(`${API_WATCHLIST_URL}?${qs.toString()}`, { cache: "no-store" });
    if (wlResp.status === 401) {
      // Stale local session (e.g. account missing in DB) — clear immediately, leaving no ghost state
      logoutUserSession();
      return;
    }
    if (wlResp.ok) {
      const wlPayload = await wlResp.json();
      if (getSavedUserEmail() !== userEmail) {
        renderWatchlistLockedState(grid, statusEl);
        return;
      }
      if (wlPayload.user_id) {
        saveUserSession(userEmail, "", wlPayload.user_id);
      }
      const backendTickers = Array.isArray(wlPayload.tickers)
        ? [...new Set(wlPayload.tickers.map((t) => normalizeWatchlistTicker(t)).filter(Boolean))]
        : [];
      state.watchlist = backendTickers;
      // Remove from local cache any ticker no longer saved to the account
      Object.keys(state.watchlistData).forEach((k) => {
        if (!backendTickers.includes(k)) {
          delete state.watchlistData[k];
        }
      });
      syncAllStarButtons();
    }
  } catch (err) {
    console.warn("Error querying /api/watchlist:", err);
    if (isTimeoutOrServerError(err) && state.activeTab === "watchlist") {
      renderApiErrorState(grid);
      if (statusEl) statusEl.textContent = "Failed to load data.";
      return;
    }
  }

  if (getSavedUserEmail() !== userEmail) {
    renderWatchlistLockedState(grid, statusEl);
    return;
  }

  const list = [...state.watchlist];
  if (!list.length) {
    renderWatchlistGrid();
    return;
  }

  // If the user is not on the Watchlist tab now, just keep stars and counter in sync
  if (state.activeTab !== "watchlist" && !forceRefresh) {
    renderWatchlistGrid();
    return;
  }

  const targets = forceRefresh
    ? list
    : list.filter((t) => !state.watchlistData[t] || state.watchlistData[t].status !== "ok");
  targets.forEach((t) => {
    state.watchlistData[t] = { status: "loading" };
  });
  renderWatchlistGrid();

  if (!targets.length) {
    if (statusEl) statusEl.textContent = `${list.length} asset(s) up to date`;
    return;
  }

  if (state.watchlistLoading) return;
  state.watchlistLoading = true;
  if (refreshBtn) {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Updating…";
  }

  try {
    for (let i = 0; i < targets.length; i++) {
      if (getSavedUserEmail() !== userEmail) {
        renderWatchlistLockedState(grid, statusEl);
        return;
      }
      const ticker = targets[i];
      if (!isInWatchlist(ticker)) continue;
      if (statusEl) {
        statusEl.textContent = `Updating ${i + 1} of ${targets.length}: ${ticker}…`;
      }
      try {
        const resp = await fetchWithTimeout(`${API_ANALYZE_BASE}/${encodeURIComponent(ticker)}?t=${Date.now()}`, {
          cache: "no-store",
        });
        if (!resp.ok) {
      const msg = await extractApiErrorMessage(resp, API_ASSET_FALLBACK_MSG);
      const httpErr = new Error(msg);
      httpErr.status = resp.status;
      httpErr.friendlyMessage = msg;
      throw httpErr;
    }
        const payload = await resp.json();
        if (getSavedUserEmail() !== userEmail) {
          renderWatchlistLockedState(grid, statusEl);
          return;
        }
        state.watchlistData[ticker] = payload;
        if (payload.status === "ok" && payload.ticker) {
          state.globalCache[payload.ticker.toUpperCase()] = payload;
          state.globalCache[ticker.toUpperCase()] = payload;
          syncAssetScoresAcrossViews(payload);
        }
      } catch (err) {
        if (getSavedUserEmail() !== userEmail) {
          renderWatchlistLockedState(grid, statusEl);
          return;
        }
        state.watchlistData[ticker] = {
          status: "error",
          isTimeoutOrServerError: isTimeoutOrServerError(err),
          message: getFriendlyErrorMessage(err, API_ASSET_FALLBACK_MSG),
        };
      }
      if (state.activeTab === "watchlist" && getSavedUserEmail() === userEmail) {
        renderWatchlistGrid();
      }
    }
    if (statusEl && getSavedUserEmail() === userEmail) {
      statusEl.textContent = `${state.watchlist.length} asset(s) updated in real time`;
    }
  } finally {
    state.watchlistLoading = false;
    if (refreshBtn) {
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Refresh Watchlist";
    }
  }
}

async function loadAndRenderWatchlist(forceRefresh = false) {
  return renderWatchlist(forceRefresh);
}

window.renderWatchlist = renderWatchlist;

async function runOnDemandSearch(rawQuery) {
  const query = (rawQuery || "").trim().toUpperCase();
  const sec = document.getElementById("ondemand-result-section");
  const clearBtn = document.getElementById("btn-clear-search");
  const submitBtn = document.getElementById("btn-search-submit");

  if (!query) {
    state.liveAnalysis = null;
    sec.classList.add("hidden");
    sec.innerHTML = "";
    clearBtn.classList.add("hidden");
    return;
  }

  clearBtn.classList.remove("hidden");
  if (["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)) {
    state.searchHorizon = state.activeTab;
  }

  // Visual loading state while the API processes in real time
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = "Analyzing…";
  }
  sec.innerHTML = `
    <div class="card loading-card">
      <div class="spinner" aria-hidden="true"></div>
      <div>
        <strong style="font-size:1rem;">Loading… Analyzing <code>${escapeHtml(query)}</code> in real time</strong>
        <div class="muted" style="font-size:0.84rem;">
          Fetching recent history from Yahoo Finance, Bollinger Bands, Fibonacci Retracements, Fair Price, and Conviction Score…
        </div>
      </div>
    </div>`;
  sec.classList.remove("hidden");

  try {
    const resp = await fetchWithTimeout(`${API_ANALYZE_BASE}/${encodeURIComponent(query)}?t=${Date.now()}`, {
      cache: "no-store",
    });
    if (!resp.ok) {
      const msg = await extractApiErrorMessage(resp, API_ASSET_FALLBACK_MSG);
      const httpErr = new Error(msg);
      httpErr.status = resp.status;
      httpErr.friendlyMessage = msg;
      throw httpErr;
    }
    const data = await resp.json();

    if (data.status === "not_found" || data.status === "error") {
      state.liveAnalysis = null;
      const linksHtml = [
        ...(data.methodology_links || []).map(
          (l) => `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.site)} ↗</a>`
        ),
        ...(data.macro_research_links || []).map(
          (l) => `<a class="link-pill" href="${escapeHtml(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.source)} ↗</a>`
        ),
      ].join("");
      sec.innerHTML = `
        <div class="card" style="border-color: var(--amber);">
          <span class="role-badge role-macro">LIVE LOOKUP · ASSET NOT FOUND</span>
          <h3>${escapeHtml(data.ticker || query)}</h3>
          <p class="muted">${escapeHtml(data.message || "Could not retrieve data for this ticker.")}</p>
          ${linksHtml ? `<div class="links-strip">${linksHtml}</div>` : ""}
        </div>`;
      return;
    }

    state.liveAnalysis = data;
    if (data.ticker) {
      state.globalCache[data.ticker.toUpperCase()] = data;
      syncAssetScoresAcrossViews(data);
    }
    renderLiveAnalysisCard(data);
  } catch (err) {
    if (isTimeoutOrServerError(err)) {
      renderApiErrorState(sec, err);
    } else {
      const errMsg = getFriendlyErrorMessage(err, API_ASSET_FALLBACK_MSG);
      sec.querySelectorAll(".spinner").forEach((sp) => sp.remove());
      sec.innerHTML = `
        <div class="card" style="border-color: var(--red);">
          <span class="role-badge role-macro">SERVICE UNAVAILABLE</span>
          <h3>Could not look up ${escapeHtml(query)} right now</h3>
          <p class="muted" style="font-size:0.86rem;">
            ${escapeHtml(errMsg)}
          </p>
        </div>`;
    }
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = "Analyze";
    }
  }
}

/* ================= FREE SIMULATOR, AUTOCOMPLETE (YOUTUBE-STYLE) & GLOBAL SIMULATION ================= */
function resolveHorizonForDays(days) {
  const d = Math.max(1, Number(days) || 180);
  if (d <= 90) return { key: "curto_prazo", label: "Short Term" };
  if (d <= 365) return { key: "medio_prazo", label: "Medium Term" };
  return { key: "longo_prazo", label: "Long Term" };
}

function getAllLoadedAssets() {
  const order = [
    state.activeMarket,
    ...["US", "CRYPTO", "US_ETFS"].filter((k) => k !== state.activeMarket),
  ];
  const allLists = order.flatMap((k) => state.markets[k]?.assets || []);
  const extras = Object.values(state.globalCache || {});
  const seen = new Set();
  const merged = [];
  for (const a of [...allLists, ...extras]) {
    if (!a?.ticker) continue;
    const key = a.ticker.toUpperCase();
    if (!seen.has(key)) {
      seen.add(key);
      merged.push(a);
    }
  }
  return merged;
}

function findLoadedAssetByQuery(rawQuery) {
  const q = String(rawQuery || "").trim().toUpperCase();
  if (!q) return null;
  const all = getAllLoadedAssets();
  return all.find((a) => a.ticker.toUpperCase() === q) || null;
}

function hideAutocomplete() {
  const list = document.getElementById("sim-autocomplete-list");
  if (list) list.classList.add("hidden");
  state.acActiveIndex = -1;
}

function renderAutocompleteList(rawQuery) {
  const list = document.getElementById("sim-autocomplete-list");
  if (!list) return;

  const q = String(rawQuery || "").trim().toUpperCase();
  const all = getAllLoadedAssets();

  let matches = [];
  if (!q) {
    // Show initial suggestions for the active market
    matches = (state.markets[state.activeMarket]?.assets || []).slice(0, 8);
  } else {
    matches = all
      .filter((a) => {
        const t = (a.ticker || "").toUpperCase();
        const n = (a.name || "").toUpperCase();
        return t.includes(q) || n.includes(q);
      })
      .slice(0, 8);
  }

  const exactMatch = Boolean(findLoadedAssetByQuery(q));
  const items = matches.map((a) => ({ type: "asset", ticker: a.ticker, asset: a }));
  if (q.length >= 2 && !exactMatch) {
    items.push({ type: "global_fetch", ticker: q });
  }

  state.acItems = items;
  state.acActiveIndex = -1;

  if (!items.length) {
    hideAutocomplete();
    return;
  }

  list.innerHTML = items
    .map((item, idx) => {
      if (item.type === "global_fetch") {
        return `
          <div class="ac-item ac-global-action" data-idx="${idx}" role="option">
            <div class="ac-item-main">
              <strong>Search and simulate "${escapeHtml(item.ticker)}" live (Global)</strong>
              <span>Analyze ${escapeHtml(item.ticker)} in real time</span>
            </div>
            <span class="ac-mkt-tag us">API LIVE</span>
          </div>`;
      }
      const a = item.asset;
      const mktTag = a.market || "US";
      const currTag = a.currency || (mktTag === "US" || mktTag === "CRYPTO" ? "USD" : "USD");
      const isUsdMkt = currTag === "USD";
      const vol = a.quant?.indicators?.volatility_annualized_pct;
      return `
        <div class="ac-item" data-idx="${idx}" role="option">
          <div class="ac-item-main">
            <strong>${escapeHtml(a.ticker)}</strong>
            <span>${escapeHtml(a.name || "")} · ${escapeHtml(a.sector || "Market")}</span>
          </div>
          <div class="ac-item-right">
            <span class="muted" style="font-size:0.74rem;">Vol ${fmtNumber(vol, 1, "%")}</span>
            <span class="ac-mkt-tag ${isUsdMkt ? "us" : ""}">${escapeHtml(mktTag)} · ${escapeHtml(currTag)}</span>
          </div>
        </div>`;
    })
    .join("");

  list.classList.remove("hidden");

  list.querySelectorAll(".ac-item").forEach((el) => {
    el.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
      const idx = Number(el.dataset.idx);
      const chosen = state.acItems[idx];
      if (!chosen) return;
      const inputEl = document.getElementById("sim-ticker-input");
      if (inputEl) inputEl.value = chosen.ticker;
      hideAutocomplete();
      runInteractiveSimulation();
    });
  });
}

function updateAutocompleteHighlight() {
  const list = document.getElementById("sim-autocomplete-list");
  if (!list) return;
  list.querySelectorAll(".ac-item").forEach((el, idx) => {
    el.classList.toggle("active", idx === state.acActiveIndex);
    if (idx === state.acActiveIndex) {
      el.scrollIntoView({ block: "nearest" });
    }
  });
}

function populateSimulatorSelect(radar) {
  const inputEl = document.getElementById("sim-ticker-input");
  const amtEl = document.getElementById("sim-amount");
  const monEl = document.getElementById("sim-monthly");
  const curr = radar?.currency || getMarketCfg(state.activeMarket).currency;

  formatCurrencyInputEl(amtEl, curr);
  formatCurrencyInputEl(monEl, curr);

  if (!inputEl) return;
  const assets = radar?.assets || [];
  const current = inputEl.value.trim();
  const currentExistsInMarket = assets.some((a) => a.ticker.toUpperCase() === current.toUpperCase());
  if (!current || (!currentExistsInMarket && !state.globalCache[current.toUpperCase()])) {
    if (assets.length > 0) {
      inputEl.value = assets[0].ticker;
    }
  }
  runInteractiveSimulation();
}

function computeLocalSimulation(asset, initialAmount, monthlyContrib, horizonDays) {
  const days = Math.max(1, Math.round(Number(horizonDays) || 180));
  const mapped = resolveHorizonForDays(days);
  const horizonKey = mapped.key;
  const horizonLabel = mapped.label;

  const q = asset.quant || {};
  const p = q.price || {};
  const ind = q.indicators || {};
  const curr = asset.currency || q.currency || "USD";
  const volAnnPct = ind.volatility_annualized_pct ?? 25.0;
  const ret12mPct = p.return_12m_pct ?? 0.0;
  const maxDdPct = ind.max_drawdown_12m_pct ?? -15.0;
  const score = Number(
    asset.risk?.horizons?.[horizonKey]?.score ?? asset.scores?.[horizonKey] ?? 50
  );

  const months = Math.max(1, Math.round(days / 30));
  const totalInvested = initialAmount + monthlyContrib * months;
  const years = days / 365.0;
  const horizonVol = Math.max(0.05, volAnnPct / 100.0) * Math.sqrt(years);
  const pureAnnualDrift = Math.max(-0.25, Math.min(0.25, ret12mPct / 100.0));

  let alphaAnnual = 0.0;
  let alphaApplied = false;
  let alphaMode = "neutro_sem_alpha";
  let adjustedBaseAnnualDrift = pureAnnualDrift;
  let explanation = "";
  const calibrationNote = `Calibrated with ${horizonLabel} Score based on ${days} selected days.`;

  if (score > 70) {
    alphaApplied = true;
    alphaMode = "reversao_a_media_positiva";
    alphaAnnual = 0.10 + ((Math.min(100, score) - 70) / 30.0) * 0.14;
    adjustedBaseAnnualDrift = Math.min(0.32, Math.max(alphaAnnual * 0.65, pureAnnualDrift + alphaAnnual));
    explanation = `${horizonLabel} score ${score}/100 (> 70): injected Mean Reversion Alpha of +${(alphaAnnual * 100).toFixed(2)}% p.a. into the Base and Optimistic scenarios.`;
  } else if (score < 50) {
    alphaApplied = false;
    alphaMode = "punitivo_estatistica_pura";
    explanation = `${horizonLabel} score ${score}/100 (< 50 — Caution): no Alpha bonus; kept punitive historical Drift of ${(pureAnnualDrift * 100).toFixed(2)}% p.a.`;
  } else {
    explanation = `${horizonLabel} score ${score}/100 (neutral range 50–70): no Alpha bonus; kept dampened historical Drift.`;
  }

  // ONE NEVER: Conservative Scenario (-1σ) WITHOUT Alpha bonus (pure statistics)
  const stressFactor = Math.max(0.15, 1.0 + (pureAnnualDrift * years - horizonVol));
  const baseFactor = Math.max(0.25, 1.0 + adjustedBaseAnnualDrift * years);
  const optFactor = 1.0 + (adjustedBaseAnnualDrift * years + horizonVol);

  const project = (factor) => {
    const rTotal = factor - 1.0;
    const projected = Math.max(0, initialAmount * factor + monthlyContrib * months * (1.0 + rTotal * 0.5));
    const profit = projected - totalInvested;
    const pct = totalInvested > 0 ? (profit / totalInvested) * 100.0 : 0;
    return {
      projected_value: Number(projected.toFixed(2)),
      profit_loss: Number(profit.toFixed(2)),
      variation_pct: Number(pct.toFixed(2)),
    };
  };

  return {
    ticker: asset.ticker,
    currency: curr,
    horizon_days: days,
    horizon_key: horizonKey,
    horizon_label: horizonLabel,
    conviction_score: score,
    months,
    total_invested: totalInvested,
    estimated_initial_units: p.last && p.last > 0 ? initialAmount / p.last : null,
    volatility_annualized_pct: volAnnPct,
    horizon_volatility_pct: Number((horizonVol * 100).toFixed(2)),
    pure_annual_drift_pct: Number((pureAnnualDrift * 100).toFixed(2)),
    conviction_alpha: {
      alpha_applied: alphaApplied,
      alpha_mode: alphaMode,
      alpha_annual_pct: Number((alphaAnnual * 100).toFixed(2)),
      adjusted_base_annual_drift_pct: Number((adjustedBaseAnnualDrift * 100).toFixed(2)),
      explanation,
    },
    calibration_note: calibrationNote,
    cenario_estresse_1dp: project(stressFactor),
    cenario_base_ia: project(baseFactor),
    cenario_expansao_1dp: project(optFactor),
    historical_drawdown_impact: totalInvested * (1.0 + maxDdPct / 100.0),
    max_drawdown_12m_pct: maxDdPct,
    last_price: p.last,
  };
}

function renderSimulationOutput(sim, assetFallback = null) {
  const out = document.getElementById("simulator-output");
  if (!out || !sim) return;

  const curr = sim.currency || "USD";
  const alpha = sim.conviction_alpha || {};
  const sStress = sim.cenario_estresse_1dp || {};
  const sBase = sim.cenario_base_ia || {};
  const sOpt = sim.cenario_expansao_1dp || {};
  const maxVal = Math.max(sOpt.projected_value || 0, sim.total_invested || 1, 1);
  const score = sim.conviction_score ?? 50;
  const days = sim.horizon_days ?? Number(document.getElementById("sim-horizon")?.value || 180);
  const lastPrice = sim.last_price ?? assetFallback?.quant?.price?.last;
  const maxDdPct = sim.max_drawdown_12m_pct ?? assetFallback?.quant?.indicators?.max_drawdown_12m_pct;
  const calibrationText = `Calibrated with ${sim.horizon_label || "Medium Term"} Score based on ${days} selected days.`;

  const alphaBadge = alpha.alpha_applied
    ? `<span class="status-badge status-janela_aporte">AI Alpha (${escapeHtml(sim.horizon_label)}): +${fmtNumber(alpha.alpha_annual_pct, 2, "%")} p.a.</span>`
    : score < 50
    ? `<span class="status-badge status-cautela">${escapeHtml(sim.horizon_label)} Caution (&lt;50) · 0% Alpha</span>`
    : `<span class="status-badge status-monitorar">${escapeHtml(sim.horizon_label)} Neutral (50–70) · 0% Alpha</span>`;

  const verdictHtml = assetFallback ? renderContextualVerdictBanner(assetFallback, sim.horizon_key) : "";

  out.innerHTML = `
    ${verdictHtml ? `<div style="margin-bottom:14px;">${verdictHtml}</div>` : ""}

    <div class="mini-metrics">
      <div class="mini-metric"><span>Asset (${escapeHtml(curr)})</span><strong>${escapeHtml(sim.ticker)}</strong></div>
      <div class="mini-metric"><span>Auto Score · ${escapeHtml(sim.horizon_label)}</span><strong style="color:${scoreColor(score)};">${fmtNumber(score, 0)}/100</strong></div>
      <div class="mini-metric"><span>Total Invested (${escapeHtml(days)}d)</span><strong>${fmtMoney(sim.total_invested, curr)}</strong></div>
      <div class="mini-metric"><span>Annual / Horizon Vol.</span><strong>${fmtNumber(sim.volatility_annualized_pct, 1, "%")} / ${fmtNumber(sim.horizon_volatility_pct, 1, "%")}</strong></div>
    </div>

    <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-top:12px;">
      <div style="font-size:0.83rem;">
        ${alphaBadge}
        <span class="muted" style="margin-left:8px;">${escapeHtml(alpha.explanation || "")}</span>
      </div>
      <div class="muted" style="font-size:0.78rem;">
        Pure Drift: <strong>${fmtSignedPct(sim.pure_annual_drift_pct)} p.a.</strong> →
        AI Base Drift: <strong>${fmtSignedPct(alpha.adjusted_base_annual_drift_pct)} p.a.</strong>
      </div>
    </div>

    <div class="sim-scenarios-3">
      <article class="scenario-card scen-stress">
        <span class="muted" style="font-size:0.78rem;">1. Conservative / Stress Scenario (-1σ · No Alpha)</span>
        <strong class="scenario-big num-neg">${fmtMoney(sStress.projected_value, curr)}</strong>
        <div class="${sStress.profit_loss >= 0 ? "num-pos" : "num-neg"}" style="font-size:0.86rem;">
          P&amp;L: ${sStress.profit_loss >= 0 ? "+" : ""}${fmtMoney(sStress.profit_loss, curr)} (${fmtSignedPct(sStress.variation_pct)})
        </div>
        <div class="scenario-bar-bg"><div class="scenario-bar-fill" style="width:${Math.min(100, ((sStress.projected_value || 0) / maxVal) * 100)}%; background:var(--red);"></div></div>
        <small class="muted" style="font-size:0.72rem;">Pure statistics (no Alpha bonus) to show the real downside risk.</small>
      </article>

      <article class="scenario-card scen-base">
        <span class="muted" style="font-size:0.78rem;">2. Base Scenario (AI-Adjusted)</span>
        <strong class="scenario-big" style="color:var(--accent);">${fmtMoney(sBase.projected_value, curr)}</strong>
        <div class="${sBase.profit_loss >= 0 ? "num-pos" : "num-neg"}" style="font-size:0.86rem;">
          P&amp;L: ${sBase.profit_loss >= 0 ? "+" : ""}${fmtMoney(sBase.profit_loss, curr)} (${fmtSignedPct(sBase.variation_pct)})
        </div>
        <div class="scenario-bar-bg"><div class="scenario-bar-fill" style="width:${Math.min(100, ((sBase.projected_value || 0) / maxVal) * 100)}%; background:var(--accent);"></div></div>
        <small class="muted" style="font-size:0.72rem;">${escapeHtml(calibrationText)}</small>
      </article>

      <article class="scenario-card scen-opt">
        <span class="muted" style="font-size:0.78rem;">3. Optimistic / Expansion Scenario (+1σ)</span>
        <strong class="scenario-big num-pos">${fmtMoney(sOpt.projected_value, curr)}</strong>
        <div class="${sOpt.profit_loss >= 0 ? "num-pos" : "num-neg"}" style="font-size:0.86rem;">
          P&amp;L: ${sOpt.profit_loss >= 0 ? "+" : ""}${fmtMoney(sOpt.profit_loss, curr)} (${fmtSignedPct(sOpt.variation_pct)})
        </div>
        <div class="scenario-bar-bg"><div class="scenario-bar-fill" style="width:${Math.min(100, ((sOpt.projected_value || 0) / maxVal) * 100)}%; background:var(--emerald-bright);"></div></div>
        <small class="muted" style="font-size:0.72rem;">Base Scenario (AI) + 1 standard deviation of volatility.</small>
      </article>
    </div>

    <p style="font-size:0.86rem; color:#bae6fd; margin:12px 0 4px; font-weight:700;">
      ${escapeHtml(calibrationText)}
    </p>
    <p class="muted" style="font-size:0.79rem; margin-top:4px;">
      ${
        sim.historical_drawdown_impact
          ? `Tail-risk reference: 12m maximum drawdown (${fmtSignedPct(maxDdPct)}) on invested capital = <strong>${fmtMoney(sim.historical_drawdown_impact, curr)}</strong> · Est. initial qty (${fmtMoney(lastPrice, curr)}): <strong>${fmtNumber(sim.estimated_initial_units, 2)} units</strong><br />`
          : ""
      }
      <strong style="color:#fde68a;">Disclaimer:</strong> The Conservative Scenario (-1σ) receives no Alpha bonus. Purely educational projection — it does not guarantee future profit nor constitute financial advice.
    </p>`;
}

async function runInteractiveSimulation() {
  const out = document.getElementById("simulator-output");
  const inputEl = document.getElementById("sim-ticker-input");
  const submitBtn = document.getElementById("btn-sim-submit");
  if (!out || !inputEl) return;

  const rawTicker = inputEl.value.trim().toUpperCase();
  if (!rawTicker) {
    out.innerHTML = `<p class="muted">Type a ticker in the Autocomplete field (e.g. AAPL, NVDA or BTC-USD) to simulate.</p>`;
    return;
  }

  const initialAmount = Math.max(1, parseCurrencyInput(document.getElementById("sim-amount")?.value, 5000));
  const monthlyContrib = Math.max(0, parseCurrencyInput(document.getElementById("sim-monthly")?.value, 0));
  const horizonDays = Math.max(1, Math.round(Number(document.getElementById("sim-horizon")?.value || 180)));

  let asset = findLoadedAssetByQuery(rawTicker);

  // GLOBAL SIMULATION: if the asset is not in the loaded Top 100, fetch in real time via /api/analyze/<ticker>
  if (!asset) {
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Searching…";
    }
    out.innerHTML = `
      <div class="card loading-card">
        <div class="spinner" aria-hidden="true"></div>
        <div>
          <strong>Global Simulation · Searching <code>${escapeHtml(rawTicker)}</code> in real time</strong>
          <div class="muted" style="font-size:0.83rem;">
            Fetching real-time data for <strong>${escapeHtml(rawTicker)}</strong> to extract historical volatility, institutional consensus, AI Verdict and conviction scores…
          </div>
        </div>
      </div>`;

    try {
      const resp = await fetchWithTimeout(`${API_ANALYZE_BASE}/${encodeURIComponent(rawTicker)}?t=${Date.now()}`, {
        cache: "no-store",
      });
      if (!resp.ok) {
      const msg = await extractApiErrorMessage(resp, API_ASSET_FALLBACK_MSG);
      const httpErr = new Error(msg);
      httpErr.status = resp.status;
      httpErr.friendlyMessage = msg;
      throw httpErr;
    }
      const liveData = await resp.json();
      if (liveData.status !== "ok") {
        out.innerHTML = `
          <div class="card" style="border-color: var(--amber);">
            <strong>Asset "${escapeHtml(rawTicker)}" not found on Yahoo Finance.</strong>
            <p class="muted" style="margin:6px 0 0; font-size:0.84rem;">${escapeHtml(liveData.message || "Check the ticker symbol (e.g. AAPL, NVDA, BTC-USD).")}</p>
          </div>`;
        return;
      }
      asset = liveData;
      state.globalCache[liveData.ticker.toUpperCase()] = liveData;
      inputEl.value = liveData.ticker;
    } catch (err) {
      if (isTimeoutOrServerError(err)) {
        renderApiErrorState(out, err);
      } else {
        const errMsg = getFriendlyErrorMessage(err, API_ASSET_FALLBACK_MSG);
        out.querySelectorAll(".spinner").forEach((sp) => sp.remove());
        out.innerHTML = `
          <div class="card" style="border-color: var(--red);">
            <strong>Could not simulate ${escapeHtml(rawTicker)} right now</strong>
            <p class="muted" style="margin:6px 0 0; font-size:0.84rem;">${escapeHtml(errMsg)}</p>
          </div>`;
      }
      return;
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = "Simulate 3 Scenarios";
      }
    }
  }

  // Invisible automatic mapping by days (<=90 Short, 91-365 Medium, >365 Long)
  const mapped = resolveHorizonForDays(horizonDays);
  const autoScore = Number(
    asset.risk?.horizons?.[mapped.key]?.score ?? asset.scores?.[mapped.key] ?? 50
  );

  // Update currency label/mask if the global asset uses another currency
  const assetCurr = asset.currency || asset.quant?.currency || "USD";
  const currSym = "$";
  document.getElementById("sim-amount-label").textContent = `Initial Investment (${currSym})`;
  document.getElementById("sim-monthly-label").textContent = `Optional Monthly Contribution (${currSym})`;

  // Call the official Python engine (/api/simulate/<ticker>) with identical local fallback
  try {
    const qs = new URLSearchParams({
      amount: String(initialAmount),
      monthly: String(monthlyContrib),
      horizon_days: String(horizonDays),
      score: String(autoScore),
      market: asset.market || state.activeMarket,
    });
    const resp = await fetchWithTimeout(`${API_SIMULATE_BASE}/${encodeURIComponent(asset.ticker)}?${qs.toString()}`, {
      cache: "no-store",
    });
    if (resp.ok) {
      const data = await resp.json();
      if (data.status === "ok" && data.simulation) {
        renderSimulationOutput(data.simulation, asset);
        return;
      }
    }
  } catch (err) {
    if (isTimeoutOrServerError(err)) {
      renderApiErrorState(out);
      return;
    }
    // Identical local fallback
  }

  const localSim = computeLocalSimulation(asset, initialAmount, monthlyContrib, horizonDays);
  renderSimulationOutput(localSim, asset);
}

async function fetchJsonSafe(url) {
  const resp = await fetchWithTimeout(`${url}?t=${Date.now()}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

const MARKET_RADAR_FETCHERS = {
  US: () => fetchJsonSafe(RADAR_US_URL),
  CRYPTO: () => fetchJsonSafe(RADAR_CRYPTO_URL),
  US_ETFS: () => fetchJsonSafe(RADAR_US_ETFS_URL),
};

async function ensureMarketLoaded(marketKey, force = false) {
  const mkt = MARKET_RADAR_FETCHERS[marketKey] ? marketKey : "US";
  if (!force && state.markets[mkt]) return state.markets[mkt];
  try {
    state.markets[mkt] = await MARKET_RADAR_FETCHERS[mkt]();
  } catch (err) {
    state.markets[mkt] = null;
    if (isTimeoutOrServerError(err) && state.activeMarket === mkt) {
      renderApiErrorState(document.getElementById("horizon-top10-grid"));
    }
  }
  return state.markets[mkt];
}

/**
 * Instant loading: first fetch and render ONLY the active market,
 * silently preloading the other markets in the background for autocomplete.
 */
async function loadFallbackJSON() {
  const primary = state.activeMarket || "US";
  await ensureMarketLoaded(primary, true);
  renderActiveMarket();

  const scheduleBg = window.requestIdleCallback || ((cb) => setTimeout(cb, 150));
  scheduleBg(async () => {
    const others = Object.keys(MARKET_RADAR_FETCHERS).filter((k) => k !== primary);
    await Promise.allSettled(others.map((k) => ensureMarketLoaded(k, true)));
  });

  return state.markets;
}

window.loadFallbackJSON = loadFallbackJSON;

function navigatePrimarySection(navKey) {
  if (navKey === "ativos") {
    const target = state.lastAssetTab || "curto_prazo";
    state.activeTab = state.activeMarket === "CRYPTO" && target === "medio_prazo" ? "curto_prazo" : target;
    applyTabVisibility();
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  if (["watchlist", "alerts", "simulator"].includes(navKey)) {
    state.activeTab = navKey;
    applyTabVisibility();
    const sectionIdMap = {
      watchlist: "section-watchlist",
      alerts: "section-alerts",
      simulator: "section-simulator",
    };
    document.getElementById(sectionIdMap[navKey])?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

window.navigatePrimarySection = navigatePrimarySection;

async function selectMarketFilter(marketKey) {
  const normalized = MARKET_CONFIG[marketKey] ? marketKey : "US";
  state.activeMarket = normalized;

  if (!state.markets[normalized]) {
    const grid = document.getElementById("horizon-top10-grid");
    if (grid) {
      grid.innerHTML = `<div class="card muted">Loading ${escapeHtml(getMarketCfg(normalized).title)}…</div>`;
    }
    await ensureMarketLoaded(normalized, false);
  }

  if (state.activeTab === "watchlist" || state.activeTab === "alerts") {
    state.activeTab = "curto_prazo";
  }
  renderActiveMarket();
}

function wireEvents() {
  document.querySelectorAll(".top-nav-link[data-nav]").forEach((navBtn) => {
    navBtn.addEventListener("click", () => navigatePrimarySection(navBtn.dataset.nav));
  });

  document.getElementById("toggle-us")?.addEventListener("click", () => selectMarketFilter("US"));
  document.getElementById("filter-cripto")?.addEventListener("click", () => selectMarketFilter("CRYPTO"));
  document.getElementById("filter-us-etfs")?.addEventListener("click", () => selectMarketFilter("US_ETFS"));

  document.querySelectorAll(".horizon-tab, .aux-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled || (state.activeMarket === "CRYPTO" && btn.dataset.tab === "medio_prazo")) {
        return;
      }
      state.activeTab = btn.dataset.tab;
      if (["curto_prazo", "medio_prazo", "longo_prazo"].includes(state.activeTab)) {
        state.searchHorizon = state.activeTab;
        if (state.liveAnalysis && state.liveAnalysis.status === "ok") {
          updateLiveSearchHorizonView(state.liveAnalysis, state.activeTab);
        }
      }
      applyTabVisibility();
    });
  });

  document.getElementById("btn-reload")?.addEventListener("click", loadFallbackJSON);

  const viewModeBtn = document.getElementById("btn-view-mode");
  if (viewModeBtn) {
    viewModeBtn.addEventListener("click", toggleViewMode);
  }

  const refreshWlBtn = document.getElementById("btn-refresh-watchlist");
  if (refreshWlBtn) {
    refreshWlBtn.addEventListener("click", () => loadAndRenderWatchlist(true));
  }

  const assetModal = document.getElementById("asset-modal");
  if (assetModal) {
    assetModal.addEventListener("click", (e) => {
      if (e.target === assetModal) {
        closeAssetModal();
      }
    });
  }
  document.querySelectorAll(".btn-modal-h").forEach((b) => {
    b.addEventListener("click", () => updateModalHorizon(b.dataset.h));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const m = document.getElementById("asset-modal");
      if (m && !m.classList.contains("hidden")) {
        closeAssetModal();
      }
    }
  });

  document.getElementById("ondemand-search-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    runOnDemandSearch(document.getElementById("ondemand-search-input").value);
  });

  document.getElementById("btn-clear-search")?.addEventListener("click", () => {
    document.getElementById("ondemand-search-input").value = "";
    runOnDemandSearch("");
  });

  document.getElementById("simulator-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    hideAutocomplete();
    runInteractiveSimulation();
  });

  const tickerInput = document.getElementById("sim-ticker-input");
  if (tickerInput) {
    tickerInput.addEventListener("input", () => renderAutocompleteList(tickerInput.value));
    tickerInput.addEventListener("focus", () => renderAutocompleteList(tickerInput.value));
    tickerInput.addEventListener("keydown", (e) => {
      const list = document.getElementById("sim-autocomplete-list");
      const open = list && !list.classList.contains("hidden");
      if (!open) return;

      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.acActiveIndex = Math.min(state.acItems.length - 1, state.acActiveIndex + 1);
        updateAutocompleteHighlight();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        state.acActiveIndex = Math.max(-1, state.acActiveIndex - 1);
        updateAutocompleteHighlight();
      } else if (e.key === "Escape") {
        hideAutocomplete();
      } else if (e.key === "Enter" && state.acActiveIndex >= 0 && state.acItems[state.acActiveIndex]) {
        e.preventDefault();
        tickerInput.value = state.acItems[state.acActiveIndex].ticker;
        hideAutocomplete();
        runInteractiveSimulation();
      }
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".autocomplete-wrap")) {
        hideAutocomplete();
      }
    });
  }

  const horizonInput = document.getElementById("sim-horizon");
  if (horizonInput) {
    horizonInput.addEventListener("input", () => {
      if (Number(horizonInput.value) >= 1 && findLoadedAssetByQuery(tickerInput?.value)) {
        runInteractiveSimulation();
      }
    });
    horizonInput.addEventListener("change", runInteractiveSimulation);
  }

  document.querySelectorAll(".day-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (horizonInput) {
        horizonInput.value = chip.dataset.days;
        runInteractiveSimulation();
      }
    });
  });

  ["sim-amount", "sim-monthly"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("focus", () => {
      const raw = parseCurrencyInput(el.value, 0);
      el.value = raw === 0 ? "" : String(raw);
    });
    el.addEventListener("blur", () => {
      const activeAsset = findLoadedAssetByQuery(tickerInput?.value);
      const curr = activeAsset?.currency || getMarketCfg(state.activeMarket).currency;
      formatCurrencyInputEl(el, curr);
    });
    el.addEventListener("input", () => {
      if (findLoadedAssetByQuery(tickerInput?.value)) {
        runInteractiveSimulation();
      }
    });
  });
}

/* ================= SAAS AUTHENTICATION ================= */
let _authActiveTab = "login"; // "login" | "register"

function getSavedUserEmail() {
  try {
    return (localStorage.getItem(AUTH_EMAIL_STORAGE_KEY) || "").trim();
  } catch {
    return "";
  }
}

function getSavedUserId() {
  try {
    const raw = localStorage.getItem(AUTH_USER_ID_STORAGE_KEY);
    if (!raw) return null;
    const parsed = parseInt(raw, 10);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
  } catch {
    return null;
  }
}

function saveUserSession(email, token = "", userId = null) {
  try {
    if (email) localStorage.setItem(AUTH_EMAIL_STORAGE_KEY, email);
    if (token) localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    if (userId !== null && userId !== undefined && Number.isFinite(Number(userId))) {
      localStorage.setItem(AUTH_USER_ID_STORAGE_KEY, String(Number(userId)));
    }
  } catch {
    // Fallback silencioso se localStorage estiver restrito
  }
}

function clearUserSession() {
  try {
    localStorage.removeItem(AUTH_EMAIL_STORAGE_KEY);
    localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    localStorage.removeItem(AUTH_USER_ID_STORAGE_KEY);
    sessionStorage.removeItem(AUTH_EMAIL_STORAGE_KEY);
    sessionStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    sessionStorage.removeItem(AUTH_USER_ID_STORAGE_KEY);
  } catch {
    // noop
  }
  purgeLegacyWatchlistStorage();
}

function updateAuthHeaderButton() {
  const btn = document.getElementById("btn-auth-open");
  if (!btn) return;
  const email = getSavedUserEmail();
  if (email) {
    btn.textContent = `Hi, ${email} (Sign out)`;
    btn.classList.add("logged-in");
    btn.title = `Signed in as ${email}. Click to sign out.`;
  } else {
    btn.textContent = "Sign In / Sign Up";
    btn.classList.remove("logged-in");
    btn.title = "Sign in or create an account on the platform";
  }
}

function showAuthFeedback(message, type = "error") {
  const el = document.getElementById("auth-feedback");
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.className = "auth-feedback hidden";
    return;
  }
  el.textContent = message;
  el.className = `auth-feedback ${type === "success" ? "is-success" : "is-error"}`;
}

function setAuthTab(tabName) {
  _authActiveTab = tabName === "register" ? "register" : "login";
  const isRegister = _authActiveTab === "register";

  const loginTab = document.getElementById("auth-tab-login");
  const regTab = document.getElementById("auth-tab-register");
  const titleEl = document.getElementById("auth-modal-title");
  const subEl = document.getElementById("auth-modal-sub");
  const submitBtn = document.getElementById("auth-submit-btn");
  const passInput = document.getElementById("auth-password");

  if (loginTab) {
    loginTab.classList.toggle("active", !isRegister);
    loginTab.setAttribute("aria-selected", String(!isRegister));
  }
  if (regTab) {
    regTab.classList.toggle("active", isRegister);
    regTab.setAttribute("aria-selected", String(isRegister));
  }
  if (titleEl) {
    titleEl.textContent = isRegister ? "Create Free Account" : "Sign In to Your Account";
  }
  if (subEl) {
    subEl.textContent = isRegister
      ? "Register your email and create a password to unlock your CoreAssets account."
      : "Access your multi-market terminal with Smart Money radar, chart projections, and saved watchlist.";
  }
  if (submitBtn) {
    submitBtn.textContent = isRegister ? "Sign Up & Enter" : "Sign In";
  }
  if (passInput) {
    passInput.setAttribute("autocomplete", isRegister ? "new-password" : "current-password");
  }
  showAuthFeedback("");
}

function openAuthModal(defaultTab = "login") {
  const modal = document.getElementById("auth-modal");
  if (!modal) return;
  setAuthTab(defaultTab);
  modal.classList.remove("hidden");
  document.body.classList.add("modal-open");
  const emailInput = document.getElementById("auth-email");
  if (emailInput) {
    setTimeout(() => emailInput.focus(), 40);
  }
}

function closeAuthModal() {
  const modal = document.getElementById("auth-modal");
  if (!modal) return;
  modal.classList.add("hidden");
  const assetModal = document.getElementById("asset-modal");
  if (!assetModal || assetModal.classList.contains("hidden")) {
    document.body.classList.remove("modal-open");
  }
  showAuthFeedback("");
}

window.openAuthModal = openAuthModal;
window.closeAuthModal = closeAuthModal;

async function handleAuthFormSubmit(e) {
  e.preventDefault();
  const emailInput = document.getElementById("auth-email");
  const passInput = document.getElementById("auth-password");
  const submitBtn = document.getElementById("auth-submit-btn");

  const email = (emailInput?.value || "").trim().toLowerCase();
  const password = passInput?.value || "";

  if (!email || !email.includes("@") || !email.includes(".")) {
    showAuthFeedback("Enter a valid email address.", "error");
    emailInput?.focus();
    return;
  }
  if (password.length < 6) {
    showAuthFeedback("Password must be at least 6 characters long.", "error");
    passInput?.focus();
    return;
  }

  const isRegister = _authActiveTab === "register";
  const endpoint = isRegister ? API_REGISTER_URL : API_LOGIN_URL;
  const origLabel = submitBtn ? submitBtn.textContent : "";

  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = isRegister ? "Creating account…" : "Signing in…";
  }
  showAuthFeedback("");

  try {
    const resp = await fetchWithTimeout(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await resp.json().catch(() => ({}));

    if (!resp.ok || data.status !== "success") {
      showAuthFeedback(data.message || "Could not complete authentication.", "error");
      return;
    }

    const authenticatedEmail = data.email || email;
    saveUserSession(authenticatedEmail, data.token || "", data.user_id ?? null);
    if (Array.isArray(data.watchlist_tickers)) {
      state.watchlist = [
        ...new Set(data.watchlist_tickers.map((t) => normalizeWatchlistTicker(t)).filter(Boolean)),
      ];
      syncAllStarButtons();
    }
    updateAuthHeaderButton();
    // Immediately load and validate the personal Watchlist and Alerts/Notifications
    renderWatchlist(false);
    loadAlertsAndNotifications(false);
    showAuthFeedback(
      isRegister ? "Account created! Entering terminal…" : "Signed in! Welcome back.",
      "success"
    );

    if (passInput) passInput.value = "";
    setTimeout(() => {
      closeAuthModal();
    }, 550);
  } catch (err) {
    showAuthFeedback(API_FRIENDLY_ERROR_MSG, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = origLabel;
    }
  }
}

function logoutUserSession() {
  clearUserSession();
  state.watchlist = [];
  state.watchlistData = {};
  state.watchlistLoading = false;
  state.userAlerts = [];
  state.portalNotifications = [];
  state.unreadNotificationsCount = 0;
  state.alertPrefs = { notification_email: "", email_alerts_enabled: true };
  updateAuthHeaderButton();
  syncAllStarButtons();
  updateNotificationBellBadge();
  // Instantly clear the cards on screen and show the session locks
  renderWatchlist();
  renderAlertsSection();
}

window.logoutUserSession = logoutUserSession;

function wireAuthEvents() {
  const authBtn = document.getElementById("btn-auth-open");
  if (authBtn) {
    authBtn.addEventListener("click", () => {
      const currentEmail = getSavedUserEmail();
      if (currentEmail) {
        logoutUserSession();
      } else {
        openAuthModal("login");
      }
    });
  }

  document.querySelectorAll(".auth-tab-btn[data-auth-tab]").forEach((tabBtn) => {
    tabBtn.addEventListener("click", () => setAuthTab(tabBtn.dataset.authTab));
  });

  const authForm = document.getElementById("auth-form");
  if (authForm) {
    authForm.addEventListener("submit", handleAuthFormSubmit);
  }

  const authModal = document.getElementById("auth-modal");
  if (authModal) {
    authModal.addEventListener("click", (e) => {
      if (e.target === authModal) {
        closeAuthModal();
      }
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const am = document.getElementById("auth-modal");
      if (am && !am.classList.contains("hidden")) {
        closeAuthModal();
      }
    }
  });

  updateAuthHeaderButton();
}

async function loadMarketTicker() {
  const track = document.getElementById("market-ticker-move");
  if (!track) return;
  try {
    const resp = await fetchWithTimeout(`${API_MARKET_TICKER_URL}?t=${Date.now()}`, { cache: "no-store" });
    if (!resp.ok) return;
    const items = await resp.json();
    if (!Array.isArray(items) || !items.length) return;

    // Update the discreet Gold (GC=F) indicator in the macro bar
    const goldItem = items.find((it) => {
      const tk = String(it.ticker || "").toUpperCase();
      const sym = String(it.symbol || "").toUpperCase();
      return tk === "GC=F" || sym === "GOLD" || sym === "OURO";
    });
    if (goldItem) {
      const goldPriceEl = document.getElementById("gold-rate-compact");
      const goldBadgeEl = document.getElementById("gold-daily-badge");
      if (goldPriceEl) {
        const cleanedGoldPrice = String(goldItem.price || "$ —").replace(/^US\$\s*/i, "$");
        goldPriceEl.textContent = cleanedGoldPrice;
      }
      if (goldBadgeEl) {
        const gChg = Number(goldItem.change_pct ?? 0);
        goldBadgeEl.textContent = String(goldItem.change || "0.00%").replace(",", ".");
        goldBadgeEl.className = "usd-delta-badge " + (gChg > 0 ? "num-pos" : gChg < 0 ? "num-neg" : "");
      }
    }

    const buildChunk = () =>
      items
        .map((it) => {
          const chgNum = Number(it.change_pct ?? 0);
          const chgCls = chgNum > 0 ? "ticker-up" : chgNum < 0 ? "ticker-down" : "ticker-flat";
          const arrow = chgNum > 0 ? "▲" : chgNum < 0 ? "▼" : "•";
          const symLabel = String(it.symbol || "").toUpperCase() === "OURO" ? "GOLD" : it.symbol;
          const priceLabel = String(it.price || "").replace(/^US\$\s*/i, "$");
          const chgLabel = String(it.change || "").replace(",", ".");
          return `
            <span class="ticker-item">
              <span class="ticker-symbol">${escapeHtml(symLabel)}</span>
              <span class="ticker-price">${escapeHtml(priceLabel)}</span>
              <span class="${chgCls}">${arrow} ${escapeHtml(chgLabel)}</span>
            </span>`;
        })
        .join("");

    // Duplicate items to fill 2x width for smooth infinite scrolling (translate3d -50%)
    const single = buildChunk() + buildChunk();
    track.innerHTML = single + single;
  } catch {
    // Keep the discreet bar without breaking the page if the server is offline
  }
}

/* ================= CUSTOM ALERTS · PORTAL NOTIFICATIONS · SUPPORT ================= */

const ALERT_TRIGGER_UI_META = {
  NOTA_SUBIU: {
    showHorizon: true,
    valueLabel: "Target score (0–100) or +points",
    placeholder: "e.g. 80",
    hint: "Enter 80 to be notified when crossing ≥ 80 pts, or up to 30 to be notified when it rises +X points.",
    formatParam: (v) => `≥ ${v} pts`,
  },
  NOTA_CAIU: {
    showHorizon: true,
    valueLabel: "Threshold score (0–100) or -points",
    placeholder: "e.g. 50",
    hint: "Enter 50 to be notified when falling ≤ 50 pts, or up to 30 to be notified when it drops -X points.",
    formatParam: (v) => `≤ ${v} pts`,
  },
  PRECO_SUBIU_PCT: {
    showHorizon: false,
    valueLabel: "Price increase (%)",
    placeholder: "e.g. 5",
    hint: "Triggers when the price rises by at least this percentage versus the previous cycle.",
    formatParam: (v) => `+${v}%`,
  },
  PRECO_CAIU_PCT: {
    showHorizon: false,
    valueLabel: "Price decrease (%)",
    placeholder: "e.g. 5",
    hint: "Triggers when the price falls by at least this percentage versus the previous cycle.",
    formatParam: (v) => `-${v}%`,
  },
  PRECO_ALVO_ACIMA: {
    showHorizon: false,
    valueLabel: "Upside target price ($)",
    placeholder: "e.g. 250.00",
    hint: "Triggers when the quote reaches or exceeds this value.",
    formatParam: (v) => `≥ $${v}`,
  },
  PRECO_ALVO_ABAIXO: {
    showHorizon: false,
    valueLabel: "Downside target price ($)",
    placeholder: "e.g. 180.00",
    hint: "Triggers when the quote reaches or falls below this value.",
    formatParam: (v) => `≤ $${v}`,
  },
  RANKING_SUBIU_CURTO: {
    showHorizon: false,
    valueLabel: "Positions gained (Short Term)",
    placeholder: "e.g. 3",
    hint: "Triggers when the asset climbs at least X positions in the Short Term ranking.",
    formatParam: (v) => `+${Math.round(v)} pos.`,
  },
  RANKING_SUBIU_LONGO: {
    showHorizon: false,
    valueLabel: "Positions gained (Long Term)",
    placeholder: "e.g. 3",
    hint: "Triggers when the asset climbs at least X positions in the Long Term ranking.",
    formatParam: (v) => `+${Math.round(v)} pos.`,
  },
  ESGOTAMENTO_ACIMA: {
    showHorizon: false,
    valueLabel: "Exhaustion Score above (0–100)",
    placeholder: "e.g. 80",
    hint: "Triggers when the Exhaustion Score (profit-taking/exit) exceeds the configured threshold.",
    formatParam: (v) => `>${Math.round(v)} pts`,
  },
};

function applyPublicEmailConfigUI() {
  const supportEmail = state.publicConfig.support_email || "support@coreassets.com";
  const alertsFrom = state.publicConfig.alerts_from_email || "alerts@coreassets.com";
  const smtpOk = Boolean(state.publicConfig.smtp_configured || state.publicConfig.smtp_active);
  const statusMsg = smtpOk ? "Portal & SMTP active" : "Portal active (SMTP pending)";
  const mailtoHref = `mailto:${supportEmail}?subject=${encodeURIComponent("CoreAssets Support")}`;

  const footerLink = document.getElementById("footer-support-mailto");
  if (footerLink) {
    footerLink.textContent = supportEmail;
    footerLink.href = mailtoHref;
  }
  const alertsDisplay = document.getElementById("alerts-support-email-display");
  if (alertsDisplay) {
    alertsDisplay.textContent = supportEmail;
  }
  const alertsMailto = document.getElementById("alerts-support-mailto");
  if (alertsMailto) {
    alertsMailto.href = mailtoHref;
  }
  const senderNote = document.getElementById("alerts-sender-note");
  if (senderNote) {
    senderNote.textContent = smtpOk
      ? `Automatic sender: ${alertsFrom}`
      : `Configured sender: ${alertsFrom} (SMTP pending — portal alerts active)`;
  }
  const smtpPill = document.getElementById("alerts-smtp-pill");
  if (smtpPill) {
    smtpPill.textContent = statusMsg;
    smtpPill.classList.toggle("is-portal-only", !smtpOk);
  }
}

async function loadPublicEmailConfig() {
  try {
    const [pubResp, smtpResp] = await Promise.all([
      fetchWithTimeout(`${API_PUBLIC_CONFIG_URL}?t=${Date.now()}`, { cache: "no-store" }),
      fetchWithTimeout(`/api/alerts/status?t=${Date.now()}`, { cache: "no-store" }),
    ]);
    if (pubResp.ok) {
      const data = await pubResp.json();
      if (data && data.status === "ok") {
        state.publicConfig = {
          ...state.publicConfig,
          support_email: data.support_email || state.publicConfig.support_email,
          alerts_from_email: data.alerts_from_email || state.publicConfig.alerts_from_email,
          smtp_configured: Boolean(data.smtp_configured),
        };
      }
    }
    if (smtpResp.ok) {
      const stData = await smtpResp.json();
      if (stData && typeof stData.smtp_active === "boolean") {
        state.publicConfig.smtp_active = stData.smtp_active;
        state.publicConfig.smtp_configured = stData.smtp_active;
        state.publicConfig.smtp_message = stData.smtp_active ? "Portal & SMTP active" : "Portal active (SMTP pending)";
      }
    }
  } catch {
    // Keep safe fallback without breaking the interface
  }
  applyPublicEmailConfigUI();
}

async function copySupportEmail(buttonEl) {
  const email = state.publicConfig.support_email || "support@coreassets.com";
  const origText = buttonEl ? buttonEl.textContent : "";
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(email);
    } else {
      const ta = document.createElement("textarea");
      ta.value = email;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    if (buttonEl) {
      buttonEl.textContent = "Copied!";
      setTimeout(() => {
        buttonEl.textContent = origText;
      }, 1600);
    }
  } catch {
    if (buttonEl) {
      buttonEl.textContent = email;
      setTimeout(() => {
        buttonEl.textContent = origText;
      }, 2200);
    }
  }
}

function updateNotificationBellBadge() {
  const count = Number(state.unreadNotificationsCount || 0);
  const label = count > 99 ? "99+" : String(count);
  ["bell-unread-badge", "nav-alerts-unread"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = label;
    el.classList.toggle("hidden", count <= 0);
  });
}

function showAlertsFeedback(elId, message, type = "success") {
  const el = document.getElementById(elId);
  if (!el) return;
  if (!message) {
    el.textContent = "";
    el.className = "alerts-inline-feedback hidden";
    return;
  }
  el.textContent = message;
  el.className = `alerts-inline-feedback ${type === "error" ? "is-error" : "is-success"}`;
}

function syncAlertFormConditionUI() {
  const triggerSelect = document.getElementById("alert-trigger-select");
  if (!triggerSelect) return;
  const trigger = triggerSelect.value || "NOTA_SUBIU";
  const meta = ALERT_TRIGGER_UI_META[trigger] || ALERT_TRIGGER_UI_META.NOTA_SUBIU;

  const horizonWrap = document.getElementById("alert-horizon-wrap");
  if (horizonWrap) {
    horizonWrap.classList.toggle("hidden", !meta.showHorizon);
  }
  const valueLabel = document.getElementById("alert-value-label");
  if (valueLabel) valueLabel.textContent = meta.valueLabel;

  const valueInput = document.getElementById("alert-value-input");
  if (valueInput) valueInput.placeholder = meta.placeholder;

  const valueHint = document.getElementById("alert-value-hint");
  if (valueHint) valueHint.textContent = meta.hint;
}

function _buildAuthQueryParams() {
  const email = getSavedUserEmail();
  const userId = getSavedUserId();
  const params = new URLSearchParams();
  if (email) params.set("email", email);
  if (userId) params.set("user_id", String(userId));
  return params.toString();
}

async function loadAlertsAndNotifications(showLoading = false) {
  const email = getSavedUserEmail();
  const userId = getSavedUserId();
  if (!email && !userId) {
    state.userAlerts = [];
    state.portalNotifications = [];
    state.unreadNotificationsCount = 0;
    updateNotificationBellBadge();
    renderAlertsSection();
    return;
  }

  if (showLoading) {
    const rulesEl = document.getElementById("alerts-rules-list");
    if (rulesEl) rulesEl.innerHTML = `<div class="muted" style="font-size:0.82rem;">Syncing rules and notifications…</div>`;
  }

  const qs = _buildAuthQueryParams();
  try {
    const [alertsResp, notifsResp] = await Promise.all([
      fetchWithTimeout(`${API_ALERTS_URL}?${qs}&t=${Date.now()}`, { cache: "no-store" }),
      fetchWithTimeout(`${API_NOTIFICATIONS_URL}?${qs}&limit=40&t=${Date.now()}`, { cache: "no-store" }),
    ]);

    if (alertsResp.status === 401 || notifsResp.status === 401) {
      logoutUserSession();
      return;
    }

    const alertsData = await alertsResp.json().catch(() => ({}));
    const notifsData = await notifsResp.json().catch(() => ({}));

    if (alertsResp.ok && alertsData.status === "ok") {
      state.userAlerts = Array.isArray(alertsData.alerts) ? alertsData.alerts : [];
      state.alertPrefs = {
        notification_email: alertsData.notification_email || alertsData.email || email,
        email_alerts_enabled: alertsData.email_alerts_enabled !== false,
      };
      if (alertsData.public_config) {
        state.publicConfig = { ...state.publicConfig, ...alertsData.public_config };
        applyPublicEmailConfigUI();
      }
    }

    if (notifsResp.ok && notifsData.status === "ok") {
      state.portalNotifications = Array.isArray(notifsData.notifications) ? notifsData.notifications : [];
      state.unreadNotificationsCount = Number(notifsData.unread_count || 0);
    }
  } catch (err) {
    if (isTimeoutOrServerError(err)) {
      renderApiErrorState(document.getElementById("alerts-rules-list"));
      return;
    }
    // Silently keep current state if the server is unavailable
  }

  updateNotificationBellBadge();
  renderAlertsSection();
}

function renderAlertsSection() {
  const loggedIn = Boolean(getSavedUserEmail() || getSavedUserId());
  const gateEl = document.getElementById("alerts-auth-gate");
  const workspaceEl = document.getElementById("alerts-authenticated-wrap");

  if (gateEl) gateEl.classList.toggle("hidden", loggedIn);
  if (workspaceEl) workspaceEl.classList.toggle("hidden", !loggedIn);
  applyPublicEmailConfigUI();

  if (!loggedIn) return;

  // Fill email preferences
  const emailInput = document.getElementById("alerts-notification-email");
  const emailToggle = document.getElementById("alerts-email-enabled");
  if (emailInput && document.activeElement !== emailInput) {
    emailInput.value = state.alertPrefs.notification_email || getSavedUserEmail();
  }
  if (emailToggle) {
    emailToggle.checked = state.alertPrefs.email_alerts_enabled !== false;
  }

  // Render configured rules
  const rulesCountEl = document.getElementById("alerts-rules-count");
  if (rulesCountEl) {
    const activeCnt = state.userAlerts.filter((a) => a.ativo).length;
    rulesCountEl.textContent = `${state.userAlerts.length} rule(s) · ${activeCnt} active`;
  }

  const rulesListEl = document.getElementById("alerts-rules-list");
  if (rulesListEl) {
    if (!state.userAlerts.length) {
      rulesListEl.innerHTML = `<div class="muted" style="font-size:0.82rem;">No alerts configured yet. Use the form above to create your first rule.</div>`;
    } else {
      rulesListEl.innerHTML = state.userAlerts
        .map((rule) => {
          const isScope = rule.ticker === "WATCHLIST" || rule.ticker === "RANKING";
          const tickerLabel =
            rule.ticker === "WATCHLIST"
              ? "★ My Watchlist"
              : rule.ticker === "RANKING"
              ? "📊 Overall Ranking"
              : rule.ticker;
          const uiMeta = ALERT_TRIGGER_UI_META[rule.tipo_gatilho];
          const formattedParam = uiMeta ? uiMeta.formatParam(rule.valor_parametro) : String(rule.valor_parametro);
          const horizonPart = rule.horizonte_label && rule.horizonte_label !== "—" ? ` · ${rule.horizonte_label}` : "";
          const lastFired = rule.ultimo_disparo_em
            ? `Last triggered: ${fmtDateTime(rule.ultimo_disparo_em)}`
            : "Waiting for market condition";

          return `
            <div class="alert-rule-row ${rule.ativo ? "" : "is-paused"}">
              <div class="alert-rule-main">
                <div class="alert-rule-top">
                  <span class="alert-ticker-tag ${isScope ? "is-scope" : ""}">${escapeHtml(tickerLabel)}</span>
                  <span class="alert-rule-state ${rule.ativo ? "is-active" : "is-paused"}">
                    ${rule.ativo ? "Active" : "Paused"}
                  </span>
                </div>
                <div class="alert-rule-desc">
                  ${escapeHtml(rule.tipo_label || rule.tipo_gatilho)}${escapeHtml(horizonPart)} (${escapeHtml(formattedParam)})
                </div>
                <div class="alert-rule-meta">${escapeHtml(lastFired)}</div>
              </div>
              <div class="alert-rule-actions">
                <button
                  class="btn btn-ghost btn-sm"
                  type="button"
                  data-toggle-alert-id="${rule.id}"
                  data-next-active="${rule.ativo ? "0" : "1"}"
                >
                  ${rule.ativo ? "Pause" : "Activate"}
                </button>
                <button
                  class="btn btn-sm btn-danger-ghost"
                  type="button"
                  data-delete-alert-id="${rule.id}"
                >
                  Delete
                </button>
              </div>
            </div>
          `;
        })
        .join("");
    }
  }

  // Render Recent Notifications (`notificacoes_portal`)
  const unreadEl = document.getElementById("alerts-unread-summary");
  if (unreadEl) {
    unreadEl.textContent = `${state.unreadNotificationsCount} unread`;
  }

  const notifsEl = document.getElementById("alerts-notifications-list");
  if (notifsEl) {
    if (!state.portalNotifications.length) {
      notifsEl.innerHTML = `<div class="muted" style="font-size:0.82rem;">No notifications recorded so far.</div>`;
    } else {
      notifsEl.innerHTML = state.portalNotifications
        .map((n) => {
          const tickerTag = n.ticker
            ? `<span class="alert-ticker-tag">${escapeHtml(n.ticker)}</span>`
            : "";
          const emailTag = n.email_enviado
            ? `<span class="notif-email-tag">• Email sent</span>`
            : `<span>• Portal alert</span>`;
          const markBtn = !n.lida
            ? `<button class="btn btn-ghost btn-sm" type="button" data-read-notif-id="${n.id}">Mark read</button>`
            : `<span class="muted" style="font-size:0.72rem;">Read</span>`;
          return `
            <div class="portal-notif-item ${n.lida ? "" : "is-unread"}">
              <div class="portal-notif-body">
                <div class="portal-notif-head">
                  ${tickerTag}
                  <span class="portal-notif-title">${escapeHtml(n.titulo || "System Alert")}</span>
                </div>
                <p class="portal-notif-msg">${escapeHtml(n.mensagem)}</p>
                <div class="portal-notif-meta">
                  <span>${escapeHtml(fmtDateTime(n.data))}</span>
                  ${emailTag}
                </div>
              </div>
              <div style="flex-shrink:0;">${markBtn}</div>
            </div>
          `;
        })
        .join("");
    }
  }
}

async function handleSaveAlertEmail(e) {
  e.preventDefault();
  const emailInput = document.getElementById("alerts-notification-email");
  const emailToggle = document.getElementById("alerts-email-enabled");
  const submitBtn = document.getElementById("btn-save-alert-email");
  const targetEmail = (emailInput?.value || "").trim().toLowerCase();

  if (!targetEmail || !targetEmail.includes("@") || !targetEmail.includes(".")) {
    showAlertsFeedback("alerts-email-feedback", "Enter a valid email address.", "error");
    return;
  }

  if (submitBtn) submitBtn.disabled = true;
  showAlertsFeedback("alerts-email-feedback", "");
  try {
    const resp = await fetchWithTimeout(API_ALERTS_PREFS_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: getSavedUserEmail(),
        user_id: getSavedUserId(),
        notification_email: targetEmail,
        email_alerts_enabled: Boolean(emailToggle?.checked),
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      logoutUserSession();
      return;
    }
    if (!resp.ok || data.status !== "ok") {
      showAlertsFeedback("alerts-email-feedback", data.message || "Error saving preferences.", "error");
      return;
    }
    state.alertPrefs = {
      notification_email: data.notification_email || targetEmail,
      email_alerts_enabled: Boolean(data.email_alerts_enabled),
    };
    showAlertsFeedback("alerts-email-feedback", "Alert email saved successfully!", "success");
  } catch (err) {
    showAlertsFeedback("alerts-email-feedback", API_FRIENDLY_ERROR_MSG, "error");
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function handleCreateAlertRule(e) {
  e.preventDefault();
  const tickerInput = document.getElementById("alert-ticker-input");
  const triggerSelect = document.getElementById("alert-trigger-select");
  const horizonSelect = document.getElementById("alert-horizon-select");
  const valueInput = document.getElementById("alert-value-input");
  const submitBtn = document.getElementById("btn-add-alert");

  const ticker = (tickerInput?.value || "").trim().toUpperCase();
  const tipoGatilho = triggerSelect?.value || "NOTA_SUBIU";
  const horizonte = horizonSelect?.value || "curto";
  const valor = Number(valueInput?.value);

  if (!ticker) {
    showAlertsFeedback("alerts-create-feedback", "Enter an asset (e.g. AAPL, NVDA) or select Watchlist/Ranking.", "error");
    tickerInput?.focus();
    return;
  }
  if (!Number.isFinite(valor) || valor <= 0) {
    showAlertsFeedback("alerts-create-feedback", "Enter a numeric value greater than zero.", "error");
    valueInput?.focus();
    return;
  }

  if (submitBtn) submitBtn.disabled = true;
  showAlertsFeedback("alerts-create-feedback", "");
  try {
    const resp = await fetchWithTimeout(API_ALERTS_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: getSavedUserEmail(),
        user_id: getSavedUserId(),
        ticker,
        tipo_gatilho: tipoGatilho,
        horizonte,
        valor_parametro: valor,
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      logoutUserSession();
      return;
    }
    if (!resp.ok || data.status !== "ok") {
      showAlertsFeedback("alerts-create-feedback", data.message || "Could not create the alert.", "error");
      return;
    }
    state.userAlerts = Array.isArray(data.alerts) ? data.alerts : state.userAlerts;
    if (valueInput) valueInput.value = "";
    renderAlertsSection();
    showAlertsFeedback("alerts-create-feedback", "Alert rule added successfully!", "success");
  } catch (err) {
    showAlertsFeedback("alerts-create-feedback", API_FRIENDLY_ERROR_MSG, "error");
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function handleToggleAlertRule(alertId, nextActive) {
  try {
    const resp = await fetchWithTimeout(`${API_ALERTS_URL}/${alertId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: getSavedUserEmail(),
        user_id: getSavedUserId(),
        ativo: Boolean(nextActive),
      }),
    });
    if (resp.status === 401) {
      logoutUserSession();
      return;
    }
    const data = await resp.json().catch(() => ({}));
    if (resp.ok && data.status === "ok" && Array.isArray(data.alerts)) {
      state.userAlerts = data.alerts;
      renderAlertsSection();
    }
  } catch {
    // noop
  }
}

async function handleDeleteAlertRule(alertId) {
  try {
    const qs = _buildAuthQueryParams();
    const resp = await fetchWithTimeout(`${API_ALERTS_URL}/${alertId}?${qs}`, {
      method: "DELETE",
    });
    if (resp.status === 401) {
      logoutUserSession();
      return;
    }
    const data = await resp.json().catch(() => ({}));
    if (resp.ok && data.status === "ok" && Array.isArray(data.alerts)) {
      state.userAlerts = data.alerts;
      renderAlertsSection();
    }
  } catch {
    // noop
  }
}

async function handleMarkNotificationsRead(notificationId = null, markAll = false) {
  try {
    const resp = await fetchWithTimeout(API_NOTIFICATIONS_READ_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: getSavedUserEmail(),
        user_id: getSavedUserId(),
        notification_id: notificationId,
        mark_all: Boolean(markAll),
      }),
    });
    if (resp.status === 401) {
      logoutUserSession();
      return;
    }
    if (resp.ok) {
      await loadAlertsAndNotifications(false);
    }
  } catch {
    // noop
  }
}

function wireAlertsAndSupportEvents() {
  document.getElementById("btn-notifications-bell")?.addEventListener("click", () => {
    navigatePrimarySection("alerts");
  });

  document.getElementById("btn-refresh-alerts")?.addEventListener("click", () => {
    loadAlertsAndNotifications(true);
  });

  document.getElementById("btn-alerts-login-open")?.addEventListener("click", () => {
    openAuthModal("login");
  });

  document.getElementById("alerts-email-form")?.addEventListener("submit", handleSaveAlertEmail);
  document.getElementById("alerts-create-form")?.addEventListener("submit", handleCreateAlertRule);

  document.getElementById("alert-trigger-select")?.addEventListener("change", syncAlertFormConditionUI);

  document.querySelectorAll(".alert-scope-chip[data-scope]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const input = document.getElementById("alert-ticker-input");
      if (input) {
        input.value = chip.dataset.scope;
        input.focus();
      }
    });
  });

  document.getElementById("alerts-rules-list")?.addEventListener("click", (e) => {
    const toggleBtn = e.target.closest("[data-toggle-alert-id]");
    if (toggleBtn) {
      handleToggleAlertRule(Number(toggleBtn.dataset.toggleAlertId), toggleBtn.dataset.nextActive === "1");
      return;
    }
    const delBtn = e.target.closest("[data-delete-alert-id]");
    if (delBtn) {
      handleDeleteAlertRule(Number(delBtn.dataset.deleteAlertId));
    }
  });

  document.getElementById("alerts-notifications-list")?.addEventListener("click", (e) => {
    const readBtn = e.target.closest("[data-read-notif-id]");
    if (readBtn) {
      handleMarkNotificationsRead(Number(readBtn.dataset.readNotifId), false);
    }
  });

  document.getElementById("btn-mark-all-read")?.addEventListener("click", () => {
    handleMarkNotificationsRead(null, true);
  });

  document.getElementById("btn-copy-support-footer")?.addEventListener("click", (e) => {
    copySupportEmail(e.currentTarget);
  });

  document.getElementById("btn-copy-support-alerts")?.addEventListener("click", (e) => {
    copySupportEmail(e.currentTarget);
  });

  syncAlertFormConditionUI();
}

document.addEventListener("DOMContentLoaded", () => {
  purgeLegacyWatchlistStorage();
  wireEvents();
  wireAuthEvents();
  wireAlertsAndSupportEvents();
  updateWatchlistCountBadge();
  updateNotificationBellBadge();
  applyViewMode(document);
  loadPublicEmailConfig();
  loadFallbackJSON();
  renderWatchlist(false);
  loadAlertsAndNotifications(false);
  loadMarketTicker();
  setInterval(loadMarketTicker, 900000);
  setInterval(() => {
    if (getSavedUserEmail() || getSavedUserId()) {
      loadAlertsAndNotifications(false);
    }
  }, 180000);
});
