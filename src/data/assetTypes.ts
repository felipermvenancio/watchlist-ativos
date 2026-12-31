export type AssetCategory = 'US Stock' | 'US ETF' | 'Crypto';
export type StanceTone = 'bullish' | 'neutral' | 'bearish';
export type NewsSentiment = 'Bullish' | 'Neutral' | 'Bearish';
export type RiskSeverity = 'High' | 'Elevated' | 'Moderate';
export type ChartTimeframe = '1M' | '6M' | '1Y' | 'ALL';

export interface HorizonCardData {
  horizonLabel: string;
  windowLabel: string;
  stance: string;
  tone: StanceTone;
  drivers: string[];
}

export interface KeyRiskItem {
  title: string;
  severity: RiskSeverity;
  detail: string;
}

export interface AssetNewsItem {
  id: string;
  title: string;
  source: string;
  publishedAt: string;
  sentiment: NewsSentiment;
  summary: string;
  url?: string;
}

export interface EducationalMetric {
  label: string;
  value: string;
  sublabel?: string;
  tooltip: string;
}

export interface PricePoint {
  date: string;
  price: number;
}

export interface MockAsset {
  ticker: string;
  name: string;
  category: AssetCategory;
  sector: string;
  price: number;
  dailyChangeDollars: number;
  dailyChangePercent: number;
  ytdReturnPercent?: number;
  /** Baseline expected annualized total return (decimal, e.g. 0.098 = 9.8%) */
  expectedAnnualReturn: number;
  /** Historical annualized volatility / standard deviation (decimal, e.g. 0.16 = 16%) */
  annualVolatility: number;
  /** Annual dividend / staking yield (decimal, e.g. 0.013 = 1.3%) */
  dividendYield: number;
  beta: number;
  marketCap: string;
  fiftyTwoWeekLow: number;
  fiftyTwoWeekHigh: number;
  description: string;
  metrics: EducationalMetric[];
  horizons: {
    shortTerm: HorizonCardData;
    mediumTerm: HorizonCardData;
    longTerm: HorizonCardData;
  };
  bullCase: string[];
  bearCase: string[];
  keyRisks: KeyRiskItem[];
  news: AssetNewsItem[];
  /** Deterministic seed for fallback price curve generation */
  chartSeed: number;
  /** Return profiles across 1M, 6M, 1Y, ALL (5Y) */
  timeframeReturns: Record<ChartTimeframe, number>;
  /** Optional live historical series returned by the FastAPI backend */
  priceHistory?: Partial<Record<ChartTimeframe, PricePoint[]>>;
  /** Data origin tag for UI badge */
  dataSource?: 'live' | 'demo';
}

export interface SearchResultItem {
  ticker: string;
  name: string;
  category: AssetCategory;
  sector: string;
  exchange?: string;
}
