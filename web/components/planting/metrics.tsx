import type { ReactNode } from "react";
import { STATUS_STYLE } from "@/components/status";
import { cn } from "@/lib/cn";
import type { Meta } from "@/lib/data";
import { countByStatus, seasonLabel, signed, STATUS_ORDER, type Regency } from "@/lib/planting";

const mean = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / (values.length || 1);

function Card({ label, figure, unit, caption, dark = false, children }: { label: string; figure: string; unit?: string; caption: string; dark?: boolean; children: ReactNode }) {
  const muted = dark ? "text-on-dark-muted" : "text-muted";
  return (
    <div className={cn("@container relative h-29 rounded-lg p-4", dark ? "bg-frame text-on-dark" : "bg-card")}>
      <p className={cn("text-label", muted)}>{label}</p>
      <p className="mt-1 text-figure font-bold">{figure}{unit && <span className={cn("ml-1.5 text-label font-medium tracking-normal", muted)}>{unit}</span>}</p>
      <p className={cn("mt-1 text-caption", muted)}>{caption}</p>
      <div aria-hidden className="absolute right-4 bottom-[26px] flex h-11 w-20 items-end gap-1 @max-[190px]:bottom-11 @max-[190px]:h-8 @max-[190px]:w-17 @max-[190px]:gap-0.5">{children}</div>
    </div>
  );
}

export function Metrics({ regencies, meta }: { regencies: Regency[]; meta: Meta }) {
  const rated = regencies.filter((item) => item.planting_status);
  const counts = countByStatus(rated);
  const tallest = Math.max(...Object.values(counts), 1);
  const anomaly = mean(rated.flatMap((item) => item.rainfall_anomaly_pct ?? []));
  const delay = mean(rated.flatMap((item) => item.onset_delay_dekads ?? []));
  const held = counts.delay_planting + counts.false_start;
  const share = (count: number) => Math.round((100 * count) / rated.length);
  const dekads = rated[0].dekad_history.map((_, index) => ({ rain: mean(rated.map((item) => item.dekad_history[index].rain_mm)), normal: mean(rated.map((item) => item.dekad_history[index].normal_mm)) }));
  const most = Math.max(...dekads.flatMap(({ rain, normal }) => [rain, normal]));

  return (
    <section aria-label="Java in four figures" className="grid shrink-0 grid-cols-2 gap-3 max-md:hidden lg:grid-cols-4">
      <Card dark label="In the wet season" figure={`${share(counts.ready_to_plant)}%`} caption={`${counts.ready_to_plant} of ${rated.length} regencies`}>
        {STATUS_ORDER.map((status) => <span key={status} className="w-4 rounded-[2px]" style={{ height: `${Math.max((100 * counts[status]) / tallest, 4)}%`, background: STATUS_STYLE[status].colour }} />)}
      </Card>
      <Card label={`Rain vs ${seasonLabel(meta.normal_season)}`} figure={`${signed(anomaly, 1)}%`} caption={`${meta.rain_basis === "cropland" ? "cropland, " : ""}since 1 Oct`}>
        {dekads.map(({ rain, normal }, index) => (
          <span key={index} className="relative w-2.5" style={{ height: `${(100 * Math.max(rain, normal)) / most}%` }}>
            <span className="absolute inset-x-0 bottom-0 rounded-[2px] bg-no-data" style={{ height: `${(100 * normal) / Math.max(rain, normal)}%` }} />
            <span className="absolute inset-x-0 bottom-0 rounded-[2px] bg-wet" style={{ height: `${(100 * rain) / Math.max(rain, normal)}%` }} />
          </span>
        ))}
      </Card>
      <Card label="Average onset delay" figure={delay.toFixed(1)} unit="dekads" caption={`at least ${Math.round(delay * 10)} days`}>
        {[0, 1, 2, 3, 4].map((index) => {
          const part = Math.min(Math.max(delay - index, 0), 1) * 100;
          return <span key={index} className="size-3 rounded-[3px]" style={{ background: `linear-gradient(90deg, #131313 ${part}%, #d4d4d4 ${part}%)` }} />;
        })}
      </Card>
      <Card label="Delay or false start" figure={String(held)} caption={`${share(held)}% of regencies`}>
        <span className="flex h-3 w-full overflow-hidden rounded-[3px] bg-no-data">
          <span className="bg-delay" style={{ width: `${(100 * counts.delay_planting) / rated.length}%` }} />
          <span className="bg-false-start" style={{ width: `${(100 * counts.false_start) / rated.length}%` }} />
        </span>
      </Card>
    </section>
  );
}
