"use client";

import { Bar, BarChart, Cell, LabelList, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { cn } from "@/lib/cn";
import { COMPARE_KEY, dekadRange, dekadShort, seasonLabel, type DekadRain, type Season } from "@/lib/planting";

const WET = "#ff8b1a", DRY = "#ffd352", BASELINE = "#b3b3b3";

export function DekadChart({ history, compare, masked }: { history: DekadRain[]; compare: Season; masked: boolean }) {
  const rows = history.map((item) => ({ name: dekadShort(item.dekad), range: dekadRange(item.dekad), rain: item.rain_mm, other: item[COMPARE_KEY[compare]] }));
  const top = Math.max(60, ...rows.flatMap((row) => [row.rain, row.other]));
  const other = seasonLabel(compare);
  const key: [string, string][] = [["Wet", "bg-wet"], ["Below 50 mm", "bg-dry"], [other, "bg-baseline"]];
  return (
    <figure className="rounded-lg bg-card p-4">
      <figcaption className="flex items-baseline justify-between gap-2">
        <span className="text-label font-bold">Rain per dekad, mm</span>
        <span className="text-caption text-muted">{masked ? "Cropland-masked zonal mean" : "Mean over the whole regency"}</span>
      </figcaption>
      <div aria-hidden className="mt-2 h-[138px]">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} barGap={3} margin={{ top: 18, right: 0, bottom: 0, left: 0 }} accessibilityLayer={false}>
            <YAxis hide domain={[0, top]} />
            <XAxis dataKey="name" axisLine={false} tickLine={false} interval={0} height={22} tick={{ fontSize: 12, fill: "#5c5c5c" }} />
            <Tooltip
              cursor={{ fill: "#ebebeb", radius: 6 }}
              isAnimationActive={false}
              content={({ active, payload }) => {
                const row = active && (payload?.[0]?.payload as (typeof rows)[number] | undefined);
                return row ? (
                  <div className="rounded-md bg-frame p-3 text-caption text-on-dark shadow-floating">
                    <p className="font-bold">{row.range}</p>
                    <p>This season {row.rain.toFixed(1)} mm</p>
                    <p className="text-on-dark-muted">{other} {row.other.toFixed(1)} mm</p>
                  </div>
                ) : null;
              }}
            />
            <Bar dataKey="rain" minPointSize={2} barSize={20} radius={3} isAnimationActive={false}>
              {rows.map((row) => <Cell key={row.name} fill={row.rain >= 50 ? WET : DRY} />)}
              <LabelList dataKey="rain" position="top" offset={4} formatter={(value) => Math.round(Number(value))} style={{ fontSize: 12, fontWeight: 700, fill: "#131313", stroke: "#f5f5f5", strokeWidth: 3, paintOrder: "stroke" }} />
            </Bar>
            <Bar dataKey="other" minPointSize={2} barSize={14} radius={3} fill={BASELINE} isAnimationActive={false} />
            <ReferenceLine y={50} stroke="#131313" strokeDasharray="3 3" />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-caption">
        {key.map(([label, colour]) => <li key={label} className="flex items-center gap-1.5"><span aria-hidden className={cn("size-3 rounded-[3px]", colour)} />{label}</li>)}
        <li className="flex items-center gap-1.5"><span aria-hidden className="w-4 border-t border-dashed border-ink" />BMKG line</li>
      </ul>
      <table className="sr-only">
        <caption>Rain per dekad in mm, this season and {other}. A wet dekad has at least 50 mm.</caption>
        <thead><tr><th>Dekad</th><th>This season</th><th>{other}</th></tr></thead>
        <tbody>{rows.map((row) => <tr key={row.name}><th>{row.range}</th><td>{row.rain}</td><td>{row.other}</td></tr>)}</tbody>
      </table>
    </figure>
  );
}
