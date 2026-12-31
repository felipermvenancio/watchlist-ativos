import {
  findMockAssetByTicker,
  getAssetByTicker,
  type MockAsset,
} from '../data/mockAssets';

export type VolatilityPreset = 'conservative' | 'moderate' | 'aggressive';

export interface SimulationInput {
  ticker: string;
  initialInvestment: number;
  monthlyContribution: number;
  horizonYears: number;
  preset: VolatilityPreset;
}

export interface TimeSeriesPoint {
  month: number;
  year: number;
  label: string;
  totalContributed: number;
  bearValue: number;
  baseValue: number;
  bullValue: number;
  compoundingGapBase: number;
  compoundingGapBull: number;
}

export interface ScenarioKpis {
  finalValue: number;
  totalContributed: number;
  netGainDollars: number;
  netGainPercent: number;
  annualizedCagr: number;
  capitalMultiple: number;
}

export interface ScenarioRates {
  bear: number;
  base: number;
  bull: number;
}

export interface SimulationResult {
  asset: MockAsset;
  input: SimulationInput;
  annualRates: ScenarioRates;
  monthlySeries: TimeSeriesPoint[];
  yearlySeries: TimeSeriesPoint[];
  kpis: {
    bear: ScenarioKpis;
    base: ScenarioKpis;
    bull: ScenarioKpis;
  };
}

interface PresetProfile {
  label: string;
  description: string;
  baseMultiplier: number;
  downsideVolFactor: number;
  upsideVolFactor: number;
  minBearRate: number;
  maxBullRate: number;
}

export const VOLATILITY_PRESETS: Record<VolatilityPreset, PresetProfile> = {
  conservative: {
    label: 'Conservative',
    description: 'Haircut expected returns with defensive downside stress-testing.',
    baseMultiplier: 0.78,
    downsideVolFactor: 0.26,
    upsideVolFactor: 0.20,
    minBearRate: -0.02,
    maxBullRate: 0.22,
  },
  moderate: {
    label: 'Moderate',
    description: 'Historical baseline drift with balanced Bear/Bull dispersion.',
    baseMultiplier: 1.0,
    downsideVolFactor: 0.28,
    upsideVolFactor: 0.28,
    minBearRate: -0.04,
    maxBullRate: 0.30,
  },
  aggressive: {
    label: 'Aggressive',
    description: 'Higher growth expectations with wider volatility dispersion.',
    baseMultiplier: 1.2,
    downsideVolFactor: 0.34,
    upsideVolFactor: 0.38,
    minBearRate: -0.06,
    maxBullRate: 0.38,
  },
};

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function round2(value: number): number {
  return Math.round((value + Number.EPSILON) * 100) / 100;
}

/**
 * Derive annualized Bear, Base, and Bull effective return rates from the asset's
 * baseline expected return, volatility, and selected risk preset.
 */
export function computeScenarioRates(
  asset: MockAsset,
  preset: VolatilityPreset
): ScenarioRates {
  const profile = VOLATILITY_PRESETS[preset] ?? VOLATILITY_PRESETS.moderate;
  const base = clamp(asset.expectedAnnualReturn * profile.baseMultiplier, 0.01, 0.28);
  const bearSpread = Math.max(0.025, asset.annualVolatility * profile.downsideVolFactor);
  const bullSpread = Math.max(0.03, asset.annualVolatility * profile.upsideVolFactor);

  const bear = clamp(base - bearSpread, profile.minBearRate, base - 0.015);
  const bull = clamp(base + bullSpread, base + 0.02, profile.maxBullRate);

  return {
    bear: Number(bear.toFixed(4)),
    base: Number(base.toFixed(4)),
    bull: Number(bull.toFixed(4)),
  };
}

/**
 * Convert an effective annual rate to an exact monthly compounding rate:
 * (1 + r_monthly)^12 = 1 + r_annual.
 */
export function annualToMonthlyRate(annualRate: number): number {
  if (annualRate <= -0.99) {
    return -0.5;
  }
  return Math.pow(1 + annualRate, 1 / 12) - 1;
}

/**
 * Compute Annualized Money-Weighted Return (effective CAGR / IRR) for a DCA
 * cash-flow schedule:
 *   - initialInvestment at month 0
 *   - monthlyContribution at months 1..totalMonths
 *   - finalValue returned at month totalMonths
 *
 * Uses robust bisection on the monthly rate so it handles lump-sum only,
 * monthly-only, negative Bear returns, and zero-contribution edge cases cleanly.
 */
export function computeAnnualizedCagr(
  initialInvestment: number,
  monthlyContribution: number,
  totalMonths: number,
  finalValue: number
): number {
  const totalContributed = initialInvestment + monthlyContribution * totalMonths;
  if (totalMonths <= 0 || totalContributed <= 0 || finalValue <= 0) {
    return 0;
  }

  // Exact closed-form for pure lump-sum (no recurring monthly contributions)
  if (monthlyContribution === 0 && initialInvestment > 0) {
    const years = totalMonths / 12;
    return Math.pow(finalValue / initialInvestment, 1 / years) - 1;
  }

  // Future value of cash flows given monthly rate r:
  // FV(r) = initial * (1 + r)^N + monthly * sum_{k=0}^{N-1} (1 + r)^k
  const fvAtMonthlyRate = (r: number): number => {
    if (Math.abs(r) < 1e-10) {
      return initialInvestment + monthlyContribution * totalMonths;
    }
    const growth = Math.pow(1 + r, totalMonths);
    const annuityFactor = (growth - 1) / r;
    return initialInvestment * growth + monthlyContribution * annuityFactor;
  };

  let low = -0.25; // ~ -97% annual
  let high = 0.25; // ~ +1355% annual

  for (let i = 0; i < 80; i++) {
    const mid = (low + high) / 2;
    const fv = fvAtMonthlyRate(mid);
    if (Math.abs(fv - finalValue) < 1e-6) {
      low = mid;
      high = mid;
      break;
    }
    if (fv < finalValue) {
      low = mid;
    } else {
      high = mid;
    }
  }

  const monthlyIrr = (low + high) / 2;
  return Math.pow(1 + monthlyIrr, 12) - 1;
}

function buildKpis(
  finalValue: number,
  totalContributed: number,
  initialInvestment: number,
  monthlyContribution: number,
  totalMonths: number
): ScenarioKpis {
  const roundedFinal = round2(finalValue);
  const roundedContributed = round2(totalContributed);
  const netGainDollars = round2(roundedFinal - roundedContributed);
  const netGainPercent =
    roundedContributed > 0 ? (netGainDollars / roundedContributed) * 100 : 0;
  const annualizedCagr =
    computeAnnualizedCagr(
      initialInvestment,
      monthlyContribution,
      totalMonths,
      roundedFinal
    ) * 100;
  const capitalMultiple =
    roundedContributed > 0 ? roundedFinal / roundedContributed : 0;

  return {
    finalValue: roundedFinal,
    totalContributed: roundedContributed,
    netGainDollars,
    netGainPercent: round2(netGainPercent),
    annualizedCagr: round2(annualizedCagr),
    capitalMultiple: round2(capitalMultiple),
  };
}

/**
 * Run a deterministic client-side Dollar-Cost Averaging (DCA) projection
 * across Bear, Base, and Bull scenarios.
 * Supports any built-in mock asset or dynamically loaded live asset via `assetOverride`.
 */
export function runDcaSimulation(
  rawInput: SimulationInput,
  assetOverride?: MockAsset
): SimulationResult {
  const asset =
    assetOverride &&
    assetOverride.ticker.toUpperCase() === rawInput.ticker.trim().toUpperCase()
      ? assetOverride
      : findMockAssetByTicker(rawInput.ticker) ?? assetOverride ?? getAssetByTicker(rawInput.ticker);
  const initialInvestment = Math.max(0, Number.isFinite(rawInput.initialInvestment) ? rawInput.initialInvestment : 0);
  const monthlyContribution = Math.max(0, Number.isFinite(rawInput.monthlyContribution) ? rawInput.monthlyContribution : 0);
  const horizonYears = Math.round(clamp(Number.isFinite(rawInput.horizonYears) ? rawInput.horizonYears : 10, 1, 30));
  const preset: VolatilityPreset =
    rawInput.preset in VOLATILITY_PRESETS ? rawInput.preset : 'moderate';

  const normalizedInput: SimulationInput = {
    ticker: asset.ticker,
    initialInvestment,
    monthlyContribution,
    horizonYears,
    preset,
  };

  const annualRates = computeScenarioRates(asset, preset);
  const rBear = annualToMonthlyRate(annualRates.bear);
  const rBase = annualToMonthlyRate(annualRates.base);
  const rBull = annualToMonthlyRate(annualRates.bull);

  const totalMonths = horizonYears * 12;

  let contributed = initialInvestment;
  let bear = initialInvestment;
  let base = initialInvestment;
  let bull = initialInvestment;

  const monthlySeries: TimeSeriesPoint[] = [];
  const yearlySeries: TimeSeriesPoint[] = [];

  const initialPoint: TimeSeriesPoint = {
    month: 0,
    year: 0,
    label: 'Start',
    totalContributed: round2(contributed),
    bearValue: round2(bear),
    baseValue: round2(base),
    bullValue: round2(bull),
    compoundingGapBase: 0,
    compoundingGapBull: 0,
  };

  monthlySeries.push(initialPoint);
  yearlySeries.push(initialPoint);

  for (let m = 1; m <= totalMonths; m++) {
    bear = Math.max(0, bear * (1 + rBear) + monthlyContribution);
    base = Math.max(0, base * (1 + rBase) + monthlyContribution);
    bull = Math.max(0, bull * (1 + rBull) + monthlyContribution);
    contributed += monthlyContribution;

    const yearNumber = Math.floor(m / 12);
    const remMonths = m % 12;
    const isYearEnd = remMonths === 0;

    const point: TimeSeriesPoint = {
      month: m,
      year: round2(m / 12),
      label: isYearEnd ? `Yr ${yearNumber}` : `Y${yearNumber} M${remMonths}`,
      totalContributed: round2(contributed),
      bearValue: round2(bear),
      baseValue: round2(base),
      bullValue: round2(bull),
      compoundingGapBase: round2(base - contributed),
      compoundingGapBull: round2(bull - contributed),
    };

    monthlySeries.push(point);
    if (isYearEnd) {
      yearlySeries.push(point);
    }
  }

  return {
    asset,
    input: normalizedInput,
    annualRates,
    monthlySeries,
    yearlySeries,
    kpis: {
      bear: buildKpis(bear, contributed, initialInvestment, monthlyContribution, totalMonths),
      base: buildKpis(base, contributed, initialInvestment, monthlyContribution, totalMonths),
      bull: buildKpis(bull, contributed, initialInvestment, monthlyContribution, totalMonths),
    },
  };
}
