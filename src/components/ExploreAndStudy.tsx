import React, { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Clock,
  Info,
  Newspaper,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  getAssetPriceHistory,
  type ChartTimeframe,
  type MockAsset,
  type NewsSentiment,
  type RiskSeverity,
  type StanceTone,
} from '../data/mockAssets';
import { formatPercent, formatUsd } from '../utils/formatters';

interface ExploreAndStudyProps {
  asset: MockAsset;
  onSimulateDca: (ticker: string) => void;
}

const TIMEFRAMES: ChartTimeframe[] = ['1M', '6M', '1Y', 'ALL'];

function getStanceBadgeClasses(tone: StanceTone): string {
  if (tone === 'bullish') {
    return 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/25';
  }
  if (tone === 'bearish') {
    return 'bg-rose-500/10 text-rose-400 border border-rose-500/25';
  }
  return 'bg-amber-500/10 text-amber-400 border border-amber-500/25';
}

function getSentimentBadgeClasses(sentiment: NewsSentiment): string {
  if (sentiment === 'Bullish') {
    return 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/25';
  }
  if (sentiment === 'Bearish') {
    return 'bg-rose-500/10 text-rose-400 border border-rose-500/25';
  }
  return 'bg-amber-500/10 text-amber-400 border border-amber-500/25';
}

function getSeverityBadgeClasses(severity: RiskSeverity): string {
  if (severity === 'High') {
    return 'bg-rose-500/10 text-rose-400 border border-rose-500/25';
  }
  if (severity === 'Elevated') {
    return 'bg-amber-500/10 text-amber-400 border border-amber-500/25';
  }
  return 'bg-zinc-800 text-zinc-300 border border-zinc-700';
}

function getCategoryBadgeClasses(category: MockAsset['category']): string {
  if (category === 'Crypto') {
    return 'bg-amber-500/10 text-amber-300 border border-amber-500/25';
  }
  if (category === 'US ETF') {
    return 'bg-indigo-500/10 text-indigo-300 border border-indigo-500/25';
  }
  return 'bg-sky-500/10 text-sky-300 border border-sky-500/25';
}

interface PriceTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: { date: string; price: number } }>;
  ticker: string;
}

const PriceChartTooltip: React.FC<PriceTooltipProps> = ({ active, payload, ticker }) => {
  if (!active || !payload || payload.length === 0) return null;
  const point = payload[0].payload;
  return (
    <div className="rounded-lg border border-zinc-700/80 bg-[#09090B]/95 px-3.5 py-2.5 shadow-2xl backdrop-blur-md">
      <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
        {ticker} · {point.date}
      </div>
      <div className="mt-0.5 text-sm font-semibold tabular-nums text-zinc-50">
        {formatUsd(point.price)}
      </div>
    </div>
  );
};

export const ExploreAndStudy: React.FC<ExploreAndStudyProps> = ({
  asset,
  onSimulateDca,
}) => {
  const [timeframe, setTimeframe] = useState<ChartTimeframe>('1Y');
  const [newsFilter, setNewsFilter] = useState<'All' | NewsSentiment>('All');

  const priceSeries = useMemo(
    () => getAssetPriceHistory(asset, timeframe),
    [asset, timeframe]
  );

  const periodReturnPct = asset.timeframeReturns[timeframe] * 100;
  const isPeriodPositive = periodReturnPct >= 0;
  const isDailyPositive = asset.dailyChangeDollars >= 0;
  const strokeColor = isPeriodPositive ? '#10b981' : '#f43f5e';
  const gradientId = `explore-area-${asset.ticker}-${timeframe}`;

  const filteredNews = useMemo(() => {
    if (newsFilter === 'All') return asset.news;
    return asset.news.filter((item) => item.sentiment === newsFilter);
  }, [asset.news, newsFilter]);

  const horizonList = [
    asset.horizons.shortTerm,
    asset.horizons.mediumTerm,
    asset.horizons.longTerm,
  ];

  return (
    <div className="space-y-6">
      {/* HERO HEADER + TIMEFRAME AREA CHART */}
      <section className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 sm:p-6 shadow-lg shadow-black/20">
        <div className="flex flex-col justify-between gap-5 lg:flex-row lg:items-start">
          <div className="space-y-2 max-w-2xl">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-2xl font-bold tracking-tight text-zinc-50 sm:text-3xl">
                {asset.ticker}
              </h1>
              <span
                className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${getCategoryBadgeClasses(
                  asset.category
                )}`}
              >
                {asset.category}
              </span>
              <span className="text-xs font-medium text-zinc-500">{asset.sector}</span>
            </div>
            <p className="text-base font-medium text-zinc-200">{asset.name}</p>
            <p className="text-sm leading-relaxed text-zinc-400">{asset.description}</p>
          </div>

          <div className="flex flex-col items-start gap-3 sm:flex-row sm:items-center lg:flex-col lg:items-end">
            <div className="lg:text-right">
              <div className="text-3xl font-bold tracking-tight tabular-nums text-zinc-50">
                {formatUsd(asset.price)}
              </div>
              <div className="mt-1 flex items-center gap-2 lg:justify-end">
                <span
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-semibold tabular-nums ${
                    isDailyPositive
                      ? 'bg-emerald-500/10 text-emerald-400'
                      : 'bg-rose-500/10 text-rose-400'
                  }`}
                >
                  {isDailyPositive ? (
                    <TrendingUp className="h-3.5 w-3.5" />
                  ) : (
                    <TrendingDown className="h-3.5 w-3.5" />
                  )}
                  {isDailyPositive ? '+' : ''}
                  {formatUsd(asset.dailyChangeDollars)} (
                  {formatPercent(asset.dailyChangePercent, true)})
                </span>
                <span className="text-xs text-zinc-500">24h / Daily</span>
              </div>
            </div>

            <button
              type="button"
              onClick={() => onSimulateDca(asset.ticker)}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-sm shadow-indigo-500/20 transition hover:bg-indigo-500 active:scale-[0.99] cursor-pointer"
            >
              Simulate DCA for {asset.ticker}
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Chart Toolbar */}
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-zinc-800/80 pt-5">
          <div className="flex items-center gap-2.5">
            <span className="text-xs font-medium uppercase tracking-wider text-zinc-500">
              {timeframe} Price Trajectory
            </span>
            <span
              className={`rounded-md px-2 py-0.5 text-xs font-semibold tabular-nums ${
                isPeriodPositive
                  ? 'bg-emerald-500/10 text-emerald-400'
                  : 'bg-rose-500/10 text-rose-400'
              }`}
            >
              {formatPercent(periodReturnPct, true)}
            </span>
          </div>

          <div
            className="inline-flex items-center rounded-lg border border-zinc-800/80 bg-[#09090B] p-1"
            role="group"
            aria-label="Chart timeframe"
          >
            {TIMEFRAMES.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setTimeframe(tf)}
                className={`rounded-md px-3 py-1 text-xs font-semibold transition cursor-pointer ${
                  timeframe === tf
                    ? 'bg-zinc-800 text-zinc-50 shadow-sm'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                {tf}
              </button>
            ))}
          </div>
        </div>

        {/* Recharts AreaChart */}
        <div className="mt-4 h-72 w-full sm:h-80">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart
              data={priceSeries}
              margin={{ top: 10, right: 12, left: 0, bottom: 0 }}
            >
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={strokeColor} stopOpacity={0.28} />
                  <stop offset="95%" stopColor={strokeColor} stopOpacity={0.0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="#27272a" strokeOpacity={0.45} strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey="date"
                stroke="#52525b"
                tick={{ fill: '#71717a', fontSize: 11 }}
                tickLine={false}
                axisLine={false}
                minTickGap={32}
              />
              <YAxis
                domain={['auto', 'auto']}
                stroke="#52525b"
                tick={{ fill: '#71717a', fontSize: 11 }}
                tickLine={false}
                axisLine={false}
                width={64}
                tickFormatter={(val: number) => formatUsd(val, true)}
              />
              <Tooltip content={<PriceChartTooltip ticker={asset.ticker} />} />
              <Area
                type="monotone"
                dataKey="price"
                stroke={strokeColor}
                strokeWidth={2}
                fill={`url(#${gradientId})`}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </section>

      {/* EDUCATIONAL METRICS GRID WITH HOVER TOOLTIPS */}
      <section aria-label="Key Fundamentals and Metrics">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-400">
            Key Fundamentals · Hover for Plain-English Guides
          </h2>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {asset.metrics.map((metric) => (
            <div
              key={metric.label}
              className="group relative rounded-xl border border-zinc-800/80 bg-[#111114] p-4 transition hover:border-zinc-700"
            >
              <div className="flex items-center justify-between gap-1">
                <span className="text-xs font-medium text-zinc-400">{metric.label}</span>
                <button
                  type="button"
                  aria-label={`Explain ${metric.label}`}
                  className="text-zinc-500 transition hover:text-zinc-200 focus:text-zinc-200 focus:outline-none"
                >
                  <Info className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="mt-1.5 text-lg font-semibold tracking-tight tabular-nums text-zinc-50">
                {metric.value}
              </div>

              {metric.sublabel && (
                <div className="mt-0.5 text-[11px] text-zinc-500">{metric.sublabel}</div>
              )}

              {/* Plain-English Educational Hover Tooltip */}
              <div
                role="tooltip"
                className="pointer-events-none invisible absolute bottom-full left-1/2 z-30 mb-2 w-60 -translate-x-1/2 rounded-lg border border-zinc-700/90 bg-[#09090B] p-3 text-xs leading-relaxed text-zinc-300 opacity-0 shadow-2xl transition-all duration-150 group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100"
              >
                <div className="mb-1 font-semibold text-zinc-100">{metric.label}</div>
                {metric.tooltip}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* TIME-HORIZON ANALYSIS CARDS (NO REPEATED NUMERIC SCORES) */}
      <section aria-label="Time-Horizon Analysis">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-400 flex items-center gap-2">
              <Clock className="h-4 w-4 text-indigo-400" />
              Time-Horizon Analysis
            </h2>
          </div>
          <span className="text-xs text-zinc-500">
            Qualitative stance &amp; concrete drivers across holding windows
          </span>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {horizonList.map((card) => (
            <article
              key={card.horizonLabel}
              className="flex flex-col rounded-xl border border-zinc-800/80 bg-[#111114] p-5 transition hover:border-zinc-700/90"
            >
              <div className="flex items-start justify-between gap-2 pb-3 border-b border-zinc-800/80">
                <div>
                  <h3 className="text-sm font-semibold text-zinc-100">
                    {card.horizonLabel}{' '}
                    <span className="font-normal text-zinc-500">({card.windowLabel})</span>
                  </h3>
                </div>
                <span
                  className={`inline-flex shrink-0 items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${getStanceBadgeClasses(
                    card.tone
                  )}`}
                >
                  {card.stance}
                </span>
              </div>

              <ul className="mt-3.5 space-y-2.5 text-sm leading-relaxed text-zinc-300">
                {card.drivers.map((driver, idx) => (
                  <li key={idx} className="flex items-start gap-2.5">
                    <span
                      className={`mt-2 h-1.5 w-1.5 shrink-0 rounded-full ${
                        card.tone === 'bullish'
                          ? 'bg-emerald-400'
                          : card.tone === 'bearish'
                            ? 'bg-rose-400'
                            : 'bg-amber-400'
                      }`}
                    />
                    <span>{driver}</span>
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      </section>

      {/* BULL CASE VS BEAR CASE SPLIT PANEL */}
      <section aria-label="Bull Case vs Bear Case" className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-emerald-500/20 bg-[#111114] p-5">
          <div className="flex items-center gap-2 border-b border-zinc-800/80 pb-3">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-400">
              <TrendingUp className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-semibold text-emerald-400">Bull Case</h2>
              <p className="text-xs text-zinc-500">Structural tailwinds &amp; upside catalysts</p>
            </div>
          </div>

          <ul className="mt-4 space-y-3 text-sm leading-relaxed text-zinc-300">
            {asset.bullCase.map((point, idx) => (
              <li key={idx} className="flex items-start gap-2.5">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" />
                <span>{point}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="rounded-xl border border-rose-500/20 bg-[#111114] p-5">
          <div className="flex items-center gap-2 border-b border-zinc-800/80 pb-3">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-rose-500/10 text-rose-400">
              <TrendingDown className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-semibold text-rose-400">Bear Case</h2>
              <p className="text-xs text-zinc-500">Valuation pressure &amp; competitive threats</p>
            </div>
          </div>

          <ul className="mt-4 space-y-3 text-sm leading-relaxed text-zinc-300">
            {asset.bearCase.map((point, idx) => (
              <li key={idx} className="flex items-start gap-2.5">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-rose-400" />
                <span>{point}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>

      {/* KEY RISKS + FILTERABLE NEWS FEED */}
      <section className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Key Risks Panel */}
        <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 lg:col-span-5">
          <div className="flex items-center gap-2 border-b border-zinc-800/80 pb-3">
            <ShieldAlert className="h-4 w-4 text-rose-400" />
            <h2 className="text-sm font-semibold text-zinc-100">Key Risks to Monitor</h2>
          </div>

          <div className="mt-4 space-y-3">
            {asset.keyRisks.map((risk) => (
              <div
                key={risk.title}
                className="rounded-lg border border-zinc-800/80 bg-[#09090B]/70 p-3.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
                    <AlertTriangle className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                    {risk.title}
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${getSeverityBadgeClasses(
                      risk.severity
                    )}`}
                  >
                    {risk.severity}
                  </span>
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">{risk.detail}</p>
              </div>
            ))}
          </div>
        </div>

        {/* Filterable News Feed */}
        <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Newspaper className="h-4 w-4 text-indigo-400" />
              <h2 className="text-sm font-semibold text-zinc-100">
                Curated News &amp; Sentiment
              </h2>
            </div>

            <div className="inline-flex items-center gap-1" role="group" aria-label="Filter news by sentiment">
              {(['All', 'Bullish', 'Neutral', 'Bearish'] as const).map((sentiment) => (
                <button
                  key={sentiment}
                  type="button"
                  onClick={() => setNewsFilter(sentiment)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition cursor-pointer ${
                    newsFilter === sentiment
                      ? 'bg-zinc-800 text-zinc-50 border border-zinc-700'
                      : 'text-zinc-400 hover:text-zinc-200 border border-transparent'
                  }`}
                >
                  {sentiment}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-4 space-y-3">
            {filteredNews.length === 0 ? (
              <div className="rounded-lg border border-dashed border-zinc-800 p-6 text-center text-xs text-zinc-500">
                No {newsFilter.toLowerCase()} headlines for {asset.ticker} in this sample set.
              </div>
            ) : (
              filteredNews.map((item) => (
                <article
                  key={item.id}
                  className="rounded-lg border border-zinc-800/80 bg-[#09090B]/60 p-3.5 transition hover:border-zinc-700"
                >
                  <div className="flex items-start justify-between gap-3">
                    {item.url ? (
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sm font-medium leading-snug text-zinc-100 transition hover:text-indigo-300"
                      >
                        {item.title}
                      </a>
                    ) : (
                      <h3 className="text-sm font-medium leading-snug text-zinc-100">
                        {item.title}
                      </h3>
                    )}
                    <span
                      className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${getSentimentBadgeClasses(
                        item.sentiment
                      )}`}
                    >
                      {item.sentiment}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">{item.summary}</p>
                  <div className="mt-2 flex items-center gap-2 text-[11px] text-zinc-500">
                    <span className="font-medium text-zinc-400">{item.source}</span>
                    <span>·</span>
                    <span>{item.publishedAt}</span>
                  </div>
                </article>
              ))
            )}
          </div>
        </div>
      </section>

      {/* DIRECT CTA BANNER TO SIMULATE & PLAN */}
      <section className="flex flex-col items-start justify-between gap-4 rounded-xl border border-indigo-500/25 bg-gradient-to-r from-indigo-500/10 via-[#111114] to-[#111114] p-5 sm:flex-row sm:items-center">
        <div>
          <h3 className="text-base font-semibold text-zinc-100">
            Model long-term compounding for {asset.ticker}
          </h3>
          <p className="mt-0.5 text-sm text-zinc-400">
            Test monthly Dollar-Cost Averaging across Bear, Base, and Bull return paths over 1–30
            years.
          </p>
        </div>
        <button
          type="button"
          onClick={() => onSimulateDca(asset.ticker)}
          className="inline-flex shrink-0 items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm shadow-indigo-500/25 transition hover:bg-indigo-500 cursor-pointer"
        >
          Simulate DCA for {asset.ticker}
          <ArrowRight className="h-4 w-4" />
        </button>
      </section>
    </div>
  );
};
