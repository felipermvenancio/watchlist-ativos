import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUpRight,
  BookOpen,
  Compass,
  FlaskConical,
  Github,
  Info,
  Radio,
  SlidersHorizontal,
} from 'lucide-react';
import {
  DEFAULT_EXPLORE_TICKER,
  getAssetByTicker,
  MOCK_ASSETS,
  QUICK_SWITCHER_TICKERS,
  type MockAsset,
} from './data/mockAssets';
import { fetchAssetProfile, type DataMode } from './services/assetService';
import { ExploreAndStudy } from './components/ExploreAndStudy';
import { ExploreSkeleton } from './components/ExploreSkeleton';
import { SimulateAndPlan } from './components/SimulateAndPlan';
import { AboutMethodologyModal } from './components/AboutMethodologyModal';
import { GlobalAssetSearch } from './components/GlobalAssetSearch';

type ActiveTab = 'explore' | 'simulate';

const GITHUB_REPO_URL = 'https://github.com/felipermvenancio/watchlist-ativos';

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<ActiveTab>('explore');
  const [selectedTicker, setSelectedTicker] = useState<string>(DEFAULT_EXPLORE_TICKER);
  const [activeAsset, setActiveAsset] = useState<MockAsset>(() =>
    getAssetByTicker(DEFAULT_EXPLORE_TICKER)
  );
  const [dataMode, setDataMode] = useState<DataMode>('demo');
  const [loadNotice, setLoadNotice] = useState<string | null>(null);
  const [isLoadingAsset, setIsLoadingAsset] = useState<boolean>(false);
  const [isAboutOpen, setIsAboutOpen] = useState<boolean>(false);

  const requestSeqRef = useRef<number>(0);

  const loadTicker = useCallback(async (ticker: string, showSkeleton: boolean) => {
    const reqId = ++requestSeqRef.current;
    const startedAt = performance.now();

    if (showSkeleton) {
      setIsLoadingAsset(true);
    }

    const { asset, mode, notice } = await fetchAssetProfile(ticker);

    if (showSkeleton) {
      const elapsed = performance.now() - startedAt;
      const minSkeletonMs = 240;
      if (elapsed < minSkeletonMs) {
        await new Promise((resolve) => window.setTimeout(resolve, minSkeletonMs - elapsed));
      }
    }

    if (reqId !== requestSeqRef.current) return;

    setActiveAsset(asset);
    setDataMode(mode);
    setLoadNotice(notice ?? null);
    setIsLoadingAsset(false);
  }, []);

  // On initial mount, try live backend silently in background (keeps instant first paint on NVDA)
  useEffect(() => {
    void loadTicker(DEFAULT_EXPLORE_TICKER, false);
  }, [loadTicker]);

  const handleSelectTicker = useCallback(
    (ticker: string) => {
      const upper = ticker.trim().toUpperCase();
      if (!upper) return;
      setSelectedTicker(upper);
      void loadTicker(upper, activeTab === 'explore');
    },
    [activeTab, loadTicker]
  );

  const handleExploreTicker = useCallback(
    (ticker: string) => {
      const upper = ticker.trim().toUpperCase();
      if (!upper) return;
      setActiveTab('explore');
      setSelectedTicker(upper);
      void loadTicker(upper, true);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    },
    [loadTicker]
  );

  const handleSimulateDca = useCallback(
    (ticker: string) => {
      const upper = ticker.trim().toUpperCase();
      if (!upper) return;
      setSelectedTicker(upper);
      setActiveTab('simulate');
      void loadTicker(upper, false);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    },
    [loadTicker]
  );

  return (
    <div className="min-h-screen bg-[#09090B] text-zinc-100 flex flex-col">
      {/* STICKY TOP NAVIGATION BAR */}
      <header className="sticky top-0 z-40 border-b border-zinc-800/80 bg-[#09090B]/92 backdrop-blur-md">
        <div className="mx-auto max-w-7xl px-4 sm:px-6">
          {/* Primary Row: Brand + Main Tabs + Global Search + Status Pill + GitHub */}
          <div className="flex min-h-15 flex-wrap items-center justify-between gap-3 py-2.5">
            <div className="flex items-center gap-4 lg:gap-5">
              {/* Brand */}
              <button
                type="button"
                onClick={() => setActiveTab('explore')}
                className="flex items-center gap-2.5 text-left cursor-pointer group shrink-0"
              >
                <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-blue-600 text-xs font-bold tracking-wider text-white shadow-md shadow-indigo-500/25">
                  CA
                </span>
                <div>
                  <div className="text-sm font-bold tracking-tight text-zinc-50 group-hover:text-white">
                    CoreAssets
                  </div>
                  <div className="text-[10px] font-medium uppercase tracking-wider text-zinc-500">
                    US Equities · ETFs · Crypto
                  </div>
                </div>
              </button>

              {/* Primary Tabs */}
              <nav
                className="inline-flex items-center rounded-lg border border-zinc-800/80 bg-[#111114] p-1 shrink-0"
                aria-label="Primary Workspace"
              >
                <button
                  type="button"
                  onClick={() => setActiveTab('explore')}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                    activeTab === 'explore'
                      ? 'bg-zinc-800 text-zinc-50 shadow-sm'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  <Compass className="h-3.5 w-3.5 text-indigo-400" />
                  Explore &amp; Study
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('simulate')}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                    activeTab === 'simulate'
                      ? 'bg-zinc-800 text-zinc-50 shadow-sm'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5 text-emerald-400" />
                  Simulate &amp; Plan
                </button>
              </nav>
            </div>

            {/* Center: Global Search with Autocomplete */}
            <div className="order-3 w-full md:order-2 md:w-auto md:flex-1 md:max-w-sm">
              <GlobalAssetSearch
                onSelectExplore={handleExploreTicker}
                onSelectSimulate={handleSimulateDca}
                onModeDetected={(mode) => setDataMode(mode)}
              />
            </div>

            {/* Right: Live/Demo Status Pill + About + GitHub */}
            <div className="order-2 flex items-center gap-2 md:order-3">
              {/* Dynamic Data Source Status Pill */}
              <div className="group relative hidden sm:block">
                {dataMode === 'live' ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-semibold text-emerald-300 cursor-help">
                    <Radio className="h-3 w-3 animate-pulse" />
                    Live Data
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/25 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-300 cursor-help">
                    <FlaskConical className="h-3 w-3" />
                    Demo / Sample Data
                  </span>
                )}
                <div
                  role="tooltip"
                  className="pointer-events-none invisible absolute right-0 top-full z-50 mt-2 w-72 rounded-lg border border-zinc-700/90 bg-[#111114] p-3 text-xs leading-relaxed text-zinc-300 opacity-0 shadow-2xl transition-all duration-150 group-hover:visible group-hover:opacity-100"
                >
                  {dataMode === 'live' ? (
                    <>
                      <div className="mb-1 font-semibold text-emerald-300">
                        Connected to Live FastAPI Backend
                      </div>
                      Quotes, historical price series, fundamentals, and US financial news
                      are streaming live. Educational use only; not financial advice.
                    </>
                  ) : (
                    <>
                      <div className="mb-1 font-semibold text-zinc-100">
                        Client-Side Demo Mode ({MOCK_ASSETS.length} Curated Assets)
                      </div>
                      Using built-in sample USD market data with zero backend required. Run
                      the optional FastAPI server for live quotes across any US ticker.
                    </>
                  )}
                </div>
              </div>

              <button
                type="button"
                onClick={() => setIsAboutOpen(true)}
                className="hidden lg:inline-flex items-center gap-1.5 rounded-lg border border-zinc-800/80 bg-[#111114] px-2.5 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-50 cursor-pointer"
              >
                <BookOpen className="h-3.5 w-3.5 text-indigo-400" />
                About
              </button>

              <a
                href={GITHUB_REPO_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800/80 bg-[#111114] px-2.5 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-50"
              >
                <Github className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">View Source on GitHub →</span>
                <span className="xl:hidden">GitHub</span>
              </a>
            </div>
          </div>

          {/* Secondary Strip: Quick Asset Switcher */}
          <div className="flex items-center justify-between gap-3 border-t border-zinc-800/70 py-2 overflow-x-auto">
            <div className="flex items-center gap-1.5" role="group" aria-label="Quick asset switcher">
              <span className="mr-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-500 shrink-0">
                Quick Switch
              </span>
              {QUICK_SWITCHER_TICKERS.map((ticker) => {
                const isSelected = activeAsset.ticker === ticker;
                return (
                  <button
                    key={ticker}
                    type="button"
                    onClick={() => handleSelectTicker(ticker)}
                    className={`rounded-md border px-2.5 py-1 text-xs font-semibold tabular-nums transition cursor-pointer shrink-0 ${
                      isSelected
                        ? 'border-indigo-500/60 bg-indigo-500/15 text-indigo-300'
                        : 'border-zinc-800/80 bg-[#111114] text-zinc-400 hover:border-zinc-700 hover:text-zinc-100'
                    }`}
                  >
                    {ticker}
                  </button>
                );
              })}
            </div>

            <span className="hidden lg:inline-flex items-center gap-1.5 text-[11px] text-zinc-500 shrink-0">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  dataMode === 'live' ? 'bg-emerald-400' : 'bg-indigo-400'
                }`}
              />
              {dataMode === 'live'
                ? 'Live US Stocks, ETFs & Crypto via FastAPI'
                : `${MOCK_ASSETS.length} built-in US assets · Press / to search`}
            </span>
          </div>
        </div>
      </header>

      {/* MAIN CONTENT */}
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">
        {loadNotice && (
          <div className="mb-4 flex items-center gap-2 rounded-lg border border-amber-500/25 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
            <Info className="h-4 w-4 shrink-0 text-amber-400" />
            <span>{loadNotice}</span>
          </div>
        )}

        {activeTab === 'explore' ? (
          isLoadingAsset ? (
            <ExploreSkeleton />
          ) : (
            <ExploreAndStudy asset={activeAsset} onSimulateDca={handleSimulateDca} />
          )
        ) : (
          <SimulateAndPlan
            selectedTicker={selectedTicker}
            activeAssetData={activeAsset}
            onTickerChange={(ticker) => {
              setSelectedTicker(ticker);
              void loadTicker(ticker, false);
            }}
          />
        )}
      </main>

      {/* CLEAN ABOUT & METHODOLOGY FOOTER */}
      <footer className="mt-10 border-t border-zinc-800/80 bg-[#09090B]">
        <div className="mx-auto max-w-7xl px-4 py-8 sm:px-6">
          <div className="grid grid-cols-1 gap-6 md:grid-cols-12 md:items-start">
            {/* Mission & Disclaimer */}
            <div className="space-y-2 md:col-span-7">
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold text-zinc-100">
                  About &amp; Methodology
                </span>
                <button
                  type="button"
                  onClick={() => setIsAboutOpen(true)}
                  className="rounded-md border border-zinc-800 bg-[#111114] px-2 py-0.5 text-[11px] font-medium text-indigo-300 transition hover:border-indigo-500/40 hover:text-indigo-200 cursor-pointer"
                >
                  Read full details
                </button>
              </div>
              <p className="text-xs leading-relaxed text-zinc-400">
                Open-source initiative dedicated to making investment analysis frameworks
                and compounding/DCA simulation accessible and easy to understand for
                retail learners.
              </p>
              <p className="text-[11px] leading-relaxed text-zinc-500">
                For educational and simulation purposes only. Displayed figures use sample
                demo data (or public live feeds when connected) and do not constitute
                financial advice.
              </p>
            </div>

            {/* Tech Stack & GitHub */}
            <div className="flex flex-col gap-3 md:col-span-5 md:items-end">
              <div className="flex flex-wrap items-center gap-1.5">
                {['React', 'TypeScript', 'Tailwind CSS', 'Recharts', 'FastAPI'].map(
                  (tech) => (
                    <span
                      key={tech}
                      className="rounded-md border border-zinc-800/80 bg-[#111114] px-2 py-0.5 text-[11px] font-medium text-zinc-400"
                    >
                      {tech}
                    </span>
                  )
                )}
              </div>
              <a
                href={GITHUB_REPO_URL}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-300 transition hover:text-white"
              >
                <Github className="h-3.5 w-3.5" />
                View Source on GitHub
                <ArrowUpRight className="h-3.5 w-3.5 text-zinc-500" />
              </a>
            </div>
          </div>
        </div>
      </footer>

      <AboutMethodologyModal
        isOpen={isAboutOpen}
        onClose={() => setIsAboutOpen(false)}
        githubUrl={GITHUB_REPO_URL}
      />
    </div>
  );
};

export default App;
