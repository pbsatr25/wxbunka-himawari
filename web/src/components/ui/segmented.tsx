"use client";

import { ToggleGroup } from "radix-ui";
import { cn } from "@/lib/cn";

/** One choice out of a few. Arrow keys move between the options. */
export function Segmented<T extends string>({ label, value, options, onChange, dark = false, className }: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  dark?: boolean;
  className?: string;
}) {
  return (
    <ToggleGroup.Root type="single" value={value} onValueChange={(next) => next && onChange(next as T)} aria-label={label} className={cn("flex p-1", dark ? "rounded-sm bg-frame-raised" : "rounded-md bg-sheet", className)}>
      {options.map((option) => (
        <ToggleGroup.Item
          key={option.value}
          value={option.value}
          className={cn(
            "hit flex-1 rounded-sm px-3 font-bold whitespace-nowrap transition-colors",
            dark
              ? "h-6 rounded-[6px] text-micro text-on-dark-muted hover:text-on-dark data-[state=on]:bg-accent data-[state=on]:text-ink"
              : "h-8 text-label font-medium hover:bg-card data-[state=on]:bg-frame data-[state=on]:font-bold data-[state=on]:text-on-dark",
          )}
        >
          {option.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}
