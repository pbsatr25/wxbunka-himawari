"use client";

import { BookOpen, CalendarDays, Check, ChevronDown, Clock3, CloudLightning, MapIcon, Satellite, type LucideIcon } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Select } from "radix-ui";
import { Button, IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Tooltip } from "@/components/ui/tooltip";
import { useMethodology } from "@/components/methodology";
import { cn } from "@/lib/cn";
import { useSiteData } from "@/lib/data";
import { seasonLabel, signed, type Season } from "@/lib/planting";
import { useCompareSeason } from "@/lib/url-state";

const TABS: { href: string; label: string; short: string; icon: LucideIcon }[] = [
  { href: "/", label: "Planting map", short: "Planting", icon: MapIcon },
  { href: "/replay", label: "Extreme rain replay", short: "Rain replay", icon: CloudLightning },
  { href: "/validation", label: "Satellite validation", short: "Validation", icon: Satellite },
];

const monthName = (month: string) => new Date(`${month}-15`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

function ClimateIndex() {
  const climate = useSiteData().meta?.climate_indices;
  if (!climate) return <div className="h-8 w-40 animate-pulse-soft rounded-sm bg-frame-raised" />;
  return (
    <Tooltip
      content={
        <>
          <p className="font-bold">{climate.oni_regime}, provisional</p>
          <p className="text-on-dark-muted">
            ONI for the three months to {monthName(climate.oni_month)}, IOD for {monthName(climate.dmi_month)}. Source: {climate.source}.
          </p>
        </>
      }
    >
      <button type="button" className="hit flex h-8 shrink-0 items-center gap-3 rounded-sm bg-frame-raised px-3 text-caption whitespace-nowrap text-on-dark-muted">
        <span>ONI <b className="text-on-dark">{signed(climate.oni_latest, 1)}</b></span>
        <span>IOD <b className="text-on-dark">{signed(climate.dmi_latest, 2)}</b></span>
      </button>
    </Tooltip>
  );
}

function DataBadge() {
  const { meta } = useSiteData();
  const open = useMethodology();
  if (!meta) return null;
  return (
    <button type="button" onClick={() => open("data")} className="hit flex h-8 items-center gap-1.5 rounded-sm bg-frame-raised px-3 text-caption font-bold text-on-dark transition-colors hover:bg-frame-hover">
      <Icon of={Clock3} size={16} className="text-accent" />
      {meta.chirps_data_status === "preliminary" ? "Preliminary" : "Final"}
      <span className="sr-only">rain data. See the sources.</span>
    </button>
  );
}

function SeasonSelect() {
  const { meta } = useSiteData();
  const [season, setSeason] = useCompareSeason();
  const active = seasonLabel(meta?.active_season ?? "2026_27");
  const detail = (value: Season) => (value === meta?.normal_season ? "Neutral baseline" : (meta?.season_regimes[value] ?? ""));
  return (
    <Select.Root value={season} onValueChange={(value) => setSeason(value as Season)}>
      <Select.Trigger
        aria-label={`Compare ${active} with another season`}
        className="hit flex h-10 items-center gap-2 rounded-md bg-frame-raised px-3 text-label font-bold text-on-dark transition-colors hover:bg-frame-hover data-[state=open]:bg-frame-hover max-lg:w-10 max-lg:justify-center max-lg:px-0"
      >
        <Icon of={CalendarDays} />
        <span className="max-lg:hidden">{active} vs {seasonLabel(season)}</span>
        <Icon of={ChevronDown} size={16} className="max-lg:hidden" />
      </Select.Trigger>
      <Select.Portal>
        <Select.Content position="popper" align="end" sideOffset={8} collisionPadding={12} className="animate-fade-in z-50 w-78 rounded-md bg-sheet p-2 shadow-floating">
          <Select.Viewport className="flex flex-col gap-1">
            {(Object.keys(meta?.season_regimes ?? {}) as Season[]).map((value) => (
              <Select.Item key={value} value={value} className="flex items-center justify-between rounded-sm px-3 py-2 outline-none data-[highlighted]:bg-card data-[state=checked]:bg-card">
                <span>
                  <Select.ItemText><span className="block text-label font-bold">{seasonLabel(value)}</span></Select.ItemText>
                  <span className="block text-caption text-muted">{detail(value)}</span>
                </span>
                <Select.ItemIndicator><Icon of={Check} /></Select.ItemIndicator>
              </Select.Item>
            ))}
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  );
}

export function Topbar() {
  const path = usePathname();
  const open = useMethodology();
  const onMap = path === "/";
  return (
    <header className="flex h-13 shrink-0 items-center justify-between gap-4 px-4 text-on-dark md:h-16 lg:px-5">
      <div className="flex shrink-0 items-center gap-5">
        <Link href="/" className="hit flex items-center gap-2 rounded-sm text-title font-bold whitespace-nowrap">
          <Image src="/brand-mark.svg" alt="" width={32} height={32} unoptimized />
          TaniJawa Watch
        </Link>
        <div className="flex gap-2 max-lg:hidden"><ClimateIndex /><DataBadge /></div>
      </div>

      <nav aria-label="Main" className="flex gap-1 max-md:hidden">
        {TABS.map((tab) => {
          const active = path === tab.href;
          return (
            <Link key={tab.href} href={tab.href} aria-current={active ? "page" : undefined} className={cn("hit flex h-10 items-center gap-2 rounded-md px-3 text-label font-bold whitespace-nowrap transition-colors lg:px-4", active ? "bg-frame-raised text-accent" : "text-on-dark-muted hover:text-on-dark")}>
              <Icon of={tab.icon} />
              <span className="min-[960px]:hidden">{tab.short}</span><span className="max-[959px]:hidden">{tab.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="flex shrink-0 justify-end gap-2">
        {/* The season only matters on the planting map; its space stays, so the tabs do not move. */}
        <div className={cn(!onMap && "invisible")}><SeasonSelect /></div>
        <Button variant="raised" onClick={() => open("status")} className="max-[1399px]:hidden"><Icon of={BookOpen} />Methodology & CSV</Button>
        <IconButton label="Methodology and CSV" onClick={() => open("status")} className="bg-frame-raised hover:bg-frame-hover min-[1400px]:hidden"><Icon of={BookOpen} /></IconButton>
      </div>
    </header>
  );
}

/** Main navigation on phones. */
export function TabBar() {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="sticky bottom-0 z-30 flex shrink-0 justify-around bg-frame pb-[env(safe-area-inset-bottom)] md:hidden">
      {TABS.map((tab) => {
        const active = path === tab.href;
        return (
          <Link key={tab.href} href={tab.href} aria-current={active ? "page" : undefined} className={cn("flex h-13 flex-1 flex-col items-center justify-center gap-0.5 text-micro font-bold", active ? "text-accent" : "text-on-dark-muted")}>
            <Icon of={tab.icon} size={22} />
            {tab.short}
          </Link>
        );
      })}
    </nav>
  );
}
