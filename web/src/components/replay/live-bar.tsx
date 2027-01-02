"use client";

import { RefreshCw } from "lucide-react";
import { Button, IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { cn } from "@/lib/cn";
import type { LivePicture } from "@/lib/live";
import { dateTimeWib } from "@/lib/planting";

export const ageText = (minutes: number) => (minutes < 120 ? `${minutes} min ago` : `${Math.round(minutes / 60)} hours ago`);

/** Takes the place of the time slider while the newest picture is shown. */
export function LiveBar({ picture, failed, onCheck, className }: { picture: LivePicture | null; failed: boolean; onCheck: () => void; className?: string }) {
  return (
    <section aria-label="Newest picture" className={cn("flex items-center gap-x-5 gap-y-3 rounded-lg bg-frame p-4 text-on-dark max-lg:flex-wrap lg:h-28", className)}>
      {picture ? (
        <>
          <IconButton label="Check for a newer picture" onClick={onCheck} className="bg-accent text-ink hover:bg-accent-hover active:bg-accent-pressed"><Icon of={RefreshCw} /></IconButton>
          <div className="shrink-0" aria-live="polite">
            <p className="text-figure-md font-bold">{dateTimeWib(picture.time, { hour: "2-digit", minute: "2-digit" })} WIB</p>
            <p className="text-caption text-on-dark-muted">{dateTimeWib(picture.time, { day: "numeric", month: "long" })}, {ageText(picture.minutesAgo)}</p>
          </div>
          <p className="min-w-0 flex-1 text-caption text-on-dark-muted max-lg:basis-full">
            {failed
              ? "The last check failed, so this may not be the newest picture."
              : "Himawari takes a picture every 10 minutes, and it reaches this map about 50 minutes later. The page checks for a new one every 5 minutes."}
            {" "}Imagery: NASA GIBS, part of ESDIS.
          </p>
        </>
      ) : failed ? (
        <div role="alert" className="flex flex-wrap items-center gap-4">
          <p className="text-label">The newest picture did not load. NASA&apos;s server or your connection may be down.</p>
          <Button variant="accent" onClick={onCheck}>Try again</Button>
        </div>
      ) : <p className="animate-pulse-soft text-label text-on-dark-muted">Looking for the newest picture</p>}
    </section>
  );
}
