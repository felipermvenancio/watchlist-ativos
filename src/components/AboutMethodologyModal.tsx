import React, { useEffect } from 'react';
import {
  AlertCircle,
  BookOpen,
  Code2,
  ExternalLink,
  Github,
  X,
} from 'lucide-react';

interface AboutMethodologyModalProps {
  isOpen: boolean;
  onClose: () => void;
  githubUrl: string;
}

const TECH_STACK = [
  { name: 'React', detail: 'Component UI & instant client-side state' },
  { name: 'TypeScript', detail: 'Strict types & pure DCA math engine' },
  { name: 'Tailwind CSS', detail: 'Dark-mode fintech design system' },
  { name: 'Recharts', detail: 'Responsive area charts & USD tooltips' },
];

export const AboutMethodologyModal: React.FC<AboutMethodologyModalProps> = ({
  isOpen,
  onClose,
  githubUrl,
}) => {
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="about-methodology-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl rounded-2xl border border-zinc-800/90 bg-[#111114] p-6 shadow-2xl shadow-black/60"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-zinc-800/80 pb-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-400">
              <BookOpen className="h-4 w-4" />
            </span>
            <div>
              <h2
                id="about-methodology-title"
                className="text-base font-semibold text-zinc-100"
              >
                About &amp; Methodology
              </h2>
              <p className="text-xs text-zinc-500">
                CoreAssets · Open-Source Investment Learning Studio
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close About and Methodology modal"
            className="rounded-lg border border-zinc-800 p-1.5 text-zinc-400 transition hover:border-zinc-700 hover:bg-zinc-800/70 hover:text-zinc-100 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-5 space-y-5">
          {/* Mission */}
          <div>
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
              Mission
            </h3>
            <p className="mt-1.5 text-sm leading-relaxed text-zinc-200">
              Open-source initiative dedicated to making investment analysis frameworks
              and compounding/DCA simulation accessible and easy to understand for retail
              learners.
            </p>
          </div>

          {/* Methodology Brief */}
          <div className="rounded-xl border border-zinc-800/80 bg-[#09090B] p-4 space-y-2">
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
              How It Works
            </h3>
            <ul className="space-y-1.5 text-xs leading-relaxed text-zinc-400">
              <li>
                <strong className="text-zinc-200">Explore &amp; Study:</strong> Organizes
                US Stocks (S&amp;P 500), US ETFs, and Crypto across three distinct holding
                windows (Short, Medium, Long-Term) alongside Bull/Bear theses and
                plain-English metric guides.
              </li>
              <li>
                <strong className="text-zinc-200">Simulate &amp; Plan:</strong> Runs a
                100% client-side TypeScript engine using exact monthly compounding and
                money-weighted IRR across Bear, Base, and Bull paths, persisted locally in{' '}
                <code className="rounded bg-zinc-900 px-1 py-0.5 text-zinc-300">
                  localStorage
                </code>
                .
              </li>
            </ul>
          </div>

          {/* Tech Stack */}
          <div>
            <h3 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
              <Code2 className="h-3.5 w-3.5 text-indigo-400" />
              Tech Stack
            </h3>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {TECH_STACK.map((item) => (
                <div
                  key={item.name}
                  className="rounded-lg border border-zinc-800/80 bg-[#09090B] px-3 py-2"
                >
                  <div className="text-xs font-semibold text-zinc-100">{item.name}</div>
                  <div className="text-[11px] text-zinc-500">{item.detail}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Educational Disclaimer */}
          <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/25 bg-amber-500/10 p-3.5">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <p className="text-xs leading-relaxed text-amber-200/90">
              <strong className="font-semibold text-amber-300">Disclaimer:</strong> For
              educational and simulation purposes only. Displayed figures use sample demo
              data and do not constitute financial advice.
            </p>
          </div>
        </div>

        {/* Footer Actions */}
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-zinc-800/80 pt-4">
          <a
            href={githubUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-2 rounded-lg border border-zinc-800 bg-[#09090B] px-3.5 py-2 text-xs font-semibold text-zinc-200 transition hover:border-zinc-700 hover:text-white"
          >
            <Github className="h-4 w-4" />
            github.com/felipermvenancio/watchlist-ativos
            <ExternalLink className="h-3.5 w-3.5 text-zinc-500" />
          </a>

          <button
            type="button"
            onClick={onClose}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 cursor-pointer"
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
};
