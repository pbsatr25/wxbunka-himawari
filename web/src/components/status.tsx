import { CircleDashed, CloudAlert, OctagonPause, Sprout, TriangleAlert, type LucideIcon } from "lucide-react";
import { Icon } from "@/components/ui/icon";
import { cn } from "@/lib/cn";
import { STATUS_LABEL, type PlantingStatus } from "@/lib/planting";

type Key = PlantingStatus | "none";

/** Colour and icon of each status. Colour never appears without the icon or the word. */
export const STATUS_STYLE: Record<Key, { icon: LucideIcon; solid: string; tint: string; colour: string }> = {
  delay_planting: { icon: OctagonPause, solid: "bg-delay text-on-dark", tint: "bg-delay-tint text-delay-text", colour: "#dc2626" },
  false_start: { icon: CloudAlert, solid: "bg-false-start text-on-dark", tint: "bg-false-start-tint text-false-start-text", colour: "#ea580c" },
  transition_caution: { icon: TriangleAlert, solid: "bg-transition text-ink", tint: "bg-transition-tint text-transition-text", colour: "#eab308" },
  ready_to_plant: { icon: Sprout, solid: "bg-ready text-on-dark", tint: "bg-ready-tint text-ready-text", colour: "#16a34a" },
  none: { icon: CircleDashed, solid: "bg-no-data text-ink", tint: "bg-card text-muted", colour: "#d4d4d4" },
};

export const statusLabel = (status: PlantingStatus | null) => (status ? STATUS_LABEL[status].full : "Too little cropland");

export function StatusMark({ status, large = false }: { status: PlantingStatus | null; large?: boolean }) {
  const style = STATUS_STYLE[status ?? "none"];
  return (
    <span className={cn("grid shrink-0 place-items-center", large ? "size-12 rounded-[13.6px]" : "size-7 rounded-sm", style.solid)}>
      <Icon of={style.icon} size={large ? 32 : 18} strokeWidth={large ? 2.5 : 1.75} />
    </span>
  );
}

export function StatusPill({ status }: { status: PlantingStatus | null }) {
  const style = STATUS_STYLE[status ?? "none"];
  return (
    <span className={cn("inline-flex h-7 shrink-0 items-center gap-1.5 rounded-sm px-2.5 text-caption font-bold whitespace-nowrap", style.tint)}>
      <Icon of={style.icon} size={16} />
      {statusLabel(status)}
    </span>
  );
}
