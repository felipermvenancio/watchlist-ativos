import {
  findMockAssetByTicker,
  normalizeDisplayTicker,
  searchMockAssets,
  type AssetCategory,
  type AssetNewsItem,
  type ChartTimeframe,
  type MockAsset,
  type NewsSentiment,
  type PricePoint,
  type SearchResultItem,
} from '../data/mockAssets';

export type DataMode = 'live' | 'demo';

const ENV_API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(
  /\/+$/,
  ''
);

// In production (served directly by FastAPI at usecoreassets.com), use same-origin relative `/api/...`.
// In local Vite dev (`npm run dev`), connect to local FastAPI on http://127.0.0.1:8000.
const API_BASE_URL =
  ENV_API_BASE !== undefined
    ? ENV_API_BASE
    : import.meta.env.DEV
      ? 'http://127.0.0.1:8000'
      : '';

const REQUEST_TIMEOUT_MS = 6500;
const SEARCH_TIMEOUT_MS = 3500;
const OFFLINE_BACKOFF_MS = 15000;

let lastBackendFailureAt = 0;

/** Runtime cache of live-loaded assets so Simulate & Plan can model ANY searched ticker */
const dynamicAssetRegistry = new Map<string, MockAsset>();

export function getRegisteredAsset(ticker: string): MockAsset | undefined {
  return dynamicAssetRegistry.get(normalizeDisplayTicker(ticker));
}

export function getAllKnownAssets(baseAssets: MockAsset[]): MockAsset[] {
  const map = new Map<string, MockAsset>();
  for (const asset of baseAssets) {
    map.set(asset.ticker.toUpperCase(), asset);
  }
  for (const [key, liveAsset] of dynamicAssetRegistry.entries()) {
    map.set(key, liveAsset);
  }
  return Array.from(map.values());
}

function isInOfflineBackoff(): boolean {
  return lastBackendFailureAt > 0 && Date.now() - lastBackendFailureAt < OFFLINE_BACKOFF_MS;
}

async function fetchJsonWithTimeout<T>(
  url: string,
  timeoutMs: number
): Promise<T | null> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) {
      return null;
    }
    const json = (await response.json()) as T;
    lastBackendFailureAt = 0;
    return json;
  } catch {
    lastBackendFailureAt = Date.now();
    return null;
  } finally {
    window.clearTimeout(timer);
  }
}

function normalizeSentiment(raw: unknown): NewsSentiment {
  const s = String(raw || '').toLowerCase();
  if (s === 'bullish') return 'Bullish';
  if (s === 'bearish') return 'Bearish';
  return 'Neutral';
}

function mapLiveNews(rawNews: unknown, ticker: string): AssetNewsItem[] {
  if (!Array.isArray(rawNews)) return [];
  return rawNews
    .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
    .map((item, idx) => ({
      id: String(item.id || `live-${ticker.toLowerCase()}-${idx + 1}`),
      title: String(item.headline || item.title || '').trim(),
      source: String(item.source || 'Yahoo Finance').trim(),
      publishedAt: String(item.date || item.publishedAt || 'Recent').trim(),
      sentiment: normalizeSentiment(item.sentiment || item.sentimentKey),
      summary: String(item.takeaway || item.summary || '').trim(),
      url: typeof item.url === 'string' && item.url ? item.url : undefined,
    }))
    .filter((item) => item.title.length > 0);
}

function buildDynamicFallbackAsset(ticker: string): MockAsset {
  const upper = normalizeDisplayTicker(ticker);
  const isCrypto = upper.endsWith('-USD') || ['DOGE', 'ADA', 'AVAX', 'DOT', 'UNI', 'AAVE', 'SUI'].includes(upper);
  const category: AssetCategory = isCrypto ? 'Crypto' : 'US Stock';
  const basePrice = isCrypto ? 18.5 : 100.0;
  const expectedAnnualReturn = isCrypto ? 0.16 : 0.10;
  const annualVolatility = isCrypto ? 0.65 : 0.28;

  return {
    ticker: upper,
    name: `${upper} (Sample Estimate)`,
    category,
    sector: isCrypto ? 'Digital Asset · USD' : 'US Equity Market',
    price: basePrice,
    dailyChangeDollars: 0.85,
    dailyChangePercent: 0.86,
    ytdReturnPercent: 10.4,
    expectedAnnualReturn,
    annualVolatility,
    dividendYield: isCrypto ? 0 : 0.01,
    beta: isCrypto ? 2.2 : 1.1,
    marketCap: 'Demo Mode',
    fiftyTwoWeekLow: Math.round(basePrice * 0.78 * 100) / 100,
    fiftyTwoWeekHigh: Math.round(basePrice * 1.18 * 100) / 100,
    description: `Offline demo profile for ${upper}. Start the optional FastAPI backend (uvicorn src.api_server:app --reload) to stream live quotes, fundamentals, and US financial news for any US ticker.`,
    metrics: [
      {
        label: 'Data Mode',
        value: 'Demo Fallback',
        sublabel: 'Start FastAPI for Live',
        tooltip: 'This ticker is outside the 32 built-in offline profiles. Run the local FastAPI backend for live Yahoo Finance fundamentals.',
      },
      {
        label: 'Est. Return',
        value: `${(expectedAnnualReturn * 100).toFixed(1)}%`,
        sublabel: 'Category Baseline',
        tooltip: 'Default expected annualized return used for Bear/Base/Bull DCA simulation when live history is offline.',
      },
      {
        label: 'Est. Volatility',
        value: `${(annualVolatility * 100).toFixed(0)}%`,
        sublabel: 'Category Baseline',
        tooltip: 'Default annualized volatility assumption for this asset class in offline demo mode.',
      },
      {
        label: 'Beta',
        value: isCrypto ? '2.20' : '1.10',
        sublabel: 'Category Default',
        tooltip: 'Estimated market sensitivity relative to the S&P 500 (1.00).',
      },
      {
        label: 'Yield',
        value: isCrypto ? '0.00%' : '1.00%',
        sublabel: 'Category Default',
        tooltip: 'Estimated annual dividend or staking yield.',
      },
      {
        label: '52W Range',
        value: `$${(basePrice * 0.78).toFixed(1)} – $${(basePrice * 1.18).toFixed(1)}`,
        sublabel: 'Sample Range',
        tooltip: 'Placeholder range shown in offline demo mode.',
      },
    ],
    horizons: {
      shortTerm: {
        horizonLabel: 'Short-Term',
        windowLabel: '0–1Y',
        stance: 'Neutral · Demo Baseline',
        tone: 'neutral',
        drivers: [
          `Connect the local FastAPI server to pull live 50-day/200-day trend and momentum telemetry for ${upper}.`,
          'Short-term US equity and crypto returns are heavily steered by macro liquidity and earnings guidance.',
          'Use staged Dollar-Cost Averaging to avoid single-day entry timing risk.',
        ],
      },
      mediumTerm: {
        horizonLabel: 'Medium-Term',
        windowLabel: '1–5Y',
        stance: 'Balanced · Cycle-Driven',
        tone: 'neutral',
        drivers: [
          'Medium-term outcomes depend on revenue compounding, margin stability, and valuation discipline.',
          `Default ${category} volatility profile (${(annualVolatility * 100).toFixed(0)}%) drives Bear/Base/Bull spreads in Simulate & Plan.`,
          'Diversifying across broad US ETFs reduces single-asset execution risk.',
        ],
      },
      longTerm: {
        horizonLabel: 'Long-Term',
        windowLabel: '5Y+',
        stance: 'Compounding Focus',
        tone: 'bullish',
        drivers: [
          'Longer 10–30 year horizons amplify the compounding gap between Total Contributed Capital and portfolio value.',
          'Click "Simulate DCA" above to stress-test monthly contribution plans under Conservative, Moderate, and Aggressive presets.',
          'Run Full Live Mode to inspect live multi-year historical trajectories for any US ticker.',
        ],
      },
    },
    bullCase: [
      `Run Full Live Mode to load real-time fundamentals, margins, and multi-year history for ${upper}.`,
      'Systematic monthly DCA smooths volatility across market cycles.',
    ],
    bearCase: [
      'Offline demo mode uses category-level return and volatility defaults rather than live quotes.',
      'Single-asset concentration carries higher drawdown risk than broad S&P 500 ETFs.',
    ],
    keyRisks: [
      {
        title: 'Offline Sample Profile',
        severity: 'Moderate',
        detail: `Live quotes for ${upper} require running the local FastAPI backend alongside Vite.`,
      },
    ],
    news: [
      {
        id: `demo-fallback-${upper.toLowerCase()}-1`,
        title: `Live US Financial News Available for ${upper} When FastAPI Backend Is Running`,
        source: 'CoreAssets',
        publishedAt: 'Demo Mode',
        sentiment: 'Neutral',
        summary: 'Start uvicorn src.api_server:app --reload to fetch live Reuters, Bloomberg, CNBC, and Yahoo Finance articles for any US ticker.',
      },
    ],
    chartSeed: upper.split('').reduce((acc, ch) => acc + ch.charCodeAt(0), 500),
    timeframeReturns: { '1M': 0.02, '6M': 0.08, '1Y': 0.14, ALL: 0.65 },
    dataSource: 'demo',
  };
}

interface ApiSearchResponse {
  status?: string;
  results?: SearchResultItem[];
}

interface ApiAssetResponse {
  status?: string;
  asset?: MockAsset & { priceHistory?: Partial<Record<ChartTimeframe, PricePoint[]>> };
}

interface ApiNewsResponse {
  status?: string;
  news?: unknown[];
}

/**
 * Search US stocks, US ETFs, and cryptocurrencies.
 * Tries live FastAPI `/api/search` first and gracefully falls back to the 32-asset demo catalog.
 */
export async function searchAssets(
  query: string
): Promise<{ results: SearchResultItem[]; mode: DataMode }> {
  const trimmed = query.trim();

  if (!isInOfflineBackoff()) {
    const data = await fetchJsonWithTimeout<ApiSearchResponse>(
      `${API_BASE_URL}/api/search?q=${encodeURIComponent(trimmed)}`,
      SEARCH_TIMEOUT_MS
    );
    if (data && data.status === 'ok' && Array.isArray(data.results)) {
      return { results: data.results, mode: 'live' };
    }
  }

  return { results: searchMockAssets(trimmed), mode: 'demo' };
}

/**
 * Fetch complete asset study profile + US-sourced news.
 * Tries live FastAPI `/api/asset/{ticker}` and `/api/news/{ticker}` first,
 * falling back seamlessly to the expanded 32-asset `mockAssets.ts` catalog.
 */
export async function fetchAssetProfile(
  rawTicker: string
): Promise<{ asset: MockAsset; mode: DataMode; notice?: string }> {
  const displayTicker = normalizeDisplayTicker(rawTicker);
  const mockMatch = findMockAssetByTicker(displayTicker);

  if (!isInOfflineBackoff()) {
    const [assetResp, newsResp] = await Promise.all([
      fetchJsonWithTimeout<ApiAssetResponse>(
        `${API_BASE_URL}/api/asset/${encodeURIComponent(displayTicker)}`,
        REQUEST_TIMEOUT_MS
      ),
      fetchJsonWithTimeout<ApiNewsResponse>(
        `${API_BASE_URL}/api/news/${encodeURIComponent(displayTicker)}?limit=8`,
        REQUEST_TIMEOUT_MS
      ),
    ]);

    if (assetResp && assetResp.status === 'ok' && assetResp.asset) {
      const liveNews = mapLiveNews(newsResp?.news, displayTicker);
      const mergedAsset: MockAsset = {
        ...assetResp.asset,
        ticker: normalizeDisplayTicker(assetResp.asset.ticker || displayTicker),
        news: liveNews.length > 0 ? liveNews : mockMatch?.news ?? [],
        chartSeed: mockMatch?.chartSeed ?? 777,
        dataSource: 'live',
      };
      dynamicAssetRegistry.set(mergedAsset.ticker.toUpperCase(), mergedAsset);
      return { asset: mergedAsset, mode: 'live' };
    }
  }

  if (mockMatch) {
    return { asset: { ...mockMatch, dataSource: 'demo' }, mode: 'demo' };
  }

  const fallback = buildDynamicFallbackAsset(displayTicker);
  dynamicAssetRegistry.set(fallback.ticker.toUpperCase(), fallback);
  return {
    asset: fallback,
    mode: 'demo',
    notice: `Showing offline demo baseline for ${fallback.ticker}. Start the FastAPI backend for live quotes and US financial news.`,
  };
}
