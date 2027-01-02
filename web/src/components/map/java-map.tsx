"use client";

import { setWorkerUrl, type Map as MapLibre } from "maplibre-gl";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { Layer, Map, Source, type MapLayerMouseEvent, type MapRef } from "react-map-gl/maplibre";
import { MapControls } from "@/components/map/map-controls";
import { JAVA_BOX } from "@/lib/geo";

// The bundler cannot find the worker by itself; `npm run worker` copies it to public/.
setWorkerUrl("/maplibre-gl-worker.mjs");

export interface Padding { top: number; bottom: number; left: number; right: number }

/** Longitude to pixels; the rain front strip uses it to stay in line with the map. */
export interface LonScale { west: number; perDegree: number }

const styleFor = (background: string) => ({ version: 8 as const, sources: {}, layers: [{ id: "background", type: "background" as const, paint: { "background-color": background } }] });
const LIGHT = styleFor("#f5f5f5");
const DARK = styleFor("#1f1f1f");

/** Java without outside map tiles: our own boundaries on a plain background. */
export function JavaMap({ dark = false, padding, controls, onScale, onReady, onHover, onPick, label, touchScroll = false, children }: {
  dark?: boolean;
  padding: Padding;
  controls?: string;
  onScale?: (scale: LonScale) => void;
  onReady?: (map: MapLibre) => void;
  onHover?: (event: MapLayerMouseEvent | null) => void;
  onPick?: (id: string) => void;
  label: string;
  /** One finger scrolls the page; two fingers move the map. */
  touchScroll?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<MapRef>(null);
  const moved = useRef(false);
  const [pointing, setPointing] = useState(false);

  const scale = useCallback(() => {
    const bounds = ref.current?.getMap().getBounds();
    const width = ref.current?.getContainer().clientWidth;
    if (bounds && width) onScale?.({ west: bounds.getWest(), perDegree: width / (bounds.getEast() - bounds.getWest()) });
  }, [onScale]);

  const fit = (animate: boolean) => {
    moved.current = false;
    ref.current?.fitBounds(JAVA_BOX, { padding, duration: animate && !matchMedia("(prefers-reduced-motion: reduce)").matches ? 400 : 0 });
  };

  return (
    <div role="region" aria-label={label} className="absolute inset-0">
      <Map
        ref={ref}
        initialViewState={{ bounds: JAVA_BOX, fitBoundsOptions: { padding } }}
        mapStyle={dark ? DARK : LIGHT}
        minZoom={4}
        maxZoom={11}
        maxBounds={[97, -14, 123, 0]}
        dragRotate={false}
        pitchWithRotate={false}
        touchPitch={false}
        cooperativeGestures={touchScroll}
        attributionControl={false}
        interactiveLayerIds={onPick ? ["regency-fill"] : undefined}
        cursor={pointing ? "pointer" : "grab"}
        onLoad={(event) => { onReady?.(event.target); scale(); }}
        onMove={scale}
        onDragStart={() => { moved.current = true; }}
        onResize={() => { if (!moved.current) fit(false); scale(); }}
        onMouseMove={(event) => { setPointing(Boolean(event.features?.length)); onHover?.(event); }}
        onMouseLeave={() => { setPointing(false); onHover?.(null); }}
        onClick={(event) => { const id = event.features?.[0]?.properties.regency_id; if (id) onPick?.(String(id)); }}
      >
        <Source id="neighbour" type="geojson" data="/neighbour_land.geojson">
          <Layer id="neighbour-fill" type="fill" paint={{ "fill-color": dark ? "#262424" : "#dcdcdc" }} />
        </Source>
        {children}
      </Map>
      {controls && (
        <MapControls
          dark={dark}
          className={controls}
          onZoom={(step) => { moved.current = true; ref.current?.getMap().zoomTo(ref.current.getZoom() + step, { duration: 200 }); }}
          onReset={() => fit(true)}
        />
      )}
    </div>
  );
}
