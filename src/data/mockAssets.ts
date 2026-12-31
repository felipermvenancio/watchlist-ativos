import { MOCK_STOCKS } from './catalogStocks';
import { MOCK_ETFS_AND_CRYPTO } from './catalogEtfsCrypto';
import type {
  ChartTimeframe,
  MockAsset,
  PricePoint,
  SearchResultItem,
} from './assetTypes';

export * from './assetTypes';

export const QUICK_SWITCHER_TICKERS = [
  'NVDA',
  'AAPL',
  'MSFT',
  'SPY',
  'QQQ',
  'BTC',
  'ETH',
] as const;

export const DEFAULT_EXPLORE_TICKER = 'NVDA';
export const DEFAULT_ASSET_TICKER = 'SPY';

export const MOCK_ASSETS: MockAsset[] = [...MOCK_STOCKS, ...MOCK_ETFS_AND_CRYPTO];

const TICKER_ALIASES: Record<string, string> = {
  'BTC-USD': 'BTC',
  'ETH-USD': 'ETH',
  'SOL-USD': 'SOL',
  'BNB-USD': 'BNB',
  'XRP-USD': 'XRP',
  'LINK-USD': 'LINK',
  'BRK.B': 'BRK-B',
};

export function normalizeDisplayTicker(ticker: string): string {
  const upper = ticker.trim().toUpperCase();
  return TICKER_ALIASES[upper] ?? upper;
}

export function findMockAssetByTicker(ticker: string): MockAsset | undefined {
  const normalized = normalizeDisplayTicker(ticker);
  return MOCK_ASSETS.find((asset) => asset.ticker.toUpperCase() === normalized);
}

export function getAssetByTicker(ticker: string): MockAsset {
  return findMockAssetByTicker(ticker) ?? MOCK_ASSETS[0];
}

export function searchMockAssets(query: string): SearchResultItem[] {
  const q = query.trim().toUpperCase();
  const pool = !q
    ? MOCK_ASSETS.slice(0, 12)
    : MOCK_ASSETS.filter(
        (asset) =>
          asset.ticker.toUpperCase().includes(q) ||
          asset.name.toUpperCase().includes(q) ||
          asset.sector.toUpperCase().includes(q) ||
          asset.category.toUpperCase().includes(q)
      ).sort((a, b) => {
        const aExact = a.ticker.toUpperCase() === q ? 0 : a.ticker.toUpperCase().startsWith(q) ? 1 : 2;
        const bExact = b.ticker.toUpperCase() === q ? 0 : b.ticker.toUpperCase().startsWith(q) ? 1 : 2;
        return aExact - bExact || a.ticker.localeCompare(b.ticker);
      });

  return pool.slice(0, 12).map((asset) => ({
    ticker: asset.ticker,
    name: asset.name,
    category: asset.category,
    sector: asset.sector,
    exchange: asset.category === 'Crypto' ? 'USD Spot' : 'US Market',
  }));
}

/**
 * Return historical price points for `asset` across `1M`, `6M`, `1Y`, or `ALL`.
 * Uses live series from `asset.priceHistory` when available, otherwise generates
 * a deterministic trajectory ending precisely at `asset.price`.
 */
export function getAssetPriceHistory(
  asset: MockAsset,
  timeframe: ChartTimeframe
): PricePoint[] {
  const liveSeries = asset.priceHistory?.[timeframe];
  if (liveSeries && liveSeries.length >= 2) {
    return liveSeries;
  }

  const config: Record<
    ChartTimeframe,
    { points: number; labelFn: (idx: number, total: number) => string; waveScale: number }
  > = {
    '1M': {
      points: 22,
      labelFn: (i, total) => (i === total - 1 ? 'Today' : `Day ${i + 1}`),
      waveScale: 0.28,
    },
    '6M': {
      points: 26,
      labelFn: (i, total) => (i === total - 1 ? 'Today' : `${total - 1 - i}w ago`),
      waveScale: 0.52,
    },
    '1Y': {
      points: 36,
      labelFn: (i, total) => {
        const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        if (i === total - 1) return 'Today';
        return months[Math.floor((i / total) * 12) % 12];
      },
      waveScale: 0.72,
    },
    ALL: {
      points: 48,
      labelFn: (i, total) => {
        if (i === total - 1) return 'Now';
        const year = 2022 + Math.floor((i / total) * 5);
        const q = (Math.floor((i / total) * 20) % 4) + 1;
        return `Q${q} '${String(year).slice(2)}`;
      },
      waveScale: 1.0,
    },
  };

  const { points, labelFn, waveScale } = config[timeframe];
  const periodReturn = asset.timeframeReturns[timeframe] ?? 0.1;
  const safeDenom = Math.max(0.15, 1 + periodReturn);
  const startPrice = asset.price / safeDenom;
  const volAmp = Math.min(0.18, asset.annualVolatility * 0.24 * waveScale);

  const series: PricePoint[] = [];
  for (let i = 0; i < points; i++) {
    const t = i / (points - 1);
    const baseline = startPrice * Math.pow(asset.price / startPrice, t);
    const envelope = Math.sin(Math.PI * t);
    const seed = asset.chartSeed * 0.17 + timeframe.length * 1.3;
    const wave =
      Math.sin(t * 11.5 + seed) * 0.55 +
      Math.cos(t * 23.0 + seed * 1.9) * 0.3 +
      Math.sin(t * 41.0 + seed * 0.7) * 0.15;

    const rawPrice =
      i === points - 1
        ? asset.price
        : Math.max(0.01, baseline * (1 + wave * volAmp * envelope));

    series.push({
      date: labelFn(i, points),
      price: Math.round(rawPrice * 100) / 100,
    });
  }

  return series;
}
