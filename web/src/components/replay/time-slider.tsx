"use client";

import { Pause, Play, SkipBack, SkipForward } from "lucide-react";
import { IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { cn } from "@/lib/cn";
import type { ReplayFrame } from "@/lib/data";
import { dateTimeWib } from "@/lib/planting";

export const utcTime = (iso: string) => iso.slice(11, 16);

export function TimeSlider({ frames, index, playing, onSeek, onPlay, className }: {
  frames: ReplayFrame[];
  index: number;
  playing: boolean;
  onSeek: (index: number) => void;
  onPlay: (playing: boolean) => void;
  className?: string;
}) {
  const most = Math.max(...frames.map((frame) => frame.cold_area_km2 ?? 0), 1);
  const frame = frames[index];
  const at = (position: number) => `${(100 * (position + 0.5)) / frames.length}%`;
  const raised = "bg-frame-raised hover:bg-frame-hover";
  return (
    <section aria-label="Time" className={cn("flex items-center gap-x-5 gap-y-3 rounded-lg bg-frame p-4 text-on-dark max-lg:flex-wrap lg:h-28", className)}>
      <div className="flex gap-1">
        <IconButton label="First frame" onClick={() => onSeek(0)} className={raised}><Icon of={SkipBack} /></IconButton>
        <IconButton label={playing ? "Pause" : "Play"} onClick={() => onPlay(!playing)} className="bg-accent text-ink hover:bg-accent-hover active:bg-accent-pressed"><Icon of={playing ? Pause : Play} /></IconButton>
        <IconButton label="Last frame" onClick={() => onSeek(frames.length - 1)} className={raised}><Icon of={SkipForward} /></IconButton>
      </div>
      <div className="w-36 shrink-0">
        <p className="text-figure-md font-bold">{utcTime(frame.time_utc)} UTC</p>
        <p className="text-caption text-on-dark-muted">{dateTimeWib(frame.time_utc, { hour: "2-digit", minute: "2-digit" })} WIB, {dateTimeWib(frame.time_utc, { day: "numeric", month: "long" })}</p>
      </div>
      <div className="min-w-0 flex-1 max-lg:basis-full">
        <p className="text-micro text-on-dark-muted">Cloud colder than 220 K, per frame</p>
        <div className="relative mt-1 rounded-[4px] has-focus-visible:outline-2 has-focus-visible:outline-offset-4 has-focus-visible:outline-focus">
          <div aria-hidden className="flex h-9 items-end gap-0.5">
            {frames.map((item, position) =>
              item.b13 ? (
                <span key={item.time_utc} className={cn("flex-1 rounded-[2px]", position <= index ? "bg-accent" : "bg-frame-hover")} style={{ height: `${Math.max((100 * item.cold_area_km2!) / most, 6)}%` }} />
              ) : (
                <span key={item.time_utc} className="h-full flex-1 rounded-[2px] border border-dashed border-on-dark-muted" />
              ),
            )}
          </div>
          <span aria-hidden className="pointer-events-none absolute -inset-y-1 w-0.5 -translate-x-1/2 rounded-full bg-on-dark" style={{ left: at(index) }} />
          <input
            type="range"
            min={0}
            max={frames.length - 1}
            value={index}
            aria-label="Time of the frame"
            aria-valuetext={`${utcTime(frame.time_utc)} UTC${frame.b13 ? "" : ", no frame"}`}
            onChange={(event) => { onPlay(false); onSeek(Number(event.target.value)); }}
            className="absolute -inset-y-1 inset-x-0 h-11 w-full cursor-pointer opacity-0"
          />
        </div>
        <div aria-hidden className="relative mt-1 h-4 text-micro text-on-dark-muted">
          {frames.map((item, position) => item.time_utc.slice(14, 16) === "00" && (
            <span key={item.time_utc} className={cn("absolute", position === 0 ? "" : position === frames.length - 1 ? "right-0" : "-translate-x-1/2")} style={position === frames.length - 1 ? undefined : { left: position === 0 ? 0 : at(position) }}>{utcTime(item.time_utc)}</span>
          ))}
        </div>
      </div>
    </section>
  );
}
