import React from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { SimulationResult, TimeSeriesPoint } from '../utils/simulationEngine';
import { formatPercent, formatUsd, formatUsdExact } from '../utils/formatters';

interface ProjectionChartProps {
  result: SimulationResult;
  granularity: 'yearly' | 'monthly';
  onGranularityChange: (granularity: 'yearly' | 'monthly') => void;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: TimeSeriesPoint }>;
}

const DarkUsdTooltip: React.FC<CustomTooltipProps> = ({ active, payload }) => {
  if (!active || !payload || payload.length === 0) {
    return null;
  }

  const point = payload[0].payload;
  const gainPct =
    point.totalContributed > 0
      ? (point.compoundingGapBase / point.totalContributed) * 100
      : 0;

  return (
    <div className="min-w-[260px] rounded-xl border border-zinc-700/80 bg-[#09090B]/95 p-3.5 shadow-2xl backdrop-blur-md">
      <div className="mb-2 flex items-center justify-between gap-4 border-b border-zinc-800 pb-2 text-xs">
        <span className="font-semibold text-zinc-100">
          {point.month === 0 ? 'Initial Deposit' : point.label}
        </span>
        <span className="tabular-nums text-zinc-400">Month {point.month}</span>
      </div>

      <div className="space-y-1.5 text-xs">
        <div className="flex items-center justify-between gap-4">
          <span className="inline-flex items-center gap-2 text-zinc-400">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            Bull Scenario
          </span>
          <strong className="tabular-nums font-semibold text-emerald-400">
            {formatUsdExact(point.bullValue)}
          </strong>
        </div>

        <div className="flex items-center justify-between gap-4">
          <span className="inline-flex items-center gap-2 text-zinc-400">
            <span className="h-2 w-2 rounded-full bg-indigo-400" />
            Base Scenario
          </span>
          <strong className="tabular-nums font-semibold text-indigo-300">
            {formatUsdExact(point.baseValue)}
          </strong>
        </div>

        <div className="flex items-center justify-between gap-4">
          <span className="inline-flex items-center gap-2 text-zinc-400">
            <span className="h-2 w-2 rounded-full bg-amber-400" />
            Bear Scenario
          </span>
          <strong className="tabular-nums font-semibold text-amber-400">
            {formatUsdExact(point.bearValue)}
          </strong>
        </div>

        <div className="flex items-center justify-between gap-4">
          <span className="inline-flex items-center gap-2 text-zinc-400">
            <span className="h-2 w-2 rounded-full bg-zinc-400" />
            Total Contributed
          </span>
          <strong className="tabular-nums font-semibold text-zinc-200">
            {formatUsdExact(point.totalContributed)}
          </strong>
        </div>
      </div>

      <div className="my-2 border-t border-dashed border-zinc-800" />

      <div className="flex items-center justify-between gap-4 text-xs font-semibold text-emerald-400">
        <span>Compounding Gap (Base)</span>
        <span className="tabular-nums">
          {point.compoundingGapBase >= 0 ? '+' : ''}
          {formatUsdExact(point.compoundingGapBase)} ({formatPercent(gainPct, true)})
        </span>
      </div>
    </div>
  );
};

export const ProjectionChart: React.FC<ProjectionChartProps> = ({
  result,
  granularity,
  onGranularityChange,
}) => {
  const data = granularity === 'yearly' ? result.yearlySeries : result.monthlySeries;

  const baseFinal = result.kpis.base.finalValue;
  const contributed = result.kpis.base.totalContributed;
  const baseGrowth = Math.max(0, baseFinal - contributed);
  const principalShare =
    baseFinal > 0 ? Math.min(100, (contributed / baseFinal) * 100) : 100;
  const growthShare = Math.max(0, 100 - principalShare);

  return (
    <section
      className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 shadow-lg shadow-black/20"
      aria-label="DCA Projection Chart"
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-zinc-100">
            Compounding Trajectory — {result.asset.ticker} ({result.input.horizonYears}Y)
          </h2>
          <p className="mt-0.5 text-xs text-zinc-400 tabular-nums">
            Bear ({formatPercent(result.annualRates.bear * 100)}), Base (
            {formatPercent(result.annualRates.base * 100)}), and Bull (
            {formatPercent(result.annualRates.bull * 100)}) vs. Total Contributed Capital
          </p>
        </div>

        <div
          className="inline-flex rounded-lg border border-zinc-800/80 bg-[#09090B] p-1"
          role="group"
          aria-label="Chart granularity"
        >
          <button
            type="button"
            className={`rounded-md px-3 py-1 text-xs font-semibold transition cursor-pointer ${
              granularity === 'yearly'
                ? 'bg-zinc-800 text-zinc-50'
                : 'text-zinc-400 hover:text-zinc-200'
            }`}
            onClick={() => onGranularityChange('yearly')}
          >
            Yearly
          </button>
          <button
            type="button"
            className={`rounded-md px-3 py-1 text-xs font-semibold transition cursor-pointer ${
              granularity === 'monthly'
                ? 'bg-zinc-800 text-zinc-50'
                : 'text-zinc-400 hover:text-zinc-200'
            }`}
            onClick={() => onGranularityChange('monthly')}
          >
            Monthly
          </button>
        </div>
      </div>

      <div className="mb-3 flex flex-wrap items-center gap-4 text-xs text-zinc-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-0.5 w-3 rounded bg-emerald-400" />
          Bull Case
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-0.5 w-3 rounded bg-indigo-400" />
          Base Case
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-0.5 w-3 rounded bg-amber-400" />
          Bear Case
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-0 w-3 border-t-2 border-dashed border-zinc-400" />
          Total Contributed Capital
        </span>
      </div>

      <div className="h-[370px] w-full">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 10, right: 12, left: 4, bottom: 4 }}>
            <defs>
              <linearGradient id="dcaGradBull" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#10b981" stopOpacity={0.24} />
                <stop offset="95%" stopColor="#10b981" stopOpacity={0.01} />
              </linearGradient>
              <linearGradient id="dcaGradBase" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#6366f1" stopOpacity={0.28} />
                <stop offset="95%" stopColor="#6366f1" stopOpacity={0.02} />
              </linearGradient>
              <linearGradient id="dcaGradBear" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#f59e0b" stopOpacity={0.14} />
                <stop offset="95%" stopColor="#f59e0b" stopOpacity={0.01} />
              </linearGradient>
              <linearGradient id="dcaGradContrib" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#71717a" stopOpacity={0.18} />
                <stop offset="95%" stopColor="#71717a" stopOpacity={0.03} />
              </linearGradient>
            </defs>

            <CartesianGrid
              stroke="#27272a"
              strokeOpacity={0.5}
              strokeDasharray="3 3"
              vertical={false}
            />
            <XAxis
              dataKey="label"
              stroke="#52525b"
              tick={{ fill: '#71717a', fontSize: 11 }}
              tickLine={false}
              axisLine={false}
              minTickGap={24}
            />
            <YAxis
              stroke="#52525b"
              tick={{ fill: '#71717a', fontSize: 11 }}
              tickLine={false}
              axisLine={false}
              width={66}
              tickFormatter={(value: number) => formatUsd(value, true)}
            />
            <Tooltip content={<DarkUsdTooltip />} />

            <Area
              type="monotone"
              dataKey="bullValue"
              name="Bull Value"
              stroke="#10b981"
              strokeWidth={2}
              fill="url(#dcaGradBull)"
              isAnimationActive={false}
            />
            <Area
              type="monotone"
              dataKey="baseValue"
              name="Base Value"
              stroke="#818cf8"
              strokeWidth={2.5}
              fill="url(#dcaGradBase)"
              isAnimationActive={false}
            />
            <Area
              type="monotone"
              dataKey="bearValue"
              name="Bear Value"
              stroke="#f59e0b"
              strokeWidth={1.75}
              fill="url(#dcaGradBear)"
              isAnimationActive={false}
            />
            <Area
              type="monotone"
              dataKey="totalContributed"
              name="Total Contributed"
              stroke="#a1a1aa"
              strokeWidth={1.75}
              strokeDasharray="6 4"
              fill="url(#dcaGradContrib)"
              isAnimationActive={false}
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>

      {/* Compounding Split Bar */}
      <div className="mt-4 rounded-lg border border-zinc-800/80 bg-[#09090B] p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="text-zinc-400">
            <strong className="text-zinc-200">Base Compounding Split:</strong>{' '}
            <span className="tabular-nums text-zinc-300">
              {formatUsdExact(contributed)} contributed ({principalShare.toFixed(0)}%)
            </span>{' '}
            vs.{' '}
            <span className="tabular-nums font-semibold text-emerald-400">
              +{formatUsdExact(baseGrowth)} compounded growth ({growthShare.toFixed(0)}%)
            </span>
          </span>
          <span className="tabular-nums font-semibold text-emerald-400">
            Bull Upside Gap: +{formatUsdExact(result.kpis.bull.netGainDollars)}
          </span>
        </div>

        <div className="mt-2.5 flex h-2.5 w-full overflow-hidden rounded-full bg-zinc-800">
          <div
            className="h-full bg-zinc-500 transition-all duration-200"
            style={{ width: `${principalShare}%` }}
          />
          <div
            className="h-full bg-gradient-to-r from-indigo-500 to-emerald-400 transition-all duration-200"
            style={{ width: `${growthShare}%` }}
          />
        </div>
      </div>
    </section>
  );
};
