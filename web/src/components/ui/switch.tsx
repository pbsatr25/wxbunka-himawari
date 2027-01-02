"use client";

import { Switch as Radix } from "radix-ui";
import { cn } from "@/lib/cn";

export function SwitchField({ label, checked, onChange, dark = false, className }: { label: string; checked: boolean; onChange: (on: boolean) => void; dark?: boolean; className?: string }) {
  return (
    <label className={cn("flex h-10 cursor-pointer items-center gap-2 text-label whitespace-nowrap select-none", className)}>
      <Radix.Root checked={checked} onCheckedChange={onChange} className={cn("h-5 w-9 shrink-0 rounded-full p-0.5 transition-colors", dark ? "bg-frame-hover" : checked ? "bg-frame" : "bg-baseline")}>
        <Radix.Thumb className={cn("block size-4 rounded-full transition-transform data-[state=checked]:translate-x-4", checked ? "bg-accent" : "bg-sheet")} />
      </Radix.Root>
      {label}
    </label>
  );
}
