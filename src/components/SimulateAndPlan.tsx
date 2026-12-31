import React, { useEffect, useMemo, useState } from 'react';
import { BookmarkPlus, CheckCircle2, SlidersHorizontal, TrendingUp } from 'lucide-react';
import {
  DEFAULT_ASSET_TICKER,
  MOCK_ASSETS,
  type AssetCategory,
  type MockAsset,
} from '../data/mockAssets';
import {
  runDcaSimulation,
  VOLATILITY_PRESETS,
  type SimulationInput,
  type VolatilityPreset,
} from '../utils/simulationEngine';
import {
  createScenarioSnapshot,
  createSeedScenarios,
  loadSavedScenarios,
  persistSavedScenarios,
  type SavedScenarioSnapshot,
} from '../utils/scenarioStorage';
import { getAllKnownAssets, getRegisteredAsset } from '../services/assetService';
import { formatPercent, formatUsd, formatUsdExact } from '../utils/formatters';
import { ProjectionChart } from './ProjectionChart';
import { ScenarioComparisonTable } from './ScenarioComparisonTable';

type ScenarioCase = 'bear' | 'base' | 'bull';
type CategoryFilter = 'All' | AssetCategory;

interface SimulateAndPlanProps {
  selectedTicker?: string;
  activeAssetData?: MockAsset;
  onTickerChange?: (ticker: string) => void;
}

function getSliderBackground(value: number, min: number, max: number): string {
  const clamped = Math.min(max, Math.max(min, value));
  const pct = max > min ? ((clamped - min) / (max - min)) * 100 : 0;
  return `linear-gradient(90deg, #4f46e5 0%, #818cf8 ${pct}%, #27272a ${pct}%, #27272a 100%)`;
}

export const SimulateAndPlan: React.FC<SimulateAndPlanProps> = ({
  selectedTicker,
  activeAssetData,
  onTickerChange,
}) => {
  const [input, setInput] = useState<SimulationInput>({
    ticker: selectedTicker ?? DEFAULT_ASSET_TICKER,
    initialInvestment: 10000,
    monthlyContribution: 500,
    horizonYears: 20,
    preset: 'moderate',
  });
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>('All');
  const [granularity, setGranularity] = useState<'yearly' | 'monthly'>('yearly');
  const [activeCase, setActiveCase] = useState<ScenarioCase>('base');

  const [savedScenarios, setSavedScenarios] = useState<SavedScenarioSnapshot[]>(() =>
    loadSavedScenarios()
  );
  const [scenarioName, setScenarioName] = useState<string>('');
  const [activeLoadedId, setActiveLoadedId] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    if (selectedTicker && selectedTicker !== input.ticker) {
      setCategoryFilter('All');
      setInput((prev) => ({ ...prev, ticker: selectedTicker }));
      setActiveLoadedId(null);
    }
  }, [selectedTicker]);

  useEffect(() => {
    persistSavedScenarios(savedScenarios);
  }, [savedScenarios]);

  useEffect(() => {
    if (!saveMessage) return;
    const timer = window.setTimeout(() => setSaveMessage(null), 2600);
    return () => window.clearTimeout(timer);
  }, [saveMessage]);

  const availableAssets = useMemo(() => {
    const merged = getAllKnownAssets(MOCK_ASSETS);
    if (
      activeAssetData &&
      !merged.some((a) => a.ticker.toUpperCase() === activeAssetData.ticker.toUpperCase())
    ) {
      return [activeAssetData, ...merged];
    }
    return merged;
  }, [activeAssetData]);

  const filteredAssets = useMemo(() => {
    if (categoryFilter === 'All') return availableAssets;
    return availableAssets.filter((asset) => asset.category === categoryFilter);
  }, [availableAssets, categoryFilter]);

  const resolvedOverride = useMemo(() => {
    if (
      activeAssetData &&
      activeAssetData.ticker.toUpperCase() === input.ticker.toUpperCase()
    ) {
      return activeAssetData;
    }
    return getRegisteredAsset(input.ticker);
  }, [activeAssetData, input.ticker]);

  const result = useMemo(
    () => runDcaSimulation(input, resolvedOverride),
    [input, resolvedOverride]
  );
  const activeKpi = result.kpis[activeCase];

  const handleCategoryChange = (nextCategory: CategoryFilter) => {
    setCategoryFilter(nextCategory);
    if (nextCategory !== 'All') {
      const assetsInCategory = availableAssets.filter((a) => a.category === nextCategory);
      if (
        assetsInCategory.length > 0 &&
        !assetsInCategory.some((a) => a.ticker === input.ticker)
      ) {
        const nextTicker = assetsInCategory[0].ticker;
        setInput((prev) => ({ ...prev, ticker: nextTicker }));
        onTickerChange?.(nextTicker);
        setActiveLoadedId(null);
      }
    }
  };

  const updateInput = <K extends keyof SimulationInput>(
    key: K,
    value: SimulationInput[K]
  ) => {
    setInput((prev) => ({ ...prev, [key]: value }));
    if (key === 'ticker' && typeof value === 'string') {
      onTickerChange?.(value);
    }
    setActiveLoadedId(null);
  };

  const handleNumericChange = (
    key: 'initialInvestment' | 'monthlyContribution' | 'horizonYears',
    raw: string,
    min: number,
    max: number
  ) => {
    const parsed = Number(raw);
    if (Number.isNaN(parsed)) return;
    updateInput(key, Math.min(max, Math.max(min, parsed)));
  };

  const handleSaveScenario = (e: React.FormEvent) => {
    e.preventDefault();
    const defaultName = `${result.asset.ticker} ${result.input.horizonYears}Y (${VOLATILITY_PRESETS[result.input.preset].label})`;
    const snapshot = createScenarioSnapshot(
      scenarioName || defaultName,
      result.input,
      resolvedOverride
    );
    setSavedScenarios((prev) => [snapshot, ...prev]);
    setActiveLoadedId(snapshot.id);
    setScenarioName('');
    setSaveMessage(`Saved "${snapshot.name}"`);
  };

  const handleLoadScenario = (scenario: SavedScenarioSnapshot) => {
    setCategoryFilter('All');
    setInput({ ...scenario.input });
    onTickerChange?.(scenario.input.ticker);
    setActiveLoadedId(scenario.id);
    setSaveMessage(`Loaded "${scenario.name}"`);
  };

  const handleDeleteScenario = (id: string) => {
    setSavedScenarios((prev) => prev.filter((item) => item.id !== id));
    if (activeLoadedId === id) {
      setActiveLoadedId(null);
    }
  };

  const handleRestoreDefaults = () => {
    const seeded = createSeedScenarios();
    setSavedScenarios(seeded);
    setSaveMessage('Restored starter scenarios');
  };

  const kpiBorderAccent =
    activeCase === 'bull'
      ? 'border-emerald-500/35 bg-gradient-to-b from-emerald-500/10 to-[#111114]'
      : activeCase === 'bear'
        ? 'border-amber-500/35 bg-gradient-to-b from-amber-500/10 to-[#111114]'
        : 'border-indigo-500/35 bg-gradient-to-b from-indigo-500/10 to-[#111114]';

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 items-start">
        {/* LEFT SIDEBAR: PLAN PARAMETERS */}
        <aside
          className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 shadow-lg shadow-black/20 lg:col-span-4"
          aria-label="Simulation Controls"
        >
          <div className="mb-4 flex items-center gap-2 border-b border-zinc-800/80 pb-3.5">
            <SlidersHorizontal className="h-4 w-4 text-indigo-400" />
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">Plan Parameters</h2>
              <p className="text-xs text-zinc-500">
                Real-time Bear, Base &amp; Bull DCA engine
              </p>
            </div>
          </div>

          <div className="space-y-5">
            {/* Asset Selector */}
            <div>
              <div className="mb-2 flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                <span>Target Asset</span>
                <span className="tabular-nums text-zinc-500">
                  {filteredAssets.length} available
                </span>
              </div>

              <div
                className="mb-2.5 grid grid-cols-4 gap-1.5"
                role="group"
                aria-label="Asset category filter"
              >
                {(['All', 'US ETF', 'US Stock', 'Crypto'] as CategoryFilter[]).map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => handleCategoryChange(cat)}
                    className={`rounded-md border px-2 py-1.5 text-xs font-medium transition cursor-pointer ${
                      categoryFilter === cat
                        ? 'border-indigo-500/50 bg-indigo-500/15 text-indigo-300'
                        : 'border-zinc-800 bg-[#09090B] text-zinc-400 hover:border-zinc-700 hover:text-zinc-200'
                    }`}
                  >
                    {cat === 'US Stock' ? 'S&P 500' : cat}
                  </button>
                ))}
              </div>

              <select
                aria-label="Select Asset Ticker"
                className="w-full rounded-lg border border-zinc-800 bg-[#09090B] px-3 py-2 text-sm text-zinc-100 outline-none transition focus:border-indigo-500"
                value={input.ticker}
                onChange={(e) => updateInput('ticker', e.target.value)}
              >
                {filteredAssets.map((asset) => (
                  <option key={asset.ticker} value={asset.ticker}>
                    {asset.ticker} — {asset.name} ({asset.category})
                  </option>
                ))}
              </select>

              <div className="mt-2.5 rounded-lg border border-zinc-800/80 bg-[#09090B] p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold tabular-nums text-zinc-100">
                    {result.asset.ticker}{' '}
                    <span className="ml-1 font-normal text-zinc-400">
                      {formatUsd(result.asset.price)}
                    </span>
                  </span>
                  <span className="rounded-full border border-zinc-800 bg-zinc-900 px-2 py-0.5 text-[10px] font-semibold text-zinc-300">
                    {result.asset.category}
                  </span>
                </div>
                <div className="mt-2.5 grid grid-cols-3 gap-2 border-t border-zinc-800/80 pt-2.5 text-center">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-zinc-500">
                      Exp. Return
                    </div>
                    <div className="text-xs font-semibold tabular-nums text-zinc-200">
                      {formatPercent(result.asset.expectedAnnualReturn * 100)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-zinc-500">
                      Volatility
                    </div>
                    <div className="text-xs font-semibold tabular-nums text-zinc-200">
                      {formatPercent(result.asset.annualVolatility * 100)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-zinc-500">
                      Yield
                    </div>
                    <div className="text-xs font-semibold tabular-nums text-zinc-200">
                      {formatPercent(result.asset.dividendYield * 100)}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* Initial Investment */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="initial-investment-num"
                  className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400"
                >
                  Initial Investment
                </label>
                <div className="relative w-32">
                  <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-xs text-zinc-500">
                    $
                  </span>
                  <input
                    id="initial-investment-num"
                    type="number"
                    min={0}
                    max={5000000}
                    step={500}
                    className="w-full rounded-md border border-zinc-800 bg-[#09090B] py-1.5 pl-6 pr-2.5 text-right text-xs font-semibold tabular-nums text-zinc-100 outline-none focus:border-indigo-500"
                    value={input.initialInvestment}
                    onChange={(e) =>
                      handleNumericChange('initialInvestment', e.target.value, 0, 5000000)
                    }
                  />
                </div>
              </div>
              <input
                aria-label="Initial Investment Slider"
                type="range"
                min={0}
                max={250000}
                step={500}
                className="ca-range-slider"
                style={{
                  background: getSliderBackground(input.initialInvestment, 0, 250000),
                }}
                value={Math.min(250000, input.initialInvestment)}
                onChange={(e) => updateInput('initialInvestment', Number(e.target.value))}
              />
              <div className="flex justify-between text-[11px] tabular-nums text-zinc-500">
                <span>$0</span>
                <span>$125k</span>
                <span>$250k+</span>
              </div>
            </div>

            {/* Monthly Contribution */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="monthly-contribution-num"
                  className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400"
                >
                  Monthly Contribution
                </label>
                <div className="relative w-32">
                  <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-xs text-zinc-500">
                    $
                  </span>
                  <input
                    id="monthly-contribution-num"
                    type="number"
                    min={0}
                    max={250000}
                    step={50}
                    className="w-full rounded-md border border-zinc-800 bg-[#09090B] py-1.5 pl-6 pr-2.5 text-right text-xs font-semibold tabular-nums text-zinc-100 outline-none focus:border-indigo-500"
                    value={input.monthlyContribution}
                    onChange={(e) =>
                      handleNumericChange('monthlyContribution', e.target.value, 0, 250000)
                    }
                  />
                </div>
              </div>
              <input
                aria-label="Monthly Contribution Slider"
                type="range"
                min={0}
                max={10000}
                step={50}
                className="ca-range-slider"
                style={{
                  background: getSliderBackground(input.monthlyContribution, 0, 10000),
                }}
                value={Math.min(10000, input.monthlyContribution)}
                onChange={(e) => updateInput('monthlyContribution', Number(e.target.value))}
              />
              <div className="flex justify-between text-[11px] tabular-nums text-zinc-500">
                <span>$0/mo</span>
                <span>$5,000/mo</span>
                <span>$10,000/mo+</span>
              </div>
            </div>

            {/* Investment Horizon */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="horizon-years-num"
                  className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400"
                >
                  Investment Horizon
                </label>
                <div className="relative w-28">
                  <input
                    id="horizon-years-num"
                    type="number"
                    min={1}
                    max={30}
                    step={1}
                    className="w-full rounded-md border border-zinc-800 bg-[#09090B] py-1.5 pl-2.5 pr-9 text-right text-xs font-semibold tabular-nums text-zinc-100 outline-none focus:border-indigo-500"
                    value={input.horizonYears}
                    onChange={(e) =>
                      handleNumericChange('horizonYears', e.target.value, 1, 30)
                    }
                  />
                  <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-zinc-500">
                    yrs
                  </span>
                </div>
              </div>
              <input
                aria-label="Investment Horizon Slider"
                type="range"
                min={1}
                max={30}
                step={1}
                className="ca-range-slider"
                style={{
                  background: getSliderBackground(input.horizonYears, 1, 30),
                }}
                value={input.horizonYears}
                onChange={(e) => updateInput('horizonYears', Number(e.target.value))}
              />
              <div className="flex justify-between text-[11px] tabular-nums text-zinc-500">
                <span>1 yr</span>
                <span>15 yrs</span>
                <span>30 yrs</span>
              </div>
            </div>

            {/* Volatility / Return Preset */}
            <div>
              <span className="mb-2 block text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Volatility &amp; Return Preset
              </span>
              <div className="grid grid-cols-3 gap-1.5" role="group" aria-label="Volatility Preset">
                {(['conservative', 'moderate', 'aggressive'] as VolatilityPreset[]).map(
                  (presetKey) => (
                    <button
                      key={presetKey}
                      type="button"
                      onClick={() => updateInput('preset', presetKey)}
                      className={`rounded-md border px-2 py-2 text-xs font-semibold transition cursor-pointer ${
                        input.preset === presetKey
                          ? 'border-indigo-500 bg-indigo-500/15 text-zinc-50'
                          : 'border-zinc-800 bg-[#09090B] text-zinc-400 hover:border-zinc-700 hover:text-zinc-200'
                      }`}
                    >
                      {VOLATILITY_PRESETS[presetKey].label}
                    </button>
                  )
                )}
              </div>

              <div className="mt-2.5 grid grid-cols-3 gap-2">
                <div className="rounded-lg border border-zinc-800/80 bg-[#09090B] py-1.5 text-center">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Bear / yr</div>
                  <div className="text-xs font-semibold tabular-nums text-amber-400">
                    {formatPercent(result.annualRates.bear * 100)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-800/80 bg-[#09090B] py-1.5 text-center">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Base / yr</div>
                  <div className="text-xs font-semibold tabular-nums text-indigo-300">
                    {formatPercent(result.annualRates.base * 100)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-800/80 bg-[#09090B] py-1.5 text-center">
                  <div className="text-[10px] uppercase tracking-wider text-zinc-500">Bull / yr</div>
                  <div className="text-xs font-semibold tabular-nums text-emerald-400">
                    {formatPercent(result.annualRates.bull * 100)}
                  </div>
                </div>
              </div>
            </div>

            {/* Save Snapshot Form */}
            <form
              className="border-t border-zinc-800/80 pt-4 space-y-2.5"
              onSubmit={handleSaveScenario}
            >
              <span className="block text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Save Scenario Snapshot
              </span>
              <div className="flex gap-2">
                <input
                  type="text"
                  className="min-w-0 flex-1 rounded-lg border border-zinc-800 bg-[#09090B] px-3 py-2 text-xs text-zinc-100 placeholder-zinc-500 outline-none focus:border-indigo-500"
                  placeholder={`e.g. ${result.asset.ticker} ${result.input.horizonYears}Y Plan`}
                  value={scenarioName}
                  onChange={(e) => setScenarioName(e.target.value)}
                  aria-label="Scenario Name"
                />
                <button
                  type="submit"
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 cursor-pointer"
                >
                  <BookmarkPlus className="h-3.5 w-3.5" />
                  Save
                </button>
              </div>
              {saveMessage && (
                <div className="flex items-center gap-1.5 text-xs text-emerald-400" role="status">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {saveMessage}
                </div>
              )}
            </form>
          </div>
        </aside>

        {/* RIGHT: KPI CARDS + PROJECTION CHART */}
        <div className="space-y-5 lg:col-span-8">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-emerald-400" />
              <h2 className="text-sm font-semibold text-zinc-100">
                Projected Outcome ({activeCase.toUpperCase()} Case)
              </h2>
            </div>

            <div
              className="inline-flex rounded-lg border border-zinc-800/80 bg-[#111114] p-1"
              role="tablist"
              aria-label="KPI Scenario Focus"
            >
              {(['bear', 'base', 'bull'] as ScenarioCase[]).map((caseKey) => {
                const isSelected = activeCase === caseKey;
                const activeClasses =
                  caseKey === 'bull'
                    ? 'bg-emerald-500/15 text-emerald-400'
                    : caseKey === 'bear'
                      ? 'bg-amber-500/15 text-amber-400'
                      : 'bg-indigo-500/15 text-indigo-300';

                return (
                  <button
                    key={caseKey}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    className={`rounded-md px-3 py-1 text-xs font-semibold transition cursor-pointer ${
                      isSelected ? activeClasses : 'text-zinc-400 hover:text-zinc-200'
                    }`}
                    onClick={() => setActiveCase(caseKey)}
                  >
                    {caseKey.charAt(0).toUpperCase() + caseKey.slice(1)} Case
                  </button>
                );
              })}
            </div>
          </div>

          <section
            className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
            aria-label="Key Performance Indicators"
          >
            <div className={`rounded-xl border p-4 ${kpiBorderAccent}`}>
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                <span>Final Portfolio</span>
                <span className="rounded border border-zinc-800 bg-[#09090B] px-1.5 py-0.5 text-[10px] tabular-nums text-indigo-300">
                  {activeKpi.capitalMultiple.toFixed(2)}x
                </span>
              </div>
              <div className="mt-1.5 text-2xl font-bold tracking-tight tabular-nums text-zinc-50">
                {formatUsdExact(activeKpi.finalValue)}
              </div>
              <div className="mt-1 text-[11px] tabular-nums text-zinc-400">
                Range: {formatUsd(result.kpis.bear.finalValue, true)} –{' '}
                {formatUsd(result.kpis.bull.finalValue, true)}
              </div>
            </div>

            <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-4">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Total Contributed
              </div>
              <div className="mt-1.5 text-2xl font-bold tracking-tight tabular-nums text-zinc-50">
                {formatUsdExact(activeKpi.totalContributed)}
              </div>
              <div className="mt-1 text-[11px] tabular-nums text-zinc-400">
                {formatUsd(result.input.initialInvestment, true)} init +{' '}
                {result.input.horizonYears * 12} ×{' '}
                {formatUsd(result.input.monthlyContribution, true)}
              </div>
            </div>

            <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-4">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Net Gain ($ / %)
              </div>
              <div
                className={`mt-1.5 text-2xl font-bold tracking-tight tabular-nums ${
                  activeKpi.netGainDollars >= 0 ? 'text-emerald-400' : 'text-rose-400'
                }`}
              >
                {activeKpi.netGainDollars >= 0 ? '+' : ''}
                {formatUsdExact(activeKpi.netGainDollars)}
              </div>
              <div className="mt-1 text-[11px] tabular-nums text-zinc-400">
                {formatPercent(activeKpi.netGainPercent, true)} return on capital
              </div>
            </div>

            <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-4">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                Annualized CAGR
              </div>
              <div className="mt-1.5 text-2xl font-bold tracking-tight tabular-nums text-zinc-50">
                {formatPercent(activeKpi.annualizedCagr)}
              </div>
              <div className="mt-1 text-[11px] text-zinc-400">
                Effective IRR over {result.input.horizonYears}{' '}
                {result.input.horizonYears === 1 ? 'year' : 'years'}
              </div>
            </div>
          </section>

          <ProjectionChart
            result={result}
            granularity={granularity}
            onGranularityChange={setGranularity}
          />
        </div>
      </div>

      <ScenarioComparisonTable
        scenarios={savedScenarios}
        activeScenarioId={activeLoadedId}
        onLoad={handleLoadScenario}
        onDelete={handleDeleteScenario}
        onRestoreDefaults={handleRestoreDefaults}
      />
    </div>
  );
};
