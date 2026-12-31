import {
  runDcaSimulation,
  type SimulationInput,
  type VolatilityPreset,
} from './simulationEngine';
import type { MockAsset } from '../data/mockAssets';

export const SAVED_SCENARIOS_STORAGE_KEY = 'coreassets_saved_scenarios';

export interface SavedScenarioSnapshot {
  id: string;
  name: string;
  createdAt: string;
  input: SimulationInput;
  summary: {
    assetName: string;
    totalContributed: number;
    bearFinalValue: number;
    baseFinalValue: number;
    bullFinalValue: number;
    baseNetGainDollars: number;
    baseNetGainPercent: number;
    baseAnnualizedCagr: number;
  };
}

function buildSnapshot(
  id: string,
  name: string,
  input: SimulationInput,
  createdAt?: string,
  assetOverride?: MockAsset
): SavedScenarioSnapshot {
  const result = runDcaSimulation(input, assetOverride);
  return {
    id,
    name: name.trim() || `${result.asset.ticker} ${result.input.horizonYears}Y Plan`,
    createdAt: createdAt ?? new Date().toISOString(),
    input: result.input,
    summary: {
      assetName: result.asset.name,
      totalContributed: result.kpis.base.totalContributed,
      bearFinalValue: result.kpis.bear.finalValue,
      baseFinalValue: result.kpis.base.finalValue,
      bullFinalValue: result.kpis.bull.finalValue,
      baseNetGainDollars: result.kpis.base.netGainDollars,
      baseNetGainPercent: result.kpis.base.netGainPercent,
      baseAnnualizedCagr: result.kpis.base.annualizedCagr,
    },
  };
}

export function createSeedScenarios(): SavedScenarioSnapshot[] {
  return [
    buildSnapshot(
      'seed-sp500-retirement-20y',
      'S&P 500 Core Retirement (20Y)',
      {
        ticker: 'SPY',
        initialInvestment: 10000,
        monthlyContribution: 750,
        horizonYears: 20,
        preset: 'moderate',
      },
      '2026-01-15T12:00:00.000Z'
    ),
    buildSnapshot(
      'seed-btc-asymmetric-10y',
      'Bitcoin Asymmetric DCA (10Y)',
      {
        ticker: 'BTC',
        initialInvestment: 5000,
        monthlyContribution: 400,
        horizonYears: 10,
        preset: 'aggressive',
      },
      '2026-01-20T12:00:00.000Z'
    ),
  ];
}

function isValidPreset(value: unknown): value is VolatilityPreset {
  return value === 'conservative' || value === 'moderate' || value === 'aggressive';
}

function isValidScenario(item: unknown): item is SavedScenarioSnapshot {
  if (!item || typeof item !== 'object') return false;
  const candidate = item as Record<string, unknown>;
  const input = candidate.input as Record<string, unknown> | undefined;
  return (
    typeof candidate.id === 'string' &&
    typeof candidate.name === 'string' &&
    typeof candidate.createdAt === 'string' &&
    !!input &&
    typeof input.ticker === 'string' &&
    typeof input.initialInvestment === 'number' &&
    typeof input.monthlyContribution === 'number' &&
    typeof input.horizonYears === 'number' &&
    isValidPreset(input.preset)
  );
}

/**
 * Load saved scenarios from localStorage.
 * Pre-seeds 2 realistic example scenarios on first visit when localStorage is empty.
 */
export function loadSavedScenarios(): SavedScenarioSnapshot[] {
  try {
    const raw = window.localStorage.getItem(SAVED_SCENARIOS_STORAGE_KEY);
    if (raw === null) {
      const seeded = createSeedScenarios();
      window.localStorage.setItem(SAVED_SCENARIOS_STORAGE_KEY, JSON.stringify(seeded));
      return seeded;
    }

    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      const seeded = createSeedScenarios();
      window.localStorage.setItem(SAVED_SCENARIOS_STORAGE_KEY, JSON.stringify(seeded));
      return seeded;
    }

    return parsed
      .filter(isValidScenario)
      .map((item) => buildSnapshot(item.id, item.name, item.input, item.createdAt));
  } catch {
    return createSeedScenarios();
  }
}

export function persistSavedScenarios(scenarios: SavedScenarioSnapshot[]): void {
  try {
    window.localStorage.setItem(SAVED_SCENARIOS_STORAGE_KEY, JSON.stringify(scenarios));
  } catch {
    // Gracefully ignore storage quota or private-mode restrictions
  }
}

export function createScenarioSnapshot(
  name: string,
  input: SimulationInput,
  assetOverride?: MockAsset
): SavedScenarioSnapshot {
  const id =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `scenario-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  return buildSnapshot(id, name, input, undefined, assetOverride);
}
