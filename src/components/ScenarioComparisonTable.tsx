import React from 'react';
import { Download, RotateCcw, Trash2 } from 'lucide-react';
import type { SavedScenarioSnapshot } from '../utils/scenarioStorage';
import { formatPercent, formatUsdExact } from '../utils/formatters';

interface ScenarioComparisonTableProps {
  scenarios: SavedScenarioSnapshot[];
  activeScenarioId: string | null;
  onLoad: (scenario: SavedScenarioSnapshot) => void;
  onDelete: (id: string) => void;
  onRestoreDefaults: () => void;
}

export const ScenarioComparisonTable: React.FC<ScenarioComparisonTableProps> = ({
  scenarios,
  activeScenarioId,
  onLoad,
  onDelete,
  onRestoreDefaults,
}) => {
  return (
    <section
      className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 shadow-lg shadow-black/20"
      aria-label="Save and Compare Scenarios"
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-zinc-100">
            Save &amp; Compare Scenarios
          </h2>
          <p className="mt-0.5 text-xs text-zinc-400">
            Saved locally in{' '}
            <code className="rounded bg-zinc-900 px-1.5 py-0.5 text-[11px] text-zinc-300">
              coreassets_saved_scenarios
            </code>{' '}
            · Load any snapshot back into the sliders or compare outcomes side by side.
          </p>
        </div>

        {scenarios.length === 0 && (
          <button
            type="button"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-[#09090B] px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-700 hover:bg-zinc-900 cursor-pointer"
            onClick={onRestoreDefaults}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Restore Examples
          </button>
        )}
      </div>

      {scenarios.length === 0 ? (
        <div className="rounded-lg border border-dashed border-zinc-800 p-8 text-center text-xs text-zinc-400">
          No saved scenarios yet. Adjust your parameters above and click{' '}
          <strong className="text-zinc-200">Save</strong> to compare plans side by side.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs sm:text-sm">
            <thead>
              <tr className="border-b border-zinc-800/80 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                <th className="py-2.5 pr-4">Scenario</th>
                <th className="py-2.5 px-3">Asset &amp; Plan</th>
                <th className="py-2.5 px-3">Contributed</th>
                <th className="py-2.5 px-3">Bear Final</th>
                <th className="py-2.5 px-3">Base Final</th>
                <th className="py-2.5 px-3">Bull Final</th>
                <th className="py-2.5 px-3">Base Net Gain</th>
                <th className="py-2.5 px-3">Base CAGR</th>
                <th className="py-2.5 pl-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {scenarios.map((scenario) => {
                const isActive = scenario.id === activeScenarioId;
                const isPositive = scenario.summary.baseNetGainDollars >= 0;

                return (
                  <tr
                    key={scenario.id}
                    className={`transition hover:bg-zinc-900/60 ${
                      isActive ? 'bg-indigo-500/10' : ''
                    }`}
                  >
                    <td className="py-3.5 pr-4">
                      <div className="font-semibold text-zinc-100">{scenario.name}</div>
                      <span className="mt-1 inline-block rounded border border-zinc-800 bg-[#09090B] px-1.5 py-0.5 text-[10px] font-medium capitalize text-zinc-400">
                        {scenario.input.preset}
                      </span>
                    </td>
                    <td className="py-3.5 px-3">
                      <div className="font-semibold tabular-nums text-zinc-100">
                        {scenario.input.ticker} · {scenario.input.horizonYears}Y
                      </div>
                      <div className="mt-0.5 text-xs tabular-nums text-zinc-400">
                        {formatUsdExact(scenario.input.initialInvestment)} init +{' '}
                        {formatUsdExact(scenario.input.monthlyContribution)}/mo
                      </div>
                    </td>
                    <td className="py-3.5 px-3 tabular-nums text-zinc-300">
                      {formatUsdExact(scenario.summary.totalContributed)}
                    </td>
                    <td className="py-3.5 px-3 tabular-nums text-amber-400">
                      {formatUsdExact(scenario.summary.bearFinalValue)}
                    </td>
                    <td className="py-3.5 px-3 font-semibold tabular-nums text-indigo-300">
                      {formatUsdExact(scenario.summary.baseFinalValue)}
                    </td>
                    <td className="py-3.5 px-3 font-semibold tabular-nums text-emerald-400">
                      {formatUsdExact(scenario.summary.bullFinalValue)}
                    </td>
                    <td
                      className={`py-3.5 px-3 font-semibold tabular-nums ${
                        isPositive ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {isPositive ? '+' : ''}
                      {formatUsdExact(scenario.summary.baseNetGainDollars)}
                      <div className="text-[11px] font-medium opacity-80">
                        {formatPercent(scenario.summary.baseNetGainPercent, true)}
                      </div>
                    </td>
                    <td className="py-3.5 px-3 font-semibold tabular-nums text-zinc-100">
                      {formatPercent(scenario.summary.baseAnnualizedCagr)}
                    </td>
                    <td className="py-3.5 pl-3">
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => onLoad(scenario)}
                          title="Load scenario into sliders"
                          className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-[#09090B] px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-700 hover:bg-zinc-800 cursor-pointer"
                        >
                          <Download className="h-3.5 w-3.5" />
                          Load
                        </button>
                        <button
                          type="button"
                          onClick={() => onDelete(scenario.id)}
                          aria-label={`Delete ${scenario.name}`}
                          title="Delete scenario"
                          className="inline-flex items-center justify-center rounded-md border border-zinc-800 p-1.5 text-zinc-400 transition hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-400 cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
