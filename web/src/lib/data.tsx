"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import type { Regency, Season } from "./planting";

export interface Meta {
  last_updated_utc: string;
  active_season: string;
  active_dekad: string;
  chirps_data_status: "preliminary" | "final";
  chirps_version: string;
  chirps_last_day: string;
  /** Rain is a mean over cropland only, or over the whole regency until the mask exists. */
  rain_basis: "cropland" | "regency";
  normal_season: string;
  wet_dekad_mm: number;
  climate_indices: { oni_latest: number; oni_regime: string; oni_month: string; dmi_latest: number; dmi_month: string; source: string };
  available_seasons: string[];
  season_regimes: Record<Season, string>;
  clouds: { image_url: string; time_utc: string; first_utc: string; scenes: number; min_fraction: number };
  image_bounds: [west: number, south: number, east: number, north: number];
}

export interface RainFront {
  step_deg: number;
  west_edges: number[];
  rain_mm: Record<string, (number | null)[]>;
}

export interface ReplayFrame {
  time_utc: string;
  b13?: string;
  swd?: string;
  coldest_k?: number;
  cold_area_km2?: number;
  regencies_under_core?: number;
}

export interface Replay {
  id: string;
  title: string;
  date_label: string;
  fact: string;
  source_url: string | null;
  marker: { lon: number; lat: number; title: string; detail: string } | null;
  thumbnail: string;
  peak_utc: string;
  frames: ReplayFrame[];
}

export interface Snapshot {
  id: string;
  title: string;
  capture_utc: string;
  satellite_local: string;
  satellite_reference: string;
  image_local_url: string;
  image_reference_url: string;
  metrics: { max_elevation_deg: number; snr_db: number; cloud_mask_iou: number; pearson_r: number; local_latency_min: number };
}

export async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return response.json() as Promise<T>;
}

/** One file, with a way to try again. */
export function useJson<T>(url: string) {
  const [data, setData] = useState<T | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(() => {
    setFailed(false);
    getJson<T>(url).then(setData, () => setFailed(true));
  }, [url]);
  useEffect(load, [load]);
  return { data, failed, reload: load };
}

interface SiteData {
  meta: Meta | null;
  regencies: Regency[] | null;
  front: RainFront | null;
  failed: boolean;
  reload: () => void;
}

const Context = createContext<SiteData | null>(null);

export function DataProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Omit<SiteData, "reload">>({ meta: null, regencies: null, front: null, failed: false });
  const reload = useCallback(async () => {
    setState((old) => ({ ...old, failed: false }));
    try {
      const meta = await getJson<Meta>("/data/meta.json");
      setState((old) => ({ ...old, meta }));
      const [regencies, front] = await Promise.all([
        getJson<Regency[]>(`/data/seasons/regencies_${meta.active_season}.json`),
        getJson<RainFront>(`/data/seasons/summary_${meta.active_season}.json`),
      ]);
      setState({ meta, regencies, front, failed: false });
    } catch {
      setState((old) => ({ ...old, failed: true }));
    }
  }, []);
  useEffect(() => void reload(), [reload]);
  return <Context value={{ ...state, reload }}>{children}</Context>;
}

export function useSiteData(): SiteData {
  const value = useContext(Context);
  if (!value) throw new Error("useSiteData needs a DataProvider");
  return value;
}
