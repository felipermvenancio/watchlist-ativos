/* ==========================================================================
 * CoreAssets — Professional Chart & Historical DCA Simulator Controller
 * ========================================================================== */
(function () {
  "use strict";

  const API_ORIGIN =
    typeof window !== "undefined" &&
    window.location &&
    window.location.origin &&
    window.location.origin !== "null"
      ? window.location.origin
      : "";
  const API_SVC = `${API_ORIGIN}/api/svc`;
  let _lastModalKey = "";
  let _activeModalTicker = "";
  let _chartReqId = 0;
  let _chartAbortController = null;
  let _modalDcaReqId = 0;
  let _modalDcaAbortController = null;

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isCryptoTicker(ticker) {
    const t = String(ticker || "").trim().toUpperCase();
    return t.endsWith("-USD") || t.endsWith("-USDT");
  }

  function currencyPrefix() {
    return "$";
  }

  function fmtNum(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toLocaleString("en-US", {
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }

  function fmtSignedPct(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    return `${n >= 0 ? "+" : ""}${fmtNum(n, dec)}%`;
  }

  function toneClass(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "";
    return Number(v) >= 0 ? "svc-pos" : "svc-neg";
  }

  const SVC_ASSET_FALLBACK_MSG =
    "Unable to load this asset right now. Please try again.";
  const SVC_FRIENDLY_ERROR_MSG =
    "Service temporarily unavailable. Please try again shortly.";
  const SVC_CHART_LOADING_HTML =
    '<div class="muted" style="display:flex;align-items:center;justify-content:center;gap:10px;min-height:220px;font-size:0.84rem;">' +
    '<span class="spinner" aria-hidden="true"></span>' +
    '<span>Loading price and volume chart…</span>' +
    '</div>';

  function renderSvcErrorState(el, err, fallback = SVC_ASSET_FALLBACK_MSG) {
    if (!el) return;
    const msg =
      (err && typeof err.friendlyMessage === "string" && err.friendlyMessage.trim()) ||
      (err && (err.isTimeout || err.isNetworkError) ? SVC_FRIENDLY_ERROR_MSG : fallback);
    el.innerHTML = `<div class="error-state">${esc(msg)}</div>`;
  }

  function waitWithSignal(ms, externalSignal) {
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

  async function extractSvcErrorMessage(resp, fallback = SVC_ASSET_FALLBACK_MSG) {
    if (!resp) return fallback;
    try {
      const payload = await resp.clone().json();
      const msg = payload?.message || payload?.error || payload?.detail;
      if (typeof msg === "string" && msg.trim()) {
        return msg.trim();
      }
    } catch {
      // ignore non-JSON body
    }
    return fallback;
  }

  async function fetchJsonOnce(fullUrl, opts = {}, timeoutMs = 15000) {
    const controller = new AbortController();
    const externalSignal = opts && opts.signal ? opts.signal : null;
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
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const fetchOpts = Object.assign({ cache: "no-store" }, opts, { signal: controller.signal });
      const r = await fetch(fullUrl, fetchOpts);
      if (!r.ok) {
        const msg = await extractSvcErrorMessage(r, SVC_ASSET_FALLBACK_MSG);
        const err = new Error(msg);
        err.status = r.status;
        err.isServerError = r.status >= 500;
        err.friendlyMessage = msg;
        throw err;
      }
      return await r.json();
    } catch (err) {
      if (err && err.name === "AbortError") {
        if (cancelledExternally) {
          const cErr = new Error("Request cancelled.");
          cErr.name = "AbortError";
          cErr.isCancelled = true;
          throw cErr;
        }
        const tErr = new Error("Request timed out.");
        tErr.name = "AbortError";
        tErr.isTimeout = true;
        throw tErr;
      }
      if (err && !err.status && !err.isCancelled) {
        err.isNetworkError = true;
      }
      throw err;
    } finally {
      clearTimeout(timer);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    }
  }

  async function fetchJsonWithTimeout(fullUrl, opts = {}, timeoutMs = 15000) {
    try {
      return await fetchJsonOnce(fullUrl, opts, timeoutMs);
    } catch (err) {
      if (err && !err.isCancelled && (err.isTimeout || err.isNetworkError)) {
        await waitWithSignal(2000, opts && opts.signal ? opts.signal : null);
        return await fetchJsonOnce(fullUrl, opts, timeoutMs);
      }
      throw err;
    }
  }

  async function getJson(path, opts = {}) {
    const sep = path.includes("?") ? "&" : "?";
    return fetchJsonWithTimeout(`${API_SVC}${path}${sep}_t=${Date.now()}`, opts);
  }

  async function getAssetJson(ticker, endpoint, query = "", opts = {}) {
    const qs = query ? `${query}&_t=${Date.now()}` : `_t=${Date.now()}`;
    return fetchJsonWithTimeout(`${API_ORIGIN}/api/asset/${encodeURIComponent(ticker)}/${endpoint}?${qs}`, opts);
  }

  async function postJson(path, body) {
    return fetchJsonWithTimeout(`${API_SVC}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  function clearPlot(elId) {
    const el = document.getElementById(elId);
    if (!el) return;
    if (window.Plotly && typeof window.Plotly.purge === "function") {
      try {
        window.Plotly.purge(el);
      } catch {
        // ignore
      }
    }
    el.innerHTML = "";
  }

  function renderPlotly(elId, figure) {
    const el = document.getElementById(elId);
    if (!el) return;
    if (!window.Plotly || !figure || !Array.isArray(figure.data)) {
      clearPlot(elId);
      return;
    }
    const layout = Object.assign({}, figure.layout || {}, { autosize: true });
    window.Plotly.react(el, figure.data, layout, {
      responsive: true,
      displaylogo: false,
      modeBarButtonsToRemove: ["lasso2d", "select2d"],
    });
  }

  /* ------------------------------------------------------------------------
   * 1. PROFESSIONAL CHART (PLOTLY): PRICE + VOLUME (3 YEARS)
   * ------------------------------------------------------------------------ */
  function setChartNeutralState(pendingTicker = "") {
    const metaEl = document.getElementById("svc-chart-meta");
    const plotEl = document.getElementById("svc-chart-price");
    clearPlot("svc-chart-price");
    if (pendingTicker) {
      if (metaEl) metaEl.textContent = "Loading…";
      if (plotEl) plotEl.innerHTML = SVC_CHART_LOADING_HTML;
    } else {
      if (metaEl) metaEl.textContent = "";
    }
  }

  async function loadChartsForTicker(ticker) {
    const cleanTicker = String(ticker || "").trim().toUpperCase();
    const metaEl = document.getElementById("svc-chart-meta");
    const plotEl = document.getElementById("svc-chart-price");

    if (!cleanTicker || cleanTicker === "—") {
      setChartNeutralState("");
      return;
    }

    if (_chartAbortController) {
      try {
        _chartAbortController.abort();
      } catch {
        // ignore
      }
    }
    const controller = new AbortController();
    _chartAbortController = controller;
    const reqId = ++_chartReqId;

    setChartNeutralState(cleanTicker);

    try {
      const chartRes = await getAssetJson(cleanTicker, "chart", "", { signal: controller.signal });
      if (reqId !== _chartReqId || _activeModalTicker !== cleanTicker) return;

      if (
        chartRes &&
        chartRes.status === "ok" &&
        chartRes.plotly &&
        Array.isArray(chartRes.plotly.data) &&
        chartRes.plotly.data.length > 0
      ) {
        if (plotEl) plotEl.innerHTML = "";
        renderPlotly("svc-chart-price", chartRes.plotly);
        if (metaEl) {
          const ret3y =
            chartRes.period_return_3y_pct !== null && chartRes.period_return_3y_pct !== undefined
              ? ` · 3Y: ${fmtSignedPct(chartRes.period_return_3y_pct)}`
              : "";
          metaEl.textContent = `${chartRes.currency || "USD"} · ${chartRes.candles_count || 0} sessions${ret3y}`;
        }
      } else {
        clearPlot("svc-chart-price");
        if (metaEl) metaEl.textContent = "";
        if (plotEl) {
          plotEl.innerHTML =
            '<div class="muted" style="display:flex;align-items:center;justify-content:center;min-height:140px;font-size:0.84rem;">Chart data unavailable for this period.</div>';
        }
      }
    } catch (err) {
      if (err && err.isCancelled) return;
      if (reqId !== _chartReqId || _activeModalTicker !== cleanTicker) return;
      clearPlot("svc-chart-price");
      if (metaEl) metaEl.textContent = "";
      renderSvcErrorState(plotEl, err);
    }
  }

  /* ------------------------------------------------------------------------
   * 2. HISTORICAL DCA SIMULATOR & BROKERAGE CSV IMPORT
   * ------------------------------------------------------------------------ */
  function renderDcaOutput(d, resultElId, plotElId) {
    const el = document.getElementById(resultElId);
    if (!el) return;
    if (!d || d.status !== "ok") {
      el.innerHTML = `<p class="svc-note">${esc(d?.message || "Unable to simulate DCA for this asset.")}</p>`;
      clearPlot(plotElId);
      return;
    }

    const pref = currencyPrefix(d.ticker);
    const isCrypto = isCryptoTicker(d.ticker);
    const realPct = d.real_total_return_pct ?? d.pnl_pct;
    const sp = d.sp500_benchmark || {};
    const hasSp = Boolean(sp.applicable && sp.available);
    const spRefPct = sp.dca_return_pct ?? sp.period_return_pct ?? null;
    const alphaPct = sp.alpha_dca_vs_sp500_pct ?? sp.alpha_vs_sp500_index_pct ?? null;

    const spKpiHtml = isCrypto
      ? `
        <div class="svc-kpi">
          <span>Equity Benchmark</span>
          <strong class="muted" style="font-size:0.8rem;">Isolated (Crypto)</strong>
          <small>No S&amp;P 500 comparison</small>
        </div>`
      : hasSp
        ? `
        <div class="svc-kpi">
          <span>S&amp;P 500 (same period)</span>
          <strong class="${toneClass(spRefPct)}">${fmtSignedPct(spRefPct)}</strong>
          <small>Index window: ${fmtSignedPct(sp.period_return_pct)} · Alpha: <b class="${toneClass(alphaPct)}">${alphaPct !== null ? `${alphaPct >= 0 ? "+" : ""}${fmtNum(alphaPct, 2)} pp` : "—"}</b></small>
        </div>`
        : `
        <div class="svc-kpi">
          <span>S&amp;P 500 (same period)</span>
          <strong>Unavailable</strong>
          <small>No ^GSPC data for window</small>
        </div>`;

    const divSub = isCrypto
      ? "Crypto (no dividends)"
      : `Est. dividends: ${pref}${fmtNum(d.dividends_received_estimate, 2)}`;

    el.innerHTML = `
      <div class="svc-kpis">
        <div class="svc-kpi">
          <span>Total Return (DCA)</span>
          <strong class="${toneClass(realPct)}">${fmtSignedPct(realPct)}</strong>
          <small>P&amp;L: ${pref}${fmtNum(d.pnl, 2)}</small>
        </div>
        <div class="svc-kpi">
          <span>Final Value</span>
          <strong>${pref}${fmtNum(d.current_value, 2)}</strong>
          <small>Invested: ${pref}${fmtNum(d.total_invested, 2)} (${esc(d.contributions)}x)</small>
        </div>
        <div class="svc-kpi">
          <span>DCA Average Cost</span>
          <strong>${pref}${fmtNum(d.average_price, 2)}</strong>
          <small>Current: ${pref}${fmtNum(d.last_price, 2)} · ${esc(divSub)}</small>
        </div>
        <div class="svc-kpi">
          <span>Lump Sum (Start)</span>
          <strong class="${toneClass(d.lump_sum?.pnl_pct)}">${fmtSignedPct(d.lump_sum?.pnl_pct)}</strong>
          <small>Winner: ${esc(d.winner)}</small>
        </div>
        ${spKpiHtml}
      </div>
      <p class="svc-note">
        <strong>${esc(d.return_methodology || "Total Return")}:</strong> Window ${esc(d.period?.start)} → ${esc(d.period?.end)}. ${esc(d.disclaimer || "")}
      </p>
    `;

    const curve = Array.isArray(d.curve) ? d.curve : [];
    if (curve.length > 2 && window.Plotly) {
      const dates = curve.map((p) => p.date);
      const traces = [
        {
          x: dates,
          y: curve.map((p) => p.dca_value),
          mode: "lines",
          name: `${d.ticker} · DCA (Total Return)`,
          line: { color: "#10B981", width: 2.3 },
        },
        {
          x: dates,
          y: curve.map((p) => p.invested),
          mode: "lines",
          name: "Total Invested",
          line: { color: "#94A3B8", width: 1.5, dash: "dash" },
        },
      ];
      if (!isCrypto && curve.some((p) => p.sp500_dca_value !== undefined && p.sp500_dca_value !== null)) {
        traces.push({
          x: dates,
          y: curve.map((p) => p.sp500_dca_value),
          mode: "lines",
          name: "S&P 500 (same contributions)",
          line: { color: "#F59E0B", width: 1.9, dash: "dot" },
        });
      }
      renderPlotly(plotElId, {
        data: traces,
        layout: {
          title: { text: `${d.ticker} — DCA Portfolio Growth (Total Return${!isCrypto ? " vs. S&P 500" : ""})`, font: { size: 12, color: "#F1F5F9" } },
          paper_bgcolor: "#0B1120",
          plot_bgcolor: "#0A192F",
          font: { color: "#94A3B8", size: 10.5 },
          margin: { l: 48, r: 24, t: 36, b: 32 },
          hovermode: "x unified",
          legend: { orientation: "h", y: 1.14, x: 0 },
          xaxis: { gridcolor: "#1E293B" },
          yaxis: { gridcolor: "#1E293B" },
        },
      });
    } else {
      clearPlot(plotElId);
    }
  }

  async function runDcaSimulation(ticker, amount, freq, years, resultElId, plotElId) {
    const el = document.getElementById(resultElId);
    const isModalDca = resultElId === "svc-dca-result";
    let fetchOpts = {};
    let reqId = 0;

    if (isModalDca) {
      if (_modalDcaAbortController) {
        try {
          _modalDcaAbortController.abort();
        } catch {
          // ignore
        }
      }
      _modalDcaAbortController = new AbortController();
      fetchOpts = { signal: _modalDcaAbortController.signal };
      reqId = ++_modalDcaReqId;
    }

    clearPlot(plotElId);
    if (el) el.innerHTML = `<span class="muted">Calculating historical DCA with dividend-adjusted prices…</span>`;
    try {
      const qs = new URLSearchParams({
        amount: String(amount || 500),
        frequency: String(freq || "mensal"),
        years: String(years || 3),
      });
      const d = await getJson(`/dca/${encodeURIComponent(ticker)}?${qs.toString()}`, fetchOpts);
      if (isModalDca && (reqId !== _modalDcaReqId || _activeModalTicker !== String(ticker || "").trim().toUpperCase())) {
        return;
      }
      renderDcaOutput(d, resultElId, plotElId);
    } catch (err) {
      if (err && err.isCancelled) return;
      if (isModalDca && reqId !== _modalDcaReqId) return;
      renderSvcErrorState(el, err);
      clearPlot(plotElId);
    }
  }

  function renderCsvPortfolioResult(d, targetElId) {
    const el = document.getElementById(targetElId);
    if (!el) return;
    if (!d || d.status !== "ok") {
      el.innerHTML = `<p class="svc-note svc-neg">${esc(d?.message || "Invalid CSV. Use columns: date, ticker, side, quantity, price.")}</p>`;
      return;
    }
    const positions = Array.isArray(d.positions) ? d.positions : [];
    const sum = d.portfolio_summary;
    const sp = sum?.sp500_benchmark || {};
    const spPct = sp.dca_return_pct ?? sp.period_return_pct ?? null;
    const alpha = sp.alpha_vs_sp500_pct ?? null;

    const summaryHtml = sum
      ? `
      <div class="svc-kpis">
        <div class="svc-kpi">
          <span>Portfolio Total Return</span>
          <strong class="${toneClass(sum.real_total_return_pct)}">${fmtSignedPct(sum.real_total_return_pct)}</strong>
          <small>Total P&amp;L: $${fmtNum(sum.real_pnl, 2)}</small>
        </div>
        <div class="svc-kpi">
          <span>Total Value (w/ Dividends)</span>
          <strong>$${fmtNum(sum.real_total_value, 2)}</strong>
          <small>Cost: $${fmtNum(sum.total_invested, 2)} · Div: +$${fmtNum(sum.dividends_received, 2)}</small>
        </div>
        <div class="svc-kpi">
          <span>S&amp;P 500 (${esc(sum.start_date)} → ${esc(sum.end_date)})</span>
          <strong class="${toneClass(spPct)}">${sp.available ? fmtSignedPct(spPct) : "—"}</strong>
          <small>Index return: ${fmtSignedPct(sp.period_return_pct)} · Alpha: <b class="${toneClass(alpha)}">${alpha !== null ? `${alpha >= 0 ? "+" : ""}${fmtNum(alpha, 2)} pp` : "—"}</b></small>
        </div>
      </div>`
      : "";

    const rowsHtml = positions
      .map(
        (p) => `
        <tr>
          <td><strong>${esc(p.ticker)}</strong></td>
          <td>${fmtNum(p.quantity, 4)}</td>
          <td>$${fmtNum(p.average_price, 2)}</td>
          <td>${p.last_price !== undefined ? `$${fmtNum(p.last_price, 2)}` : "—"}</td>
          <td>${p.dividends_received !== undefined ? `+$${fmtNum(p.dividends_received, 2)}` : "—"}</td>
          <td class="${toneClass(p.real_return_pct)}"><strong>${p.real_return_pct !== undefined ? fmtSignedPct(p.real_return_pct) : "—"}</strong></td>
        </tr>`
      )
      .join("");

    el.innerHTML = `
      ${summaryHtml}
      <table class="svc-table" style="margin-top:6px;">
        <thead>
          <tr>
            <th>Ticker</th>
            <th>Qty</th>
            <th>Avg Cost</th>
            <th>Last Price</th>
            <th>Dividends</th>
            <th>Total Return</th>
          </tr>
        </thead>
        <tbody>${rowsHtml || `<tr><td colspan="6">No open consolidated positions.</td></tr>`}</tbody>
      </table>
      <p class="svc-note">Orders processed: ${esc(d.rows_processed)} · Methodology: Total Return (current market value + dividends received over the window) benchmarked against the S&amp;P 500.</p>
    `;
  }

  function wireCsvWidget(fileId, textId, sampleBtnId, evalBtnId, resultId) {
    const fileInput = document.getElementById(fileId);
    const textArea = document.getElementById(textId);
    const sampleBtn = document.getElementById(sampleBtnId);
    const evalBtn = document.getElementById(evalBtnId);

    if (fileInput && textArea) {
      fileInput.addEventListener("change", () => {
        const f = fileInput.files && fileInput.files[0];
        if (!f) return;
        const reader = new FileReader();
        reader.onload = () => {
          textArea.value = String(reader.result || "");
        };
        reader.readAsText(f);
      });
    }

    if (sampleBtn && textArea) {
      sampleBtn.addEventListener("click", () => {
        const refTk = _activeModalTicker && !isCryptoTicker(_activeModalTicker) ? _activeModalTicker : "AAPL";
        textArea.value = [
          "date,ticker,side,quantity,price",
          `2023-05-15,${refTk},BUY,10,172.50`,
          "2023-11-20,MSFT,BUY,5,375.00",
          `2024-04-10,${refTk},BUY,8,169.80`,
        ].join("\n");
      });
    }

    if (evalBtn && textArea) {
      evalBtn.addEventListener("click", async () => {
        const content = (textArea.value || "").trim();
        const resEl = document.getElementById(resultId);
        if (!content) {
          if (resEl) resEl.innerHTML = `<p class="svc-note svc-warn">Select a CSV file or paste your brokerage trade records above.</p>`;
          return;
        }
        if (resEl) resEl.innerHTML = `<span class="muted">Consolidating portfolio, dividends, and S&amp;P 500 benchmark…</span>`;
        evalBtn.disabled = true;
        try {
          const data = await postJson("/portfolio/import-csv", { content, evaluate_market: true });
          renderCsvPortfolioResult(data, resultId);
        } catch (err) {
          renderSvcErrorState(resEl, err, SVC_FRIENDLY_ERROR_MSG);
        } finally {
          evalBtn.disabled = false;
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
   * 3. ASSET MODAL SERVICES ORCHESTRATION
   * ------------------------------------------------------------------------ */
  function resetAssetServicesModal(pendingTicker = "") {
    const cleanPending = String(pendingTicker || "").trim().toUpperCase();
    if (_chartAbortController) {
      try {
        _chartAbortController.abort();
      } catch {
        // ignore
      }
      _chartAbortController = null;
    }
    if (_modalDcaAbortController) {
      try {
        _modalDcaAbortController.abort();
      } catch {
        // ignore
      }
      _modalDcaAbortController = null;
    }
    _chartReqId += 1;
    _modalDcaReqId += 1;
    _activeModalTicker = "";
    _lastModalKey = "";

    setChartNeutralState(cleanPending);
    clearPlot("svc-dca-plot");
    const dcaRes = document.getElementById("svc-dca-result");
    if (dcaRes) {
      dcaRes.innerHTML = cleanPending
        ? '<span class="muted">Waiting for asset data…</span>'
        : "Set parameters above and click Run DCA.";
    }
  }

  window.resetAssetServicesModal = resetAssetServicesModal;

  function loadAssetServices(rawTicker) {
    const ticker = String(rawTicker || "").trim().toUpperCase();
    if (!ticker || ticker === "—") {
      setChartNeutralState("");
      return;
    }
    _activeModalTicker = ticker;

    const amt = Number(document.getElementById("svc-dca-amount")?.value || 500);
    const freq = document.getElementById("svc-dca-freq")?.value || "mensal";
    const yrs = Number(document.getElementById("svc-dca-years")?.value || 3);

    loadChartsForTicker(ticker);
    runDcaSimulation(ticker, amt, freq, yrs, "svc-dca-result", "svc-dca-plot");
  }

  function initServicesHooks() {
    const modalDcaForm = document.getElementById("svc-dca-form");
    if (modalDcaForm) {
      modalDcaForm.addEventListener("submit", (e) => {
        e.preventDefault();
        if (!_activeModalTicker) return;
        const amt = Number(document.getElementById("svc-dca-amount")?.value || 500);
        const freq = document.getElementById("svc-dca-freq")?.value || "mensal";
        const yrs = Number(document.getElementById("svc-dca-years")?.value || 3);
        runDcaSimulation(_activeModalTicker, amt, freq, yrs, "svc-dca-result", "svc-dca-plot");
      });
    }

    const pageDcaForm = document.getElementById("svc-page-dca-form");
    if (pageDcaForm) {
      pageDcaForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const tk = (document.getElementById("svc-page-dca-ticker")?.value || "AAPL").trim().toUpperCase();
        const amt = Number(document.getElementById("svc-page-dca-amount")?.value || 500);
        const freq = document.getElementById("svc-page-dca-freq")?.value || "mensal";
        const yrs = Number(document.getElementById("svc-page-dca-years")?.value || 3);
        if (tk) runDcaSimulation(tk, amt, freq, yrs, "svc-page-dca-result", "svc-page-dca-plot");
      });
    }

    wireCsvWidget("svc-csv-file", "svc-csv-text", "btn-svc-csv-sample", "btn-svc-csv-eval", "svc-csv-result");
    wireCsvWidget("svc-page-csv-file", "svc-page-csv-text", "btn-svc-page-csv-sample", "btn-svc-page-csv-eval", "svc-page-csv-result");

    const modalBody = document.getElementById("modal-content-body") || document.getElementById("modal-body");
    if (modalBody) {
      const obs = new MutationObserver(() => {
        if (!modalBody.classList.contains("hidden")) {
          const badgeTk = (document.getElementById("modal-ticker-badge")?.textContent || "").trim().toUpperCase();
          const key = `${badgeTk}@${Date.now().toString().slice(0, -3)}`;
          if (badgeTk && badgeTk !== "—") {
            if (key !== _lastModalKey) {
              _lastModalKey = key;
              loadAssetServices(badgeTk);
            }
          } else {
            setChartNeutralState("");
          }
        }
      });
      obs.observe(modalBody, { attributes: true, attributeFilter: ["class"] });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initServicesHooks);
  } else {
    initServicesHooks();
  }
})();
