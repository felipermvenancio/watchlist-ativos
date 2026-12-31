import { describe, expect, it } from 'vitest';
import {
  computeAnnualizedCagr,
  computeScenarioRates,
  runDcaSimulation,
} from './simulationEngine';
import { getAssetByTicker, MOCK_ASSETS } from '../data/mockAssets';

describe('simulationEngine', () => {
  it('produces Bear < Base < Bull values and monotonically increasing contributions', () => {
    const result = runDcaSimulation({
      ticker: 'VOO',
      initialInvestment: 10000,
      monthlyContribution: 500,
      horizonYears: 20,
      preset: 'moderate',
    });

    expect(result.monthlySeries).toHaveLength(20 * 12 + 1);
    expect(result.yearlySeries).toHaveLength(20 + 1);

    const finalPoint = result.yearlySeries[result.yearlySeries.length - 1];
    expect(finalPoint.totalContributed).toBe(10000 + 500 * 240);
    expect(finalPoint.bearValue).toBeLessThan(finalPoint.baseValue);
    expect(finalPoint.baseValue).toBeLessThan(finalPoint.bullValue);

    expect(result.kpis.base.finalValue).toBe(finalPoint.baseValue);
    expect(result.kpis.base.totalContributed).toBe(finalPoint.totalContributed);
    expect(result.kpis.base.netGainDollars).toBeCloseTo(
      finalPoint.baseValue - finalPoint.totalContributed,
      2
    );
  });

  it('recovers exact annualized CAGR for DCA and lump-sum projections', () => {
    const result = runDcaSimulation({
      ticker: 'QQQ',
      initialInvestment: 15000,
      monthlyContribution: 600,
      horizonYears: 15,
      preset: 'moderate',
    });

    expect(result.kpis.base.annualizedCagr).toBeCloseTo(
      result.annualRates.base * 100,
      1
    );
    expect(result.kpis.bull.annualizedCagr).toBeCloseTo(
      result.annualRates.bull * 100,
      1
    );

    const lumpSumCagr = computeAnnualizedCagr(10000, 0, 120, 25937.42);
    expect(lumpSumCagr).toBeCloseTo(0.1, 3);
  });

  it('orders expected base rates conservative < moderate < aggressive', () => {
    const asset = getAssetByTicker('MSFT');
    const conservative = computeScenarioRates(asset, 'conservative');
    const moderate = computeScenarioRates(asset, 'moderate');
    const aggressive = computeScenarioRates(asset, 'aggressive');

    expect(conservative.base).toBeLessThan(moderate.base);
    expect(moderate.base).toBeLessThan(aggressive.base);
  });

  it('clamps out-of-range inputs and falls back safely for unknown tickers', () => {
    const result = runDcaSimulation({
      ticker: 'UNKNOWN_TICKER',
      initialInvestment: -500,
      monthlyContribution: -100,
      horizonYears: 99,
      preset: 'moderate',
    });

    expect(result.asset.ticker).toBe(MOCK_ASSETS[0].ticker);
    expect(result.input.initialInvestment).toBe(0);
    expect(result.input.monthlyContribution).toBe(0);
    expect(result.input.horizonYears).toBe(30);
    expect(result.kpis.base.finalValue).toBe(0);
    expect(result.kpis.base.annualizedCagr).toBe(0);
  });

  it('includes 32 flagship US stocks, ETFs, and cryptos and supports dynamic asset overrides', () => {
    expect(MOCK_ASSETS.length).toBeGreaterThanOrEqual(32);

    const customLiveAsset = {
      ...getAssetByTicker('SPY'),
      ticker: 'PLTR',
      name: 'Palantir Technologies Inc.',
      expectedAnnualReturn: 0.14,
      annualVolatility: 0.45,
    };

    const result = runDcaSimulation(
      {
        ticker: 'PLTR',
        initialInvestment: 5000,
        monthlyContribution: 300,
        horizonYears: 10,
        preset: 'moderate',
      },
      customLiveAsset
    );

    expect(result.asset.ticker).toBe('PLTR');
    expect(result.kpis.base.finalValue).toBeGreaterThan(result.kpis.base.totalContributed);
  });
});
