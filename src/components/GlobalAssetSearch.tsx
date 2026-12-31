import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, Search, SlidersHorizontal, X } from 'lucide-react';
import type { AssetCategory, SearchResultItem } from '../data/mockAssets';
import { searchAssets, type DataMode } from '../services/assetService';

interface GlobalAssetSearchProps {
  onSelectExplore: (ticker: string) => void;
  onSelectSimulate: (ticker: string) => void;
  onModeDetected?: (mode: DataMode) => void;
}

function getCategoryPill(category: AssetCategory): string {
  if (category === 'Crypto') {
    return 'bg-amber-500/10 text-amber-300 border-amber-500/25';
  }
  if (category === 'US ETF') {
    return 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25';
  }
  return 'bg-sky-500/10 text-sky-300 border-sky-500/25';
}

export const GlobalAssetSearch: React.FC<GlobalAssetSearchProps> = ({
  onSelectExplore,
  onSelectSimulate,
  onModeDetected,
}) => {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResultItem[]>([]);
  const [isOpen, setIsOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [highlightedIndex, setHighlightedIndex] = useState(0);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Press "/" anywhere outside inputs to focus global search
  useEffect(() => {
    const handleGlobalKey = (e: KeyboardEvent) => {
      if (
        e.key === '/' &&
        document.activeElement?.tagName !== 'INPUT' &&
        document.activeElement?.tagName !== 'TEXTAREA' &&
        document.activeElement?.tagName !== 'SELECT'
      ) {
        e.preventDefault();
        inputRef.current?.focus();
        setIsOpen(true);
      }
    };
    window.addEventListener('keydown', handleGlobalKey);
    return () => window.removeEventListener('keydown', handleGlobalKey);
  }, []);

  // Click outside to close dropdown
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Debounced hybrid search
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setIsLoading(true);
      const { results: items, mode } = await searchAssets(query);
      if (!cancelled) {
        setResults(items);
        setHighlightedIndex(0);
        setIsLoading(false);
        onModeDetected?.(mode);
      }
    }, 150);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query, isOpen, onModeDetected]);

  const chooseExplore = (ticker: string) => {
    setQuery('');
    setIsOpen(false);
    inputRef.current?.blur();
    onSelectExplore(ticker.toUpperCase());
  };

  const chooseSimulate = (ticker: string, e?: React.MouseEvent) => {
    e?.stopPropagation();
    setQuery('');
    setIsOpen(false);
    inputRef.current?.blur();
    onSelectSimulate(ticker.toUpperCase());
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      setIsOpen(false);
      inputRef.current?.blur();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHighlightedIndex((prev) => Math.min(results.length - 1, prev + 1));
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHighlightedIndex((prev) => Math.max(0, prev - 1));
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      if (results[highlightedIndex]) {
        chooseExplore(results[highlightedIndex].ticker);
      } else if (query.trim().length > 0) {
        chooseExplore(query.trim().toUpperCase());
      }
    }
  };

  const trimmedQuery = query.trim().toUpperCase();
  const hasExactMatch = results.some((r) => r.ticker.toUpperCase() === trimmedQuery);

  return (
    <div ref={containerRef} className="relative w-full max-w-sm">
      <div className="relative flex items-center">
        <Search className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-zinc-500" />
        <input
          ref={inputRef}
          type="text"
          value={query}
          onFocus={() => setIsOpen(true)}
          onChange={(e) => {
            setQuery(e.target.value);
            setIsOpen(true);
          }}
          onKeyDown={handleKeyDown}
          placeholder="Search any US stock, ETF, or crypto..."
          aria-label="Search any US stock, ETF, or cryptocurrency"
          aria-expanded={isOpen}
          aria-autocomplete="list"
          className="w-full rounded-lg border border-zinc-800/90 bg-[#111114] py-1.5 pl-8 pr-14 text-xs text-zinc-100 placeholder-zinc-500 outline-none transition focus:border-indigo-500/80 focus:ring-2 focus:ring-indigo-500/20"
        />
        {query ? (
          <button
            type="button"
            onClick={() => {
              setQuery('');
              inputRef.current?.focus();
            }}
            aria-label="Clear search"
            className="absolute right-2 rounded p-0.5 text-zinc-500 hover:text-zinc-200 cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        ) : (
          <kbd className="pointer-events-none absolute right-2.5 hidden rounded border border-zinc-800 bg-[#09090B] px-1.5 py-0.5 text-[10px] font-medium text-zinc-500 sm:inline-block">
            /
          </kbd>
        )}
      </div>

      {/* Autocomplete Popover */}
      {isOpen && (
        <div
          role="listbox"
          className="absolute left-0 top-full z-50 mt-1.5 max-h-96 w-full min-w-[320px] sm:w-[420px] overflow-y-auto rounded-xl border border-zinc-800 bg-[#111114] p-1.5 shadow-2xl shadow-black/70"
        >
          <div className="flex items-center justify-between px-2.5 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
            <span>{query.trim() ? 'Matching US Assets' : 'Popular US Stocks, ETFs & Crypto'}</span>
            {isLoading && <span className="text-indigo-400">Searching...</span>}
          </div>

          {results.length === 0 && !isLoading ? (
            <div className="px-3 py-4 text-center text-xs text-zinc-400">
              No cached match for <strong className="text-zinc-200">{trimmedQuery}</strong>.
            </div>
          ) : (
            <div className="space-y-0.5">
              {results.map((item, idx) => (
                <div
                  key={`${item.ticker}-${item.category}`}
                  role="option"
                  aria-selected={idx === highlightedIndex}
                  onMouseEnter={() => setHighlightedIndex(idx)}
                  onClick={() => chooseExplore(item.ticker)}
                  className={`flex items-center justify-between gap-2 rounded-lg px-2.5 py-2 transition cursor-pointer ${
                    idx === highlightedIndex ? 'bg-zinc-800/80' : 'hover:bg-zinc-900/70'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-bold tabular-nums text-zinc-100 shrink-0">
                        {item.ticker}
                      </span>
                      <span
                        className={`shrink-0 whitespace-nowrap rounded-full border px-2 py-0.5 text-[10px] font-medium leading-none ${getCategoryPill(
                          item.category
                        )}`}
                      >
                        {item.category}
                      </span>
                    </div>
                    <div className="truncate text-[11px] text-zinc-400">
                      {item.name} · <span className="text-zinc-500">{item.sector}</span>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={(e) => chooseSimulate(item.ticker, e)}
                    title={`Simulate DCA for ${item.ticker}`}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-1 text-[10px] font-semibold text-indigo-300 transition hover:bg-indigo-500/20 hover:text-indigo-200 cursor-pointer"
                  >
                    <SlidersHorizontal className="h-3 w-3" />
                    DCA
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Direct lookup option for ANY typed US ticker */}
          {trimmedQuery.length >= 1 && !hasExactMatch && /^[A-Z0-9-]{1,10}$/.test(trimmedQuery) && (
            <div className="mt-1 border-t border-zinc-800/80 pt-1">
              <button
                type="button"
                onClick={() => chooseExplore(trimmedQuery)}
                className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-xs text-indigo-300 transition hover:bg-indigo-500/10 cursor-pointer"
              >
                <span>
                  Look up <strong className="font-semibold text-zinc-100">{trimmedQuery}</strong>{' '}
                  in Explore &amp; Study
                </span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
