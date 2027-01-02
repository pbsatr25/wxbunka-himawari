"use client";

import { LocateFixed, Minus, Plus } from "lucide-react";
import { IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { cn } from "@/lib/cn";

export function MapControls({ dark = false, onZoom, onReset, className }: { dark?: boolean; onZoom: (step: number) => void; onReset: () => void; className?: string }) {
  const style = dark ? "bg-frame text-on-dark hover:bg-frame-raised" : "bg-sheet hover:bg-card-hover";
  return (
    <div className={cn("absolute z-10 flex flex-col gap-1", className)}>
      <IconButton label="Zoom in" className={style} onClick={() => onZoom(1)}><Icon of={Plus} /></IconButton>
      <IconButton label="Zoom out" className={style} onClick={() => onZoom(-1)}><Icon of={Minus} /></IconButton>
      <IconButton label="Show all of Java" className={style} onClick={onReset}><Icon of={LocateFixed} /></IconButton>
    </div>
  );
}
