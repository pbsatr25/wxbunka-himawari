"use client";

import { useCallback, useMemo, useState } from "react";
import { Metrics } from "@/components/planting/metrics";
import { PlantingMap, type Highlight } from "@/components/planting/planting-map";
import { LoadFailed, Ranking, RankingSkeleton } from "@/components/planting/ranking";
import { RegencyPanel } from "@/components/planting/regency-panel";
import { useJson, useSiteData } from "@/lib/data";
import { centres, type RegencyShapes } from "@/lib/geo";
import { byRisk, countByStatus, dateTimeWib, dekadRange, headline, isFarmArea, matchesSearch, seasonLabel, type PlantingStatus } from "@/lib/planting";
import { useArea, useSelectedRegency } from "@/lib/url-state";
import { useViewport } from "@/lib/use-viewport";

export function PlantingPage() {
  const { meta, regencies, front, failed, reload } = useSiteData();
  const shapes = useJson<RegencyShapes>("/data/java_regencies.geojson");
  const viewport = useViewport();
  const [selected, setSelected] = useSelectedRegency();
  const [area, setArea] = useArea();
  const [query, setQuery] = useState("");
  const [statuses, setStatuses] = useState<PlantingStatus[]>([]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [returnTo, setReturnTo] = useState<string | null>(null);

  /** The regencies that are ranked, coloured and counted. */
  const counted = useMemo(() => regencies && (area === "farm" ? regencies.filter(isFarmArea) : regencies), [regencies, area]);
  const ranked = useMemo(() => counted && [...counted].sort(byRisk), [counted]);
  const found = useMemo(() => (ranked ?? []).filter((item) => matchesSearch(item, query)), [ranked, query]);
  const leftOut = useMemo(() => (query.trim() && area === "farm" ? (regencies ?? []).filter((item) => !isFarmArea(item) && matchesSearch(item, query)) : []), [regencies, area, query]);
  const visible = useMemo(
    () => new Set(found.filter((item) => !statuses.length || (item.planting_status && statuses.includes(item.planting_status))).map((item) => item.regency_id)),
    [found, statuses],
  );
  const middle = useMemo(() => (shapes.data ? centres(shapes.data) : null), [shapes.data]);
  const noun = area === "farm" ? "farming regencies" : "regencies";
  const current = regencies?.find((item) => item.regency_id === selected);

  const pick = useCallback((id: string) => { setReturnTo(null); setHighlight(null); void setSelected(id); }, [setSelected]);
  const close = useCallback(() => { setReturnTo(selected); void setSelected(null); }, [selected, setSelected]);
  const focusRow = useCallback((id: string | null) => {
    const at = id && middle?.get(id);
    setHighlight(at ? { id, at } : null);
  }, [middle]);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 rounded-xl bg-sheet p-4 md:grid md:grid-cols-[minmax(0,1fr)_340px] md:gap-4 lg:grid-cols-[minmax(0,1fr)_376px]">
      <div className="flex min-h-0 min-w-0 flex-col gap-3">
        <header className="flex items-end justify-between gap-6 lg:min-h-13">
          <div className="min-w-0">
            <h1 className="text-page font-bold">Rice planting map</h1>
            {meta && <p className="text-label text-muted md:hidden">{dekadRange(meta.active_dekad, "en", { year: true })}, {meta.chirps_data_status}</p>}
            <p className="text-label text-muted max-md:hidden">{counted ? <><span className="lg:hidden">{headline(counted, true, noun)}</span><span className="max-lg:hidden">{headline(counted, false, noun)}</span></> : " "}</p>
          </div>
          {meta && (
            <div className="shrink-0 text-right max-md:hidden">
              <p className="text-label font-bold"><span className="max-lg:hidden">Dekad </span>{dekadRange(meta.active_dekad, "en", { year: true })}</p>
              <p className="text-caption text-muted max-lg:hidden">Updated {dateTimeWib(meta.last_updated_utc)} WIB</p>
            </div>
          )}
        </header>
        {meta && regencies && counted && viewport ? (
          <>
            <PlantingMap regencies={regencies} counted={counted} shapes={shapes.data} meta={meta} front={front} visible={visible} selected={selected} highlight={highlight} viewport={viewport} onHighlight={setHighlight} onPick={pick} />
            {viewport !== "phone" && <Metrics regencies={counted} meta={meta} />}
          </>
        ) : !failed && <div className="h-40 animate-pulse-soft rounded-lg bg-card md:flex-1" />}
        {shapes.failed && <LoadFailed season="map" onRetry={shapes.reload} />}
      </div>

      <div className="flex min-h-0 flex-col max-lg:md:max-h-[calc(100dvh-108px)]">
        {failed ? <LoadFailed season={seasonLabel(meta?.active_season ?? "2026_27")} onRetry={reload} />
          : !ranked || !meta ? <RankingSkeleton />
          : current ? <RegencyPanel regency={current} meta={meta} onClose={close} />
          : (
            <Ranking
              regencies={ranked} matches={visible} counts={countByStatus(found)} query={query} statuses={statuses} normalLabel={seasonLabel(meta.normal_season)} returnTo={returnTo} area={area} leftOut={leftOut}
              onArea={(next) => void setArea(next)} onQuery={setQuery} onStatuses={setStatuses} onPick={pick} onFocusRow={focusRow}
            />
          )}
      </div>
    </div>
  );
}
