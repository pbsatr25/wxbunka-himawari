import type { LonScale } from "@/components/map/java-map";
import { cn } from "@/lib/cn";
import type { RainFront } from "@/lib/data";
import { dekadShort } from "@/lib/planting";

const CLASSES = [
  { label: "Under 25 mm", colour: "bg-seq-1" },
  { label: "25 to 50", colour: "bg-seq-2" },
  { label: "50 mm or more, wet dekad", colour: "bg-frame" },
];
const classOf = (rain: number) => (rain >= 50 ? 2 : rain >= 25 ? 1 : 0);
const LEFT = 90;

/** Neighbouring strips of the same class, joined into one bar. */
function bars(front: RainFront, values: (number | null)[]) {
  const result: { west: number; east: number; kind: number }[] = [];
  values.forEach((value, index) => {
    if (value === null) return;
    const west = front.west_edges[index], east = west + front.step_deg, kind = classOf(value), last = result.at(-1);
    if (last && last.kind === kind && Math.abs(last.east - west) < 0.01) last.east = east;
    else result.push({ west, east, kind });
  });
  return result;
}

/** Rain by longitude (across, in line with the map) and dekad (down). */
export function RainFrontStrip({ front, scale, className }: { front: RainFront; scale: LonScale; className?: string }) {
  const dekads = Object.keys(front.rain_mm);
  const x = (lon: number) => (lon - scale.west) * scale.perDegree - LEFT;
  const ticks = Array.from({ length: 11 }, (_, index) => 105 + index).filter((lon) => (scale.perDegree < 60 ? lon % 2 === 0 : lon % 2 === 0 || scale.perDegree > 150) && x(lon) > 10);
  const reach = (dekad: string) => {
    const wet = front.rain_mm[dekad].filter((value) => value !== null && value >= 50).length;
    const all = front.rain_mm[dekad].filter((value) => value !== null).length;
    return `${dekadShort(dekad)}: ${Math.round((100 * wet) / all)}% of the island from west to east had 50 mm or more`;
  };
  return (
    <section aria-label="How far east the rain has reached" className={cn("h-37 bg-card pt-2 pr-4", className)}>
      <div className="flex justify-between pl-4 text-caption">
        <h3 className="text-label font-bold">How far east the rain has reached</h3>
        <ul className="flex items-center gap-4 text-muted">
          {CLASSES.map((item) => <li key={item.label} className="flex items-center gap-1.5"><span aria-hidden className={cn("size-3 rounded-[3px]", item.colour)} />{item.label}</li>)}
        </ul>
      </div>
      <p className="sr-only">{dekads.map(reach).join(". ")}.</p>
      <div aria-hidden className="mt-1.5 text-micro">
        {dekads.map((dekad, row) => (
          <div key={dekad} className="mb-px flex h-[13px] items-center">
            <span className={cn("shrink-0 pr-3 text-right leading-[13px]", row === dekads.length - 1 ? "font-bold" : "text-muted")} style={{ width: LEFT }}>{dekadShort(dekad)}</span>
            <div className="relative h-full flex-1 overflow-hidden">
              {bars(front, front.rain_mm[dekad]).map((bar) => (
                <span key={bar.west} className={cn("absolute inset-y-0 rounded-[3px]", CLASSES[bar.kind].colour)} style={{ left: x(bar.west), width: (bar.east - bar.west) * scale.perDegree - 1 }} />
              ))}
            </div>
          </div>
        ))}
        <div className="relative mt-0.5 h-4 overflow-hidden text-muted" style={{ marginLeft: LEFT }}>
          {ticks.map((lon) => <span key={lon} className="absolute -translate-x-1/2" style={{ left: x(lon) }}>{lon}°E</span>)}
        </div>
      </div>
    </section>
  );
}
