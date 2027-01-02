"use client";

import type { CanvasSource, Map as MapLibre } from "maplibre-gl";
import Image from "next/image";
import { useCallback, useEffect, useRef, useState } from "react";
import { Layer, Marker, Source, type SourceProps } from "react-map-gl/maplibre";
import { JavaMap } from "@/components/map/java-map";
import { ageText, LiveBar } from "@/components/replay/live-bar";
import { TimeSlider, utcTime } from "@/components/replay/time-slider";
import { Button } from "@/components/ui/button";
import { SwitchField } from "@/components/ui/switch";
import { cn } from "@/lib/cn";
import { useJson, useSiteData, type Replay, type ReplayFrame } from "@/lib/data";
import { corners, type Box } from "@/lib/geo";
import { LIVE_MAX_ZOOM, LIVE_RAMP, liveThumbnail, liveTiles, useLivePicture } from "@/lib/live";
import { dateTimeWib } from "@/lib/planting";
import { useViewport } from "@/lib/use-viewport";

const CITIES: [string, number, number][] = [["Jakarta", 106.83, -6.2], ["Bandung", 107.61, -6.91], ["Semarang", 110.42, -6.99], ["Yogyakarta", 110.37, -7.8], ["Surabaya", 112.74, -7.26]];
const RAMP: [string, string][] = [["240 K", "bg-ir-240"], ["224", "bg-ir-224"], ["216", "bg-ir-216"], ["208", "bg-ir-208"], ["under 205", "bg-ir-205"]];
const PADDING = {
  phone: { top: 12, bottom: 12, left: 8, right: 8 },
  tablet: { top: 72, bottom: 190, left: 24, right: 24 },
  desktop: { top: 84, bottom: 150, left: 360, right: 64 },
};
const FRAME_MS = 400;
const LAYERS = ["b13", "swd"] as const;

/** Decoded pictures, kept so that playing back does not flicker. */
const pictures = new Map<string, Promise<HTMLImageElement>>();
function picture(url: string) {
  let entry = pictures.get(url);
  if (!entry) {
    const image = new window.Image();
    image.src = url;
    entry = image.decode().then(() => image);
    entry.catch(() => pictures.delete(url));
    pictures.set(url, entry);
  }
  return entry;
}

const canvasFor = (width: number, height: number) => Object.assign(document.createElement("canvas"), { width, height });

// react-map-gl passes any source on to MapLibre, but its types leave out canvas sources.
const canvasSource = (canvas: HTMLCanvasElement, bounds: Box) => ({ type: "canvas", canvas, animate: false, coordinates: corners(bounds) }) as unknown as SourceProps;

export function ReplayPage() {
  const { meta } = useSiteData();
  const { data: replays, failed, reload } = useJson<Replay[]>("/data/events/index.json");
  const viewport = useViewport();
  const { picture: newest, failed: liveFailed, check } = useLivePicture();
  const [chosen, setChosen] = useState<number | "live">("live");
  const live = chosen === "live";
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [shown, setShown] = useState({ b13: true, swd: true });
  const [map, setMap] = useState<MapLibre | null>(null);
  const [canvases, setCanvases] = useState<Record<(typeof LAYERS)[number], HTMLCanvasElement> | null>(null);
  const replay = live ? undefined : replays?.[chosen];
  const frames = replay?.frames;
  const frame = frames?.[index];

  useEffect(() => setCanvases({ b13: canvasFor(550, 225), swd: canvasFor(1100, 450) }), []);
  useEffect(() => { if (frames && !matchMedia("(prefers-reduced-motion: reduce)").matches) setPlaying(true); }, [frames]);

  /** Next frame that exists, from the start again after the last one. */
  const after = useCallback((from: number) => {
    if (!frames) return 0;
    for (let step = 1; step <= frames.length; step++) {
      const next = (from + step) % frames.length;
      if (frames[next].b13) return next;
    }
    return from;
  }, [frames]);

  // Wait for the picture, then for the rest of the interval, so a slow network slows the replay down.
  useEffect(() => {
    if (!playing || !frames) return;
    const next = after(index);
    let current = true;
    const wait = new Promise((resolve) => setTimeout(resolve, next < index ? 3 * FRAME_MS : FRAME_MS));
    void Promise.allSettled([wait, ...LAYERS.map((layer) => picture(frames[next][layer]!))]).then(() => current && setIndex(next));
    return () => { current = false; };
  }, [playing, frames, index, after]);

  const draw = useCallback(async (current: ReplayFrame) => {
    if (!map || !canvases) return;
    const images = current.b13 ? await Promise.all(LAYERS.map((layer) => picture(current[layer]!))) : [];
    return () => LAYERS.forEach((layer, position) => {
      const canvas = canvases[layer], context = canvas.getContext("2d")!;
      context.clearRect(0, 0, canvas.width, canvas.height);
      if (images[position]) context.drawImage(images[position], 0, 0, canvas.width, canvas.height);
      const source = map.getSource<CanvasSource>(layer);
      source?.play(); // uploads the canvas once, then stops
      source?.pause();
      map.triggerRepaint();
    });
  }, [map, canvases]);

  useEffect(() => {
    if (!frame || !frames) return;
    let current = true;
    draw(frame).then((paint) => { if (current) paint?.(); }, () => {});
    for (let step = 1, next = index; step <= 3; step++) {
      next = after(next);
      LAYERS.forEach((layer) => void picture(frames[next][layer]!).catch(() => {}));
    }
    return () => { current = false; };
  }, [frame, frames, index, after, draw]);

  const choose = (position: number | "live") => { setChosen(position); setIndex(0); };
  const stats: [string, string][] = frame?.b13
    ? [["Coldest cloud top", `${Math.round(frame.coldest_k!)} K`], ["Cloud below 220 K", `${frame.cold_area_km2!.toLocaleString("en-GB")} km²`], ["Regencies under the core", String(frame.regencies_under_core)]]
    : [["Coldest cloud top", "No frame"], ["Cloud below 220 K", "No frame"], ["Regencies under the core", "No frame"]];

  return (
    <div className="relative flex min-h-0 flex-1 flex-col gap-3 overflow-hidden rounded-xl bg-map-dark text-on-dark max-md:p-3 md:h-[calc(100dvh-76px)] md:min-h-[640px]">
      <div className="relative max-md:-order-1 max-md:h-52 max-md:shrink-0 max-md:overflow-hidden max-md:rounded-lg md:absolute md:inset-0">
        {viewport && meta && canvases && (
          <JavaMap key={viewport} dark label="Map of Java with cloud tops from Himawari" padding={PADDING[viewport]} controls={viewport === "phone" ? undefined : "top-4 right-4"} touchScroll={viewport === "phone"} onReady={setMap}>
            <Source id="land" type="geojson" data="/data/java_regencies.geojson">
              <Layer id="land-fill" type="fill" paint={{ "fill-color": "#2e2b2c" }} />
            </Source>
            {live && newest && (
              <Source id="live" type="raster" tiles={liveTiles(newest.time)} tileSize={256} maxzoom={LIVE_MAX_ZOOM}>
                <Layer id="live" type="raster" beforeId="b13" paint={{ "raster-opacity": 0.9 }} />
              </Source>
            )}
            {LAYERS.map((layer) => (
              <Source key={layer} id={layer} {...canvasSource(canvases[layer], meta.image_bounds)}>
                <Layer id={layer} type="raster" layout={{ visibility: shown[layer] ? "visible" : "none" }} paint={{ "raster-fade-duration": 0, "raster-opacity": live ? 0 : layer === "b13" ? 0.9 : 1 }} />
              </Source>
            ))}
            <Source id="borders" type="geojson" data="/data/java_regencies.geojson">
              <Layer id="borders" type="line" paint={{ "line-color": "#767676", "line-width": 0.5, "line-opacity": 0.6 }} />
            </Source>
            <Source id="coast" type="geojson" data="/data/java_coast.geojson">
              <Layer id="coast" type="line" layout={{ "line-join": "round" }} paint={{ "line-color": "#131313", "line-width": 1.5 }} />
            </Source>
            {CITIES.map(([name, lon, lat]) => (
              <Marker key={name} longitude={lon} latitude={lat} anchor="left" offset={[-3, 0]} style={{ pointerEvents: "none" }}>
                <span className="flex items-center gap-1.5 text-micro font-bold [text-shadow:0_0_4px_#131313,0_0_2px_#131313] md:text-caption"><span className="size-1.5 rounded-full bg-on-dark ring-1 ring-frame" />{name}</span>
              </Marker>
            ))}
            {replay?.marker && (
              <Marker longitude={replay.marker.lon} latitude={replay.marker.lat} anchor="bottom">
                <span className="flex flex-col items-center">
                  <span className="mb-1.5 rounded-md bg-frame p-3 text-caption"><b className="block text-label">{replay.marker.title}</b><span className="text-on-dark-muted">{replay.marker.detail}</span></span>
                  <span className="size-3 rounded-full border-2 border-frame bg-accent" />
                </span>
              </Marker>
            )}
          </JavaMap>
        )}
      </div>

      <section aria-labelledby="replay-title" className="flex flex-col gap-3 rounded-lg bg-frame p-4 max-md:order-2 md:absolute md:top-4 md:left-4 md:w-80">
        <div>
          <h1 id="replay-title" className="text-page font-bold">Extreme rain replay</h1>
          <p className="text-caption text-on-dark-muted">Himawari infrared, now and in past storms</p>
        </div>
        {failed && <div role="alert" className="flex flex-col items-start gap-2 text-label"><p>The replay did not load. Your connection may have dropped.</p><Button variant="accent" onClick={reload}>Try again</Button></div>}
        {replays?.length === 0 && <p className="text-label text-on-dark-muted">No event has its satellite frames yet.</p>}
        <ul className="-mx-2 flex flex-col gap-2">
          <EventButton
            on={live} onClick={() => choose("live")} thumbnail={newest && liveThumbnail(newest.time)} title="Newest picture"
            date={newest ? `${dateTimeWib(newest.time)} WIB` : liveFailed ? "Did not load" : "Loading"} fact={newest ? ageText(newest.minutesAgo) : ""}
          />
          {replays?.map((item, position) => (
            <EventButton key={item.id} on={position === chosen} onClick={() => choose(position)} thumbnail={item.thumbnail} title={item.title} date={item.date_label} fact={item.fact} />
          ))}
        </ul>
        {frame && (
          <div className="max-lg:md:hidden">
            <h2 className="text-label font-bold">In this frame</h2>
            <dl className="mt-1 flex flex-col">
              {stats.map(([label, value]) => <div key={label} className="flex justify-between py-1 text-label"><dt className="text-on-dark-muted">{label}</dt><dd className="font-bold">{value}</dd></div>)}
            </dl>
          </div>
        )}
      </section>

      {!live && (
        <div className="flex gap-4 rounded-md bg-frame px-3 max-md:order-1 max-md:justify-between md:absolute md:top-4 md:right-[68px]">
          <SwitchField dark label="B13 infrared" checked={shown.b13} onChange={(b13) => setShown((old) => ({ ...old, b13 }))} />
          <SwitchField dark label="SWD under 2 K" checked={shown.swd} onChange={(swd) => setShown((old) => ({ ...old, swd }))} />
        </div>
      )}

      <div className="rounded-md bg-frame p-3 text-caption max-md:order-1 md:absolute md:right-4 md:bottom-[184px] lg:bottom-[140px]">
        <p className="font-bold">Cloud top temperature, B13</p>
        {live ? (
          <>
            <div aria-hidden className="mt-2 flex w-55 overflow-hidden rounded-[3px] max-md:w-full">{LIVE_RAMP.map((colour) => <span key={colour} className="h-2 flex-1" style={{ background: colour }} />)}</div>
            <p className="mt-1 flex justify-between text-micro text-on-dark-muted"><span>244 K</span><span>224</span><span>204</span><span>184 K</span></p>
            <p className="mt-1 text-micro text-on-dark-muted">Grey is warmer cloud, sea or land</p>
          </>
        ) : (
          <>
            <div className="mt-2 flex gap-0 text-micro text-on-dark-muted">
              {RAMP.map(([label, colour], position) => (
                <span key={label} className="w-11 max-md:flex-1"><span className={cn("mb-1 block h-2", colour, position === 0 && "rounded-l-[3px]", position === 4 && "rounded-r-[3px]")} /><span className="whitespace-nowrap">{label}</span></span>
              ))}
            </div>
            <p className="mt-2 flex items-center gap-2 text-micro text-on-dark-muted"><span aria-hidden className="h-0.5 w-4 bg-on-dark" />SWD under 2 K: raining core, not cirrus</p>
          </>
        )}
      </div>

      {frame && frames && !frame.b13 && (
        <div role="status" className="animate-fade-in rounded-md bg-frame p-4 shadow-floating max-md:-order-1 md:absolute md:bottom-[200px] md:left-1/2 md:w-80 md:-translate-x-1/2 lg:bottom-[150px]">
          <p className="text-label font-bold">No frame for {utcTime(frame.time_utc)} UTC</p>
          <p className="text-caption text-on-dark-muted">Himawari did not publish this one. Playback skips to {utcTime(frames[after(index)].time_utc)}.</p>
          <Button variant="raised" className="mt-3" onClick={() => setIndex(after(index))}>Go to {utcTime(frames[after(index)].time_utc)}</Button>
        </div>
      )}
      {live && <LiveBar picture={newest} failed={liveFailed} onCheck={check} className="md:absolute md:right-4 md:bottom-4 md:left-4 lg:left-88" />}
      {frames && <TimeSlider frames={frames} index={index} playing={playing} onSeek={setIndex} onPlay={setPlaying} className="md:absolute md:right-4 md:bottom-4 md:left-4 lg:left-88" />}
    </div>
  );
}

function EventButton({ on, onClick, thumbnail, title, date, fact }: { on: boolean; onClick: () => void; thumbnail: string | null; title: string; date: string; fact: string }) {
  return (
    <li>
      <button
        type="button"
        aria-pressed={on}
        onClick={onClick}
        className={cn("flex w-full items-center gap-3 rounded-md border-[1.5px] p-2 text-left transition-colors", on ? "border-accent bg-frame-hover" : "border-transparent bg-frame-raised hover:bg-frame-hover")}
      >
        <span className="relative h-14 w-21 shrink-0 overflow-hidden rounded-sm bg-map-dark">{thumbnail && <Image src={thumbnail} alt="" fill unoptimized className="object-cover" />}</span>
        <span className="min-w-0 text-caption">
          <b className={cn("block text-label", on && "text-accent")}>{title}</b>
          <span className="block text-on-dark-muted">{date}</span>
          <span className="block">{fact}</span>
        </span>
      </button>
    </li>
  );
}
