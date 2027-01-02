"use client";

import { FileSpreadsheet, X } from "lucide-react";
import { Dialog } from "radix-ui";
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import { StatusMark, statusLabel } from "@/components/status";
import { IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { dateTimeWib, FARM_MIN_KM2, seasonLabel, STATUS_ORDER, type PlantingStatus } from "@/lib/planting";
import { useSiteData } from "@/lib/data";

type Section = "status" | "data";
const Context = createContext<(section: Section) => void>(() => {});
export const useMethodology = () => useContext(Context);

const RULES: Record<PlantingStatus | "none", string> = {
  delay_planting: "No wet dekad yet since 1 October.",
  false_start: "A dekad reached 50 mm, then a later one fell short, and the onset is not confirmed.",
  transition_caution: "One or two wet dekads in a row. Onset is not confirmed.",
  ready_to_plant: "Three dekads in a row at 50 mm or more, the BMKG onset rule.",
  none: "Under 1 km² of cropland, so no status is given.",
};

function DialogBody({ dataRef }: { dataRef: React.RefObject<HTMLHeadingElement | null> }) {
  const { meta } = useSiteData();
  const masked = meta?.rain_basis === "cropland";
  const day = (iso: string) => dateTimeWib(iso, { day: "numeric", month: "long", year: "numeric" });
  const sources: [string, string, string][] = [
    [`CHIRPS v${meta?.chirps_version ?? "3.0"}`, "Onset, rain compared", meta ? `${meta.chirps_data_status === "preliminary" ? "Preliminary" : "Final"}, to ${day(meta.chirps_last_day)}` : ""],
    ["Himawari-9 AHI", "Extreme cloud, replay", "Every 6 hours, replay every 10 min"],
    ["NASA GIBS, Himawari-9", "Newest picture on the replay page", "Every 10 min, about 50 min late"],
    ["ESA WorldCover, 10 m", "Cropland mask", masked ? "Map of 2021, CC BY 4.0" : "Not applied yet"],
    ["Meteor-M2-3 and M2-4", "Antenna validation", "Planned January to February 2027"],
    ["BPS boundaries", "Regencies", "From OCHA, CC BY-IGO"],
    ["ONI and IOD", "Season regime", meta?.climate_indices.source ?? ""],
  ];
  return (
    <>
      <div className="grid gap-x-12 gap-y-8 lg:grid-cols-[440px_1fr]">
        <section>
          <h3 className="text-title font-bold">How a status is set</h3>
          <ul className="mt-4 flex flex-col gap-4">
            {[...STATUS_ORDER, null].map((status) => (
              <li key={status ?? "none"} className="flex gap-3">
                <StatusMark status={status} />
                <div>
                  <p className="text-label font-bold">{statusLabel(status)}</p>
                  <p className="text-label text-muted">{RULES[status ?? "none"]}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>
        <section>
          <h3 ref={dataRef} tabIndex={-1} className="text-title font-bold outline-none">Where the data comes from</h3>
          <table className="mt-3 w-full text-left text-label">
            <thead className="sr-only"><tr><th>Source</th><th>Used for</th><th>State</th></tr></thead>
            <tbody>
              {sources.map(([name, use, state]) => (
                <tr key={name} className="border-b border-line align-top">
                  <th scope="row" className="py-2.5 pr-3 font-bold">{name}</th>
                  <td className="py-2.5 pr-3 text-muted max-sm:hidden">{use}</td>
                  <td className="py-2.5 text-right text-muted">{state}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-4 text-label text-muted">
            <b className="text-ink">Rain compared</b> is the total since 1 October against the same dekads of {seasonLabel(meta?.normal_season ?? "2024_25")}, a neutral El Niño season. It is not a 30-year normal.
          </p>
          {masked && (
            <p className="mt-2 text-label text-muted">
              <b className="text-ink">Farming areas</b> are the regencies and cities with at least {FARM_MIN_KM2} km² of cropland. Choose All Java to rank and count the others too.
            </p>
          )}
          <p className="mt-2 text-label text-muted">
            <b className="text-ink">Extreme cloud</b> is a 6-hourly scene where at least {Math.round((meta?.clouds.min_fraction ?? 0.1) * 100)}% of the regency lies under cloud tops colder than 220 K, with a B13 to B15 difference under 2 K to leave out thin cirrus.
          </p>
        </section>
      </div>
    </>
  );
}

export function MethodologyProvider({ children }: { children: ReactNode }) {
  const [section, setSection] = useState<Section | null>(null);
  const dataRef = useRef<HTMLHeadingElement>(null);
  const { meta, regencies } = useSiteData();
  const open = useCallback((next: Section) => setSection(next), []);
  return (
    <Context value={open}>
      {children}
      <Dialog.Root open={section !== null} onOpenChange={(on) => !on && setSection(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="animate-fade-in fixed inset-0 z-40 grid place-items-center overflow-y-auto bg-frame/70 p-3">
            <Dialog.Content
              onOpenAutoFocus={(event) => {
                if (section !== "data") return;
                event.preventDefault();
                dataRef.current?.focus();
              }}
              className="flex w-full max-w-[1040px] flex-col gap-6 rounded-xl bg-sheet p-5 shadow-floating outline-none md:p-8"
            >
              <div className="flex items-start justify-between gap-4">
                <div>
                  <Dialog.Title className="text-page font-bold">How the numbers are made</Dialog.Title>
                  <Dialog.Description className="text-label text-muted">
                    {meta?.rain_basis === "cropland" ? "Rain and planting status are means over cropland: paddy and other annual crops. Cloud figures cover the whole regency." : "Every figure is a mean over the whole regency. The cropland mask is not applied yet."}
                  </Dialog.Description>
                </div>
                <Dialog.Close asChild><IconButton label="Close" className="bg-card hover:bg-card-hover"><Icon of={X} size={20} /></IconButton></Dialog.Close>
              </div>
              <DialogBody dataRef={dataRef} />
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-5">
                <div className="text-label">
                  <p className="font-bold">{regencies?.length ?? 119} regencies, season {seasonLabel(meta?.active_season ?? "2026_27")}</p>
                  {meta && <p className="text-caption text-muted">Updated {dateTimeWib(meta.last_updated_utc)} WIB</p>}
                </div>
                <a href="/data/exports/tanijawa_regencies_latest.csv" download className="hit inline-flex h-10 items-center gap-2 rounded-md bg-frame px-4 text-label font-bold text-accent transition-colors hover:bg-frame-raised">
                  <Icon of={FileSpreadsheet} />Download CSV
                </a>
              </div>
            </Dialog.Content>
          </Dialog.Overlay>
        </Dialog.Portal>
      </Dialog.Root>
    </Context>
  );
}
