import type { FeatureCollection, Geometry, Position } from "geojson";

export type RegencyShapes = FeatureCollection<Geometry, { regency_id: string; name: string; province: string }>;
export type Box = [west: number, south: number, east: number, north: number];

/** Java with Madura, without the small islands far to the north. */
export const JAVA_BOX: Box = [105.1, -8.8, 114.65, -5.85];

/** Middle of each regency's bounding box, for tooltips opened from the list. */
export function centres(shapes: RegencyShapes): Map<string, [number, number]> {
  const result = new Map<string, [number, number]>();
  for (const { geometry, properties } of shapes.features) {
    const box: Box = [180, 90, -180, -90];
    const visit = (value: unknown): void => {
      if (!Array.isArray(value)) return;
      if (typeof value[0] === "number") {
        const [x, y] = value as Position;
        box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y);
      } else value.forEach(visit);
    };
    if ("coordinates" in geometry) visit(geometry.coordinates);
    result.set(properties.regency_id, [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]);
  }
  return result;
}

/** Corners of a picture in the order MapLibre wants: from top left, clockwise. */
export const corners = ([west, south, east, north]: Box) => [[west, north], [east, north], [east, south], [west, south]] as [[number, number], [number, number], [number, number], [number, number]];
