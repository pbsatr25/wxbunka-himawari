"use client";

import { useCallback, useEffect, useState } from "react";

/** Himawari band 13 drawn by NASA every 10 minutes; free, and open to browsers. */
const GIBS = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/Himawari_AHI_Band13_Clean_Infrared/default";
const GRID = "GoogleMapsCompatible_Level6";
const CHECK_MS = 5 * 60_000;
const STEP_MS = 10 * 60_000;
const MAX_STEPS = 6;
/** Tiles that cover Java, as zoom/row/column; the first is also the thumbnail. */
const JAVA_TILES = ["5/16/25", "6/32/50", "6/32/51", "6/32/52", "6/33/50", "6/33/51", "6/33/52"];

export const LIVE_MAX_ZOOM = 6;
export const liveTiles = (time: string) => [`${GIBS}/${time}/${GRID}/{z}/{y}/{x}.png`];
/** One tile that holds most of Java. */
export const liveThumbnail = (time: string) => `${GIBS}/${time}/${GRID}/${JAVA_TILES[0]}.png`;

/**
 * NASA's colours from 244 K down to 184 K, every 4 K. NASA publishes no scale for this
 * layer, so these are the median colours over our own B13 pixels in four scenes
 * (19 and 31 December 2026, 1 January 2027).
 */
export const LIVE_RAMP = ["#00bfd5", "#0086b9", "#004396", "#001a78", "#00644b", "#00ca18", "#4dff00", "#ccff00", "#ffaf00", "#ff3300", "#b30000", "#380000", "#4c4c4c", "#ccb1c4", "#e572c3"];

export interface LivePicture { time: string; minutesAgo: number }

const head = (time: string, tile: string) => fetch(`${GIBS}/${time}/${GRID}/${tile}.png`, { method: "HEAD", cache: "no-store" });

/**
 * Newest picture that is complete over Java. A new one takes some minutes to reach all of
 * NASA's servers, and until then part of its tiles are missing, so the search starts one
 * step back. Himawari also skips two pictures a day.
 */
async function newest(): Promise<LivePicture> {
  const response = await head("default", JAVA_TILES[0]);
  const last = Date.parse(response.headers.get("Layer-Time-Actual") ?? "");
  if (!response.ok || Number.isNaN(last)) throw new Error(`GIBS: ${response.status}`);
  for (let step = 1; step <= MAX_STEPS; step++) {
    const at = last - step * STEP_MS;
    const time = new Date(at).toISOString().replace(".000Z", "Z");
    const tiles = await Promise.all(JAVA_TILES.map((tile) => head(time, tile)));
    if (tiles.every((tile) => tile.ok)) return { time, minutesAgo: Math.max(0, Math.round((Date.now() - at) / 60_000)) };
  }
  throw new Error("GIBS: no complete picture in the last hour");
}

/** Time of the newest picture, checked again every five minutes. The last one stays when a check fails. */
export function useLivePicture() {
  const [picture, setPicture] = useState<LivePicture | null>(null);
  const [failed, setFailed] = useState(false);
  const check = useCallback(() => {
    newest().then((next) => { setPicture(next); setFailed(false); }, () => setFailed(true));
  }, []);
  useEffect(() => {
    check();
    const timer = setInterval(() => { if (!document.hidden) check(); }, CHECK_MS);
    return () => clearInterval(timer);
  }, [check]);
  return { picture, failed, check };
}
