"use client";

import { Layers } from "lucide-react";
import type { ExpressionSpecification } from "maplibre-gl";
import { Popover } from "radix-ui";
import { useEffect, useMemo, useState } from "react";
import { Layer, Marker, Popup, Source } from "react-map-gl/maplibre";
import { JavaMap, type LonScale } from "@/components/map/java-map";
import { RainFrontStrip } from "@/components/planting/rain-front";
import { STATUS_STYLE, statusLabel } from "@/components/status";
import { IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Segmented } from "@/components/ui/segmented";
import { SwitchField } from "@/components/ui/switch";
import { cn } from "@/lib/cn";
import type { Meta, RainFront } from "@/lib/data";
import { corners, type RegencyShapes } from "@/lib/geo";
import { countByStatus, dateTimeWib, DELAY_CLASSES, delayClass, delayText, displayName, FARM_MIN_KM2, RAIN_CLASSES, rainClass, signed, STATUS_LABEL, STATUS_ORDER, type LayerId, type Regency } from "@/lib/planting";
import { useLayer } from "@/lib/url-state";
import type { Viewport } from "@/lib/use-viewport";

const LAYERS: { value: LayerId; label: string }[] = [
  { value: "status", label: "Status" },
  { value: "onset", label: "Onset delay" },
  { value: "rain", label: "Rain deficit" },
];
const SEQUENCE = ["#fff0c7", "#ffd352", "#ff8b1a", "#c25a00", "#6b2e00"];
const NO_DATA = "#d4d4d4";
const CLOUD_RAMP = ["bg-ir-240", "bg-ir-224", "bg-ir-216", "bg-ir-208", "bg-ir-205"];
const PROVINCES: [string, number, number][] = [
  ["Banten", 105.55, -7.1], ["West Java", 107.35, -7.95], ["Central Java", 109.95, -6.3], ["DI Yogyakarta", 110.35, -8.35], ["East Java", 112.55, -8.6],
];
const PADDING = {
  phone: { top: 12, bottom: 12, left: 10, right: 10 },
  tablet: { top: 64, bottom: 44, left: 24, right: 24 },
  desktop: { top: 60, bottom: 150, left: 96, right: 20 },
};

const colourOf = (regency: Regency, layer: LayerId): string => {
  if (layer === "status") return STATUS_STYLE[regency.planting_status ?? "none"].colour;
  const index = layer === "onset" ? delayClass(regency.onset_delay_dekads) : rainClass(regency.rainfall_anomaly_pct);
  return index === null ? NO_DATA : SEQUENCE[index];
};

/** Orange with pale diagonal lines, so a false start is not told apart from a delay by hue alone. */
function hatch(): ImageData {
  const size = 12, canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const context = canvas.getContext("2d")!;
  context.fillStyle = "#ea580c";
  context.fillRect(0, 0, size, size);
  context.strokeStyle = "#ffedd5";
  context.lineWidth = 2;
  for (const offset of [-size, 0, size]) {
    context.beginPath();
    context.moveTo(offset - 2, size + 2);
    context.lineTo(offset + size + 2, -2);
    context.stroke();
  }
  return context.getImageData(0, 0, size, size);
}

interface LegendItem { label: string; short: string; swatch: string; count?: number }

function legendItems(regencies: Regency[], layer: LayerId): LegendItem[] {
  if (layer === "status") {
    const counts = countByStatus(regencies);
    const items = STATUS_ORDER.map((status) => ({ label: STATUS_LABEL[status].full, short: STATUS_LABEL[status].short, swatch: STATUS_STYLE[status].colour, count: counts[status] }));
    const none = regencies.filter((item) => !item.planting_status).length;
    return none ? [...items, { label: "Too little cropland", short: "Too little cropland", swatch: NO_DATA, count: none }] : items;
  }
  const classes = layer === "onset" ? DELAY_CLASSES : RAIN_CLASSES;
  const items: LegendItem[] = classes.map((label, index) => ({ label, short: label, swatch: SEQUENCE[index] }));
  const unknown = layer === "onset" && regencies.some((item) => item.onset_delay_dekads === null);
  return unknown ? [...items, { label: "Unknown", short: "Unknown", swatch: NO_DATA }] : items;
}

function CloudLegend({ meta, className }: { meta: Meta; className?: string }) {
  return (
    <div className={cn("text-caption", className)}>
      <p className="font-bold">Cloud top, B13</p>
      <div className="mt-1.5 flex" aria-hidden>{CLOUD_RAMP.map((colour, index) => <span key={colour} className={cn("h-2 w-7", colour, index === 0 && "rounded-l-[3px]", index === 4 && "rounded-r-[3px]")} />)}</div>
      <p className="mt-1 flex w-35 justify-between text-micro text-muted"><span>240 K</span><span>under 205 K</span></p>
      <p className="mt-1 text-micro text-muted">{dateTimeWib(meta.clouds.time_utc)} WIB</p>
    </div>
  );
}

/** Regency under the pointer, or the one in focus in the list. */
export interface Highlight { id: string; at: [lng: number, lat: number] }

export function PlantingMap({ regencies, counted, shapes, meta, front, visible, selected, highlight, viewport, onHighlight, onPick }: {
  regencies: Regency[];
  /** The regencies that get a colour and a place in the legend; the others stay grey. */
  counted: Regency[];
  shapes: RegencyShapes | null;
  meta: Meta;
  front: RainFront | null;
  /** Regencies that pass the filters; the others fade. */
  visible: Set<string>;
  selected: string | null;
  highlight: Highlight | null;
  viewport: Viewport;
  onHighlight: (highlight: Highlight | null) => void;
  onPick: (id: string) => void;
}) {
  const [layer, setLayer] = useLayer();
  const [clouds, setClouds] = useState(false);
  const [scale, setScale] = useState<LonScale | null>(null);
  const [hatchReady, setHatchReady] = useState(false);
  const byId = useMemo(() => new Map(regencies.map((item) => [item.regency_id, item])), [regencies]);

  const fill = useMemo(
    () => ["match", ["get", "regency_id"], ...counted.flatMap((item) => [item.regency_id, colourOf(item, layer)]), NO_DATA] as unknown as ExpressionSpecification,
    [counted, layer],
  );
  const opacity = useMemo(
    () => (visible.size === counted.length || !visible.size ? 1 : ["case", ["in", ["get", "regency_id"], ["literal", [...visible]]], 1, 0.18]) as number | ExpressionSpecification,
    [visible, counted.length],
  );
  const falseStart = useMemo(
    () => ["in", ["get", "regency_id"], ["literal", layer === "status" ? counted.filter((item) => item.planting_status === "false_start").map((item) => item.regency_id) : []]] as ExpressionSpecification,
    [counted, layer],
  );
  const legend = legendItems(counted, layer);
  const greyed = regencies.length - counted.length;
  if (greyed) legend.push({ label: `Under ${FARM_MIN_KM2} km² of cropland`, short: `Under ${FARM_MIN_KM2} km² of cropland`, swatch: NO_DATA, count: layer === "status" ? greyed : undefined });
  const hovered = highlight && byId.get(highlight.id);
  const hoveredCounts = hovered && counted.includes(hovered);

  const tabs = <Segmented label="Map layer" value={layer} options={LAYERS} onChange={(value) => void setLayer(value)} className="max-md:bg-card" />;

  useEffect(() => { if (viewport === "phone") setClouds(false); }, [viewport]);

  return (
    <div className="flex min-h-0 flex-col gap-3 lg:flex-1">
      {viewport === "phone" && tabs}
      <div className="relative h-40 shrink-0 overflow-hidden rounded-lg bg-card sm:h-56 md:h-85 lg:h-auto lg:min-h-0 lg:flex-1">
        {shapes ? (
          <JavaMap
            key={viewport}
            label={`Map of Java by regency, layer: ${LAYERS.find((item) => item.value === layer)!.label}. The list beside it holds the same regencies.`}
            padding={PADDING[viewport]}
            controls={viewport === "desktop" ? "top-4 right-4" : undefined}
            touchScroll={viewport === "phone"}
            onScale={setScale}
            onReady={(map) => { if (!map.hasImage("hatch")) map.addImage("hatch", hatch(), { pixelRatio: 2 }); setHatchReady(true); }}
            onHover={(event) => {
              const id = event?.features?.[0]?.properties.regency_id;
              onHighlight(event && id ? { id: String(id), at: [event.lngLat.lng, event.lngLat.lat] } : null);
            }}
            onPick={onPick}
          >
            <Source id="regencies" type="geojson" data={shapes}>
              <Layer id="regency-fill" type="fill" paint={{ "fill-color": fill, "fill-opacity": opacity, "fill-color-transition": { duration: 200 } }} />
              {hatchReady && <Layer id="regency-hatch" type="fill" beforeId="regency-line" filter={falseStart} paint={{ "fill-pattern": "hatch", "fill-opacity": opacity }} />}
              <Layer id="regency-line" type="line" paint={{ "line-color": "#fefefe", "line-width": viewport === "phone" ? 0.4 : 0.8 }} />
            </Source>
            {clouds && (
              <Source id="clouds" type="image" url={meta.clouds.image_url} coordinates={corners(meta.image_bounds)}>
                <Layer id="clouds" type="raster" paint={{ "raster-opacity": 0.85, "raster-fade-duration": 0 }} />
              </Source>
            )}
            <Source id="outline" type="geojson" data={shapes}>
              <Layer id="hover-line" type="line" filter={["==", ["get", "regency_id"], highlight?.id ?? ""]} paint={{ "line-color": "#131313", "line-width": 1.5 }} />
              <Layer id="selected-line" type="line" filter={["==", ["get", "regency_id"], selected ?? ""]} layout={{ "line-join": "round" }} paint={{ "line-color": "#131313", "line-width": 2.5 }} />
            </Source>
            {viewport === "desktop" && PROVINCES.map(([name, lon, lat]) => <Marker key={name} longitude={lon} latitude={lat} style={{ pointerEvents: "none" }}><span className="text-micro text-muted">{name}</span></Marker>)}
            {highlight && hovered && viewport !== "phone" && (
              <Popup longitude={highlight.at[0]} latitude={highlight.at[1]} closeButton={false} closeOnClick={false} offset={14} maxWidth="none" style={{ pointerEvents: "none" }}>
                <div className="rounded-md bg-frame p-3 text-left text-on-dark shadow-floating">
                  <p className="text-label font-bold">{displayName(hovered)}</p>
                  <p className="text-caption text-accent">{hoveredCounts ? statusLabel(hovered.planting_status) : "Not a farming area"}</p>
                  {!hoveredCounts && <p className="text-caption text-on-dark-muted">{hovered.cropland_area_km2} km² of cropland</p>}
                  {hoveredCounts && hovered.planting_status && (
                    <p className="text-caption text-on-dark-muted">Rain {signed(hovered.rainfall_anomaly_pct ?? 0, 1)}%, {hovered.onset_delay_dekads === null ? "onset date unknown" : `onset ${delayText(hovered.onset_delay_dekads).toLowerCase()}`}</p>
                  )}
                </div>
              </Popup>
            )}
          </JavaMap>
        ) : <div className="absolute inset-0 animate-pulse-soft bg-card-hover" />}

        {viewport !== "phone" && (
          <div className="absolute top-3 left-3 z-10 flex gap-3 lg:top-4 lg:left-4">
            {tabs}
            {viewport === "desktop" && <SwitchField label="Himawari-9 clouds" checked={clouds} onChange={setClouds} className="rounded-md bg-sheet px-3" />}
          </div>
        )}
        {viewport === "tablet" && (
          <Popover.Root>
            <Popover.Trigger asChild><IconButton label="Map layers" className="absolute top-3 right-3 z-10 bg-sheet hover:bg-card-hover"><Icon of={Layers} /></IconButton></Popover.Trigger>
            <Popover.Portal>
              <Popover.Content align="end" sideOffset={8} className="animate-fade-in z-50 rounded-md bg-sheet p-3 shadow-floating">
                <SwitchField label="Himawari-9 clouds" checked={clouds} onChange={setClouds} />
                {clouds && <CloudLegend meta={meta} className="mt-2" />}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
        )}

        {viewport === "desktop" && (
          <ul className="pointer-events-none absolute bottom-[166px] left-4 z-10 flex flex-col gap-1 text-caption">
            {legend.map((item) => <LegendRow key={item.label} item={item} hatched={layer === "status" && item.label === STATUS_LABEL.false_start.full} text={item.label} />)}
          </ul>
        )}
        {viewport === "tablet" && (
          <ul className="pointer-events-none absolute inset-x-4 bottom-3 z-10 flex flex-wrap gap-x-4 gap-y-1 text-caption">
            {legend.map((item) => <LegendRow key={item.label} item={{ ...item, count: undefined }} hatched={layer === "status" && item.short === STATUS_LABEL.false_start.short} text={item.short} />)}
          </ul>
        )}
        {viewport === "desktop" && clouds && <CloudLegend meta={meta} className="pointer-events-none absolute right-4 bottom-[166px] z-10 rounded-md bg-sheet/90 p-3" />}
        {viewport === "desktop" && front && scale && <RainFrontStrip front={front} scale={scale} className="absolute inset-x-0 bottom-0 z-10" />}
      </div>
      {viewport === "phone" && layer !== "status" && (
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-caption">{legend.map((item) => <LegendRow key={item.label} item={item} text={item.label} />)}</ul>
      )}
    </div>
  );
}

function LegendRow({ item, text, hatched = false }: { item: LegendItem; text: string; hatched?: boolean }) {
  const background = hatched ? `repeating-linear-gradient(135deg, ${item.swatch} 0 2.5px, #ffedd5 2.5px 4px)` : item.swatch;
  return (
    <li className="flex items-center gap-2">
      <span aria-hidden className="size-3 shrink-0 rounded-[3px]" style={{ background }} />
      {text}
      {item.count !== undefined && <b>{item.count}</b>}
    </li>
  );
}
