import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";

const VARIANTS = {
  /** Black with yellow text: the main action on a light surface. */
  primary: "bg-frame text-accent hover:bg-frame-raised active:bg-frame-hover",
  /** Yellow: the main action on a dark surface. */
  accent: "bg-accent text-ink hover:bg-accent-hover active:bg-accent-pressed",
  raised: "bg-frame-raised text-on-dark hover:bg-frame-hover",
  quiet: "bg-card text-ink hover:bg-card-hover",
};

export function Button({ variant = "primary", className, ...props }: ComponentProps<"button"> & { variant?: keyof typeof VARIANTS }) {
  return (
    <button
      type="button"
      className={cn("hit inline-flex h-10 shrink-0 items-center justify-center gap-2 rounded-md px-4 text-label font-bold whitespace-nowrap transition-colors", VARIANTS[variant], className)}
      {...props}
    />
  );
}

/** Square button that holds one icon; `label` is read aloud and shown on hover. */
export function IconButton({ label, className, ...props }: ComponentProps<"button"> & { label: string }) {
  return <button type="button" aria-label={label} title={label} className={cn("hit grid size-10 shrink-0 place-items-center rounded-md transition-colors", className)} {...props} />;
}
