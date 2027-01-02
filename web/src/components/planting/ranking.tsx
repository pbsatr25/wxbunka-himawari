"use client";

import { Search, X } from "lucide-react";
import { ToggleGroup } from "radix-ui";
import { useEffect, useRef } from "react";
import { StatusMark, statusLabel } from "@/components/status";
import { Button, IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Segmented } from "@/components/ui/segmented";
import { cn } from "@/lib/cn";
import { delayText, displayName, FARM_MIN_KM2, signed, STATUS_LABEL, STATUS_ORDER, type Area, type PlantingStatus, type Regency } from "@/lib/planting";

export function RankingSkeleton() {
  return (
    <div role="status" aria-label="Loading regencies" className="flex flex-col">
      {Array.from({ length: 9 }, (_, index) => (
        <div key={index} className="flex h-14 animate-pulse-soft items-center gap-3 px-2">
          <span className="ml-8 size-7 rounded-sm bg-card-hover" />
          <span className="flex flex-1 flex-col gap-2"><span className="h-3 w-[130px] rounded-[4px] bg-card-hover" /><span className="h-2.5 w-[72px] rounded-[4px] bg-card-hover" /></span>
          <span className="h-3 w-12 rounded-[4px] bg-card-hover" />
        </div>
      ))}
    </div>
  );
}

const AREAS: { value: Area; label: string }[] = [{ value: "farm", label: "Farming areas" }, { value: "all", label: "All Java" }];

export function LoadFailed({ season, onRetry }: { season: string; onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2 rounded-lg bg-card p-5">
      <p className="text-title font-bold">The {season} data did not load</p>
      <p className="text-label text-muted">Your connection dropped or the file is being updated.</p>
      <Button onClick={onRetry} className="mt-2">Try again</Button>
    </div>
  );
}

export function Ranking({ regencies, matches, counts, query, statuses, normalLabel, returnTo, area, leftOut, onArea, onQuery, onStatuses, onPick, onFocusRow }: {
  /** Every counted regency, worst first; the rank stays the same while filtering. */
  regencies: Regency[];
  matches: Set<string>;
  counts: Record<PlantingStatus, number>;
  query: string;
  statuses: PlantingStatus[];
  normalLabel: string;
  /** Regency whose row takes the focus, after its panel has closed. */
  returnTo: string | null;
  area: Area;
  /** Regencies that match the search but are not farming areas. */
  leftOut: Regency[];
  onArea: (area: Area) => void;
  onQuery: (query: string) => void;
  onStatuses: (statuses: PlantingStatus[]) => void;
  onPick: (id: string) => void;
  onFocusRow: (id: string | null) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLOListElement>(null);
  const shown = regencies.map((item, index) => ({ item, rank: index + 1 })).filter(({ item }) => matches.has(item.regency_id));

  useEffect(() => {
    if (returnTo) list.current?.querySelector<HTMLElement>(`[data-id="${returnTo}"]`)?.focus();
  }, [returnTo]);

  const reset = () => {
    onQuery("");
    onStatuses([]);
    input.current?.focus();
  };

  return (
    <section aria-labelledby="ranking-title" className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex items-baseline justify-between max-md:sr-only">
        <h2 id="ranking-title" className="text-section font-bold">Regencies by risk</h2>
        <p aria-live="polite" className="text-label text-muted">{shown.length === regencies.length ? `${regencies.length} regencies` : `${shown.length} of ${regencies.length}`}</p>
      </div>

      <Segmented label="Areas to rank and count" value={area} options={AREAS} onChange={onArea} className="bg-card!" />

      <div className="relative max-lg:order-none max-md:order-1">
        <Icon of={Search} className="pointer-events-none absolute top-1/2 left-3.5 -translate-y-1/2 text-muted" />
        <input
          ref={input}
          type="search"
          aria-label="Search a regency"
          placeholder="Search a regency"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          className="h-11 w-full rounded-md bg-card pr-11 pl-10.5 text-title placeholder:text-muted md:text-label lg:h-10 [&::-webkit-search-cancel-button]:hidden"
        />
        {query && <IconButton label="Clear search" onClick={() => { onQuery(""); input.current?.focus(); }} className="absolute top-1/2 right-0.5 -translate-y-1/2 hover:bg-card-hover"><Icon of={X} size={16} /></IconButton>}
      </div>

      <ToggleGroup.Root type="multiple" value={statuses} onValueChange={(next) => onStatuses(next as PlantingStatus[])} aria-label="Filter by status" className="grid grid-cols-2 gap-2 lg:flex lg:gap-1">
        {STATUS_ORDER.map((status) => (
          <ToggleGroup.Item
            key={status}
            value={status}
            className={cn(
              "hit group flex items-center rounded-md bg-card text-label transition-colors hover:bg-card-hover data-[state=on]:bg-frame data-[state=on]:text-on-dark",
              "h-11 gap-2 px-2 pr-3 lg:h-8 lg:flex-auto lg:justify-center lg:gap-1.5 lg:rounded-sm lg:px-2 lg:text-caption lg:font-bold",
            )}
          >
            <span className="lg:hidden"><StatusMark status={status} /></span>
            <span className="flex-1 text-left lg:flex-none">{STATUS_LABEL[status].short}</span>
            <span className="font-bold lg:font-medium lg:text-muted lg:group-data-[state=on]:text-on-dark-muted">{counts[status]}</span>
          </ToggleGroup.Item>
        ))}
      </ToggleGroup.Root>

      {shown.length ? (
        <div className="flex min-h-0 flex-1 flex-col max-md:order-2">
          <div className="flex justify-between px-2 pb-1 text-caption text-muted"><span>Worst first</span><span>Rain vs {normalLabel}</span></div>
          <ol ref={list} className="relative -mx-1 min-h-0 flex-1 px-1 md:overflow-y-auto md:overscroll-contain">
            {shown.map(({ item, rank }) => (
              <li key={item.regency_id}>
                <button
                  type="button"
                  data-id={item.regency_id}
                  onClick={() => onPick(item.regency_id)}
                  onMouseEnter={() => onFocusRow(item.regency_id)}
                  onMouseLeave={() => onFocusRow(null)}
                  onFocus={(event) => event.target.matches(":focus-visible") && onFocusRow(item.regency_id)}
                  onBlur={() => onFocusRow(null)}
                  className="flex h-14 w-full items-center gap-3 rounded-md px-2 text-left transition-colors hover:bg-card focus-visible:-outline-offset-2 active:bg-card-hover"
                >
                  <span className="w-5 shrink-0 text-right text-caption text-muted">{rank}</span>
                  <StatusMark status={item.planting_status} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-label font-bold">{displayName(item)}</span>
                    <span className="block text-caption text-muted">{item.province}<span className="sr-only">, {statusLabel(item.planting_status)}</span></span>
                  </span>
                  <span className="shrink-0 text-right">
                    <span className="block text-label font-bold">{item.planting_status && item.rainfall_anomaly_pct !== null ? `${signed(item.rainfall_anomaly_pct)}%` : "No data"}</span>
                    <span className="block text-caption text-muted">{item.planting_status && delayText(item.onset_delay_dekads)}</span>
                  </span>
                </button>
              </li>
            ))}
            {leftOut.length > 0 && (
              <li className="flex items-center justify-between gap-3 px-2 py-3 text-caption text-muted">
                {leftOut.length} more {leftOut.length === 1 ? "match has" : "matches have"} under {FARM_MIN_KM2} km² of cropland.
                <Button onClick={() => onArea("all")} className="shrink-0">Show</Button>
              </li>
            )}
          </ol>
        </div>
      ) : leftOut.length ? (
        <div className="flex flex-col items-start gap-2 rounded-lg bg-card p-5 max-md:order-2">
          <p className="text-title font-bold">Not among the farming areas</p>
          <p className="text-label text-muted">{leftOut.length === 1 ? `${displayName(leftOut[0])} has` : `${leftOut.length} matches have`} under {FARM_MIN_KM2} km² of cropland.</p>
          <Button onClick={() => onArea("all")} className="mt-2">Search all Java</Button>
        </div>
      ) : (
        <div className="flex flex-col items-start gap-2 rounded-lg bg-card p-5 max-md:order-2">
          <p className="text-title font-bold">{query ? `No regency called “${query.trim()}”` : "No regency has this status"}</p>
          <p className="text-label text-muted">
            {/\bsolo\b/i.test(query) ? `Surakarta is the official name. Try that, or clear the search to see all ${regencies.length}.` : statuses.length ? `A status filter is on. Clear the filters to see all ${regencies.length}.` : `Check the spelling, or clear the search to see all ${regencies.length}.`}
          </p>
          <Button onClick={reset} className="mt-2">{statuses.length ? "Clear filters" : "Clear search"}</Button>
        </div>
      )}
    </section>
  );
}
