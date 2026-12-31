import React from 'react';

export const ExploreSkeleton: React.FC = () => {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading asset study data">
      {/* Header + Chart Card Skeleton */}
      <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-6">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
          <div className="space-y-2.5">
            <div className="flex items-center gap-2.5">
              <div className="ca-skeleton h-7 w-20 rounded-md" />
              <div className="ca-skeleton h-5 w-20 rounded-full" />
            </div>
            <div className="ca-skeleton h-5 w-64 rounded-md" />
            <div className="ca-skeleton h-4 w-96 max-w-full rounded-md" />
          </div>
          <div className="flex flex-col items-start gap-2 sm:items-end">
            <div className="ca-skeleton h-9 w-36 rounded-md" />
            <div className="ca-skeleton h-5 w-28 rounded-md" />
          </div>
        </div>

        <div className="mt-6 flex items-center justify-between">
          <div className="ca-skeleton h-5 w-36 rounded-md" />
          <div className="flex gap-1.5">
            <div className="ca-skeleton h-7 w-11 rounded-md" />
            <div className="ca-skeleton h-7 w-11 rounded-md" />
            <div className="ca-skeleton h-7 w-11 rounded-md" />
            <div className="ca-skeleton h-7 w-11 rounded-md" />
          </div>
        </div>

        <div className="ca-skeleton mt-4 h-72 w-full rounded-lg" />
      </div>

      {/* Metrics Grid Skeleton */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {Array.from({ length: 6 }).map((_, idx) => (
          <div
            key={idx}
            className="rounded-xl border border-zinc-800/80 bg-[#111114] p-4 space-y-2"
          >
            <div className="ca-skeleton h-3.5 w-20 rounded" />
            <div className="ca-skeleton h-6 w-24 rounded" />
            <div className="ca-skeleton h-3 w-16 rounded" />
          </div>
        ))}
      </div>

      {/* Time-Horizon Cards Skeleton */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {Array.from({ length: 3 }).map((_, idx) => (
          <div
            key={idx}
            className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <div className="ca-skeleton h-4 w-28 rounded" />
              <div className="ca-skeleton h-5 w-24 rounded-full" />
            </div>
            <div className="space-y-2 pt-1">
              <div className="ca-skeleton h-3.5 w-full rounded" />
              <div className="ca-skeleton h-3.5 w-11/12 rounded" />
              <div className="ca-skeleton h-3.5 w-4/5 rounded" />
            </div>
          </div>
        ))}
      </div>

      {/* Bull vs Bear Skeleton */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {Array.from({ length: 2 }).map((_, idx) => (
          <div
            key={idx}
            className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5 space-y-3"
          >
            <div className="ca-skeleton h-5 w-32 rounded" />
            <div className="ca-skeleton h-3.5 w-full rounded" />
            <div className="ca-skeleton h-3.5 w-5/6 rounded" />
            <div className="ca-skeleton h-3.5 w-4/5 rounded" />
          </div>
        ))}
      </div>
    </div>
  );
};
