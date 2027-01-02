"use client";

import { BookOpen, Check, ChevronRight, Download, Layers, MoveHorizontal, SatelliteDish, type LucideIcon } from "lucide-react";
import type { FeatureCollection, MultiLineString } from "geojson";
import Image from "next/image";
import { useMemo, useState } from "react";
import { ReactCompareSlider, ReactCompareSliderImage } from "react-compare-slider";
import { useMethodology } from "@/components/methodology";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { cn } from "@/lib/cn";
import { useJson, useSiteData, type Snapshot } from "@/lib/data";
import type { Box } from "@/lib/geo";
import { dateTimeWib } from "@/lib/planting";

const UGM = [110.373, -7.765];
const PATH: [LucideIcon, string, string][] = [
  [SatelliteDish, "Antenna", "UGM, Yogyakarta"], [Download, "Raspberry Pi 5", "Records the LRPT pass"],
  [Layers, "SatDump", "Decodes to an image"], [Check, "Himawari-9 match", "Same minute, same grid"],
];

const mercator = (lat: number) => (Math.asinh(Math.tan((lat * Math.PI) / 180)) * 180) / Math.PI;

/** Coast of Java in the frame of the pictures, which cover `bounds` in Web Mercator. */
function Coast({ bounds: [west, south, east, north], marker }: { bounds: Box; marker: boolean }) {
  const { data } = useJson<FeatureCollection<MultiLineString>>("/data/java_coast.geojson");
  const top = mercator(north), height = top - mercator(south), width = east - west;
  const path = useMemo(
    () => data?.features.flatMap((item) => item.geometry.coordinates).map((ring) => `M${ring.map(([lon, lat]) => `${(lon - west).toFixed(3)} ${(top - mercator(lat)).toFixed(3)}`).join("L")}`).join(""),
    [data, west, top],
  );
  return (
    <svg aria-hidden viewBox={`0 0 ${width} ${height}`} className="pointer-events-none absolute inset-0 size-full">
      <path d={path ?? ""} fill="none" stroke="#ffd352" strokeWidth={1.25} vectorEffect="non-scaling-stroke" />
      {marker && <circle cx={UGM[0] - west} cy={top - mercator(UGM[1])} r={0.06} fill="#ff8b1a" />}
    </svg>
  );
}

function Swipe({ snapshot, bounds }: { snapshot: Snapshot; bounds: Box }) {
  return (
    <>
      <div className="absolute inset-x-0 top-1/2 -translate-y-1/2" style={{ aspectRatio: `${bounds[2] - bounds[0]} / ${mercator(bounds[3]) - mercator(bounds[1])}` }}>
        <ReactCompareSlider
          className="size-full"
          itemOne={<ReactCompareSliderImage src={snapshot.image_local_url} alt={`${snapshot.satellite_local} received at UGM`} style={{ objectFit: "contain" }} />}
          itemTwo={<ReactCompareSliderImage src={snapshot.image_reference_url} alt={`${snapshot.satellite_reference} of the same area and time`} style={{ objectFit: "contain" }} />}
          handle={
            <div className="grid h-full place-items-center">
              <span className="col-start-1 row-start-1 h-full w-[3px] bg-accent" />
              <span className="col-start-1 row-start-1 grid size-12 place-items-center rounded-full bg-accent text-ink"><Icon of={MoveHorizontal} size={20} /></span>
            </div>
          }
        />
        <Coast bounds={bounds} marker />
      </div>
      <p className="pointer-events-none absolute top-4 left-4 z-10 rounded-md bg-frame px-3 py-2 text-caption text-on-dark-muted"><b className="block text-label text-on-dark">{snapshot.satellite_local}</b>Received on our Raspberry Pi 5</p>
      <p className="pointer-events-none absolute top-4 right-4 z-10 rounded-md bg-frame px-3 py-2 text-right text-caption text-on-dark-muted"><b className="block text-label text-on-dark">{snapshot.satellite_reference}</b>AHI band 13, AWS open data</p>
    </>
  );
}

function SpecRow({ label, detail, value }: { label: string; detail: string; value?: string }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-line py-3 last:border-0">
      <div><p className="text-label font-bold">{label}</p><p className="text-caption text-muted">{detail}</p></div>
      {value && <p className="text-figure-md font-bold whitespace-nowrap">{value}</p>}
    </div>
  );
}

function Score({ label, value, detail, dark = false }: { label: string; value: number; detail: string; dark?: boolean }) {
  const muted = dark ? "text-on-dark-muted" : "text-muted";
  return (
    <div className={cn("rounded-lg p-4", dark ? "bg-frame text-on-dark" : "bg-card")}>
      <p className={cn("text-label", muted)}>{label}</p>
      <p className="mt-1 text-figure font-bold">{value.toFixed(2)}</p>
      <p className={cn("mt-1 text-caption", muted)}>{detail}</p>
    </div>
  );
}

const SCORES = { iou: ["Cloud mask IoU", "1 is a perfect overlap"], r: ["Pearson r", "1 is identical brightness"] } as const;
const PASS = [["Highest elevation", "Above the horizon"], ["Signal to noise", "Higher is cleaner"], ["Local latency", "Pass to image"]] as const;

export function ValidationPage() {
  const { meta } = useSiteData();
  const { data: snapshots, failed, reload } = useJson<Snapshot[]>("/data/crossval/snapshots.json");
  const open = useMethodology();
  const [chosen, setChosen] = useState(0);
  const snapshot = snapshots?.[chosen];
  const metrics = snapshot?.metrics;
  const time = (iso: string) => `${new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }).replace(" at", ",")} UTC`;

  return (
    <div className="grid min-h-0 flex-1 grid-rows-[auto] gap-4 rounded-xl bg-sheet p-4 md:max-lg:min-h-[calc(100dvh-76px)] lg:grid-cols-[minmax(0,1fr)_464px]">
      <div className="flex min-h-0 min-w-0 flex-col gap-3">
        <header className="flex items-end justify-between gap-6 lg:min-h-13">
          <div>
            <h1 className="text-page font-bold">Satellite validation</h1>
            <p className="text-label text-muted">{metrics ? `Our antenna at UGM and Himawari-9 agree on ${Math.round(100 * metrics.cloud_mask_iou)}% of the cloudy area.` : "Our antenna at UGM will check what Himawari-9 sees over Java."}</p>
          </div>
          {snapshot && <p className="shrink-0 text-right text-caption text-muted max-md:hidden"><b className="block text-label text-ink">{time(snapshot.capture_utc)}</b>{dateTimeWib(snapshot.capture_utc, { hour: "2-digit", minute: "2-digit" })} WIB, both frames</p>}
        </header>
        <div className="relative min-h-80 flex-1 overflow-hidden rounded-lg bg-map-dark text-on-dark md:min-h-[420px] lg:min-h-0">
          {snapshot && meta ? <Swipe key={snapshot.id} snapshot={snapshot} bounds={meta.image_bounds} /> : (
            <>
              {meta && <div className="absolute inset-0 opacity-25"><Coast bounds={meta.image_bounds} marker={false} /></div>}
              {(snapshots || failed) && (
                <div className="absolute inset-0 grid place-items-center p-6">
                  <div className="max-w-105 rounded-lg bg-frame p-6">
                    <Icon of={SatelliteDish} size={22} className="text-accent" />
                    <h2 className="mt-3 text-section font-bold">{failed ? "The captures did not load" : "No antenna capture yet"}</h2>
                    <p className="mt-1 text-label text-on-dark-muted">{failed ? "Your connection dropped or the file is being updated." : "We record Meteor-M2 passes over UGM when heavy rain is forecast, from January to February 2027. The first pair will appear here."}</p>
                    {failed && <Button variant="accent" onClick={reload} className="mt-4">Try again</Button>}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
        <ol aria-label="From the antenna to the match" className="grid shrink-0 grid-cols-1 gap-3 rounded-lg bg-card p-4 sm:grid-cols-2 xl:px-5 lg:h-23 lg:grid-cols-4 lg:items-center">
          {PATH.map(([icon, title, detail], position) => (
            <li key={title} className="flex items-center gap-3">
              <Icon of={icon} size={20} className="shrink-0" />
              <span className="min-w-0 flex-1 text-caption text-muted"><b className="block text-label text-ink">{title}</b>{detail}</span>
              {position < 3 && <Icon of={ChevronRight} size={16} className="shrink-0 text-muted max-lg:hidden" />}
            </li>
          ))}
        </ol>
      </div>

      <div className="flex min-h-0 flex-col gap-3">
        <h2 className="text-section font-bold">Captures</h2>
        <ul className="flex flex-col gap-2">
          {snapshots?.map((item, position) => (
            <li key={item.id}>
              <button type="button" aria-pressed={position === chosen} onClick={() => setChosen(position)} className={cn("flex w-full items-center gap-3 rounded-md border-[1.5px] p-2 text-left transition-colors", position === chosen ? "border-ink" : "border-transparent bg-card hover:bg-card-hover")}>
                <span className="relative h-14 w-21 shrink-0 overflow-hidden rounded-sm bg-map-dark"><Image src={item.image_local_url} alt="" fill unoptimized className="object-cover" /></span>
                <span className="text-caption text-muted"><b className="block text-label text-ink">{item.title}</b>{time(item.capture_utc)}, {item.satellite_local}</span>
              </button>
            </li>
          ))}
          <li className="flex items-center gap-3 rounded-md bg-card p-2">
            <span className="grid h-14 w-21 shrink-0 place-items-center rounded-sm bg-card-hover text-muted"><Icon of={SatelliteDish} size={20} /></span>
            <span className="text-caption text-muted"><b className="block text-label text-ink">Next capture</b>Waiting for heavy rain during a pass</span>
          </li>
        </ul>

        {metrics ? (
          <>
            <div className="grid grid-cols-2 gap-3">
              <Score dark label={SCORES.iou[0]} value={metrics.cloud_mask_iou} detail={SCORES.iou[1]} />
              <Score label={SCORES.r[0]} value={metrics.pearson_r} detail={SCORES.r[1]} />
            </div>
            <section className="flex-1 rounded-lg bg-card p-5">
              <h3 className="text-title font-bold">Pass over UGM</h3>
              {[`${metrics.max_elevation_deg.toFixed(1)}°`, `${metrics.snr_db.toFixed(1)} dB`, `${metrics.local_latency_min} min`].map((value, position) => <SpecRow key={PASS[position][0]} label={PASS[position][0]} detail={PASS[position][1]} value={value} />)}
            </section>
          </>
        ) : (
          <section className="flex-1 rounded-lg bg-card p-5">
            <h3 className="text-title font-bold">What each capture will show</h3>
            <p className="text-label text-muted">These numbers appear with the first capture.</p>
            <div className="mt-2">{[SCORES.iou, SCORES.r, ...PASS].map(([label, detail]) => <SpecRow key={label} label={label} detail={detail} />)}</div>
          </section>
        )}
        <Button onClick={() => open("data")} className="w-full"><Icon of={BookOpen} />See how this is measured</Button>
      </div>
    </div>
  );
}
