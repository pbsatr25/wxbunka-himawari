import type { LucideIcon } from "lucide-react";

/** Lucide at the stroke weight of the design. Always decorative: the text beside it carries the meaning. */
export function Icon({ of: Glyph, size = 18, className, strokeWidth = 1.75 }: { of: LucideIcon; size?: 14 | 16 | 18 | 20 | 22 | 32; className?: string; strokeWidth?: number }) {
  return <Glyph size={size} strokeWidth={strokeWidth} absoluteStrokeWidth className={className} aria-hidden />;
}
