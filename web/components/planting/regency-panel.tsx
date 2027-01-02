"use client";

import { ArrowLeft, CloudLightning, Copy, ImageDown, Sun, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { DekadChart } from "@/components/planting/dekad-chart";
import { FieldCard } from "@/components/planting/field-card";
import { StatusPill } from "@/components/status";
import { Button, IconButton } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Segmented } from "@/components/ui/segmented";
import { cn } from "@/lib/cn";
import type { Meta } from "@/lib/data";
import { advice, displayName, fieldMessage, plural, seasonLabel, signed, whatsappText, type Lang, type Regency } from "@/lib/planting";
import { useCompareSeason } from "@/lib/url-state";

function Hazard({ icon, label, figure, caption }: { icon: LucideIcon; label: string; figure: string; caption: string }) {
  return (
    <div className="flex-1 rounded-md bg-card p-3">
      <p className="flex items-center gap-1.5 text-caption text-muted"><Icon of={icon} size={16} />{label}</p>
      <p className="mt-0.5 text-figure-md font-bold">{figure}</p>
      <p className="mt-0.5 text-micro text-muted">{caption}</p>
    </div>
  );
}

/** The browser refused to copy: show the text, selected, so the person can. */
function copyByHand(text: string) {
  toast(
    <div className="w-full">
      <p className="text-label font-bold">Select the text below, then copy it.</p>
      <textarea readOnly rows={5} aria-label="Field advisory" defaultValue={text} ref={(node) => node?.select()} className="mt-2 w-full resize-none rounded-sm bg-frame-raised p-2 text-caption" />
    </div>,
    { id: "brief", duration: Infinity, closeButton: true },
  );
}

export function RegencyPanel({ regency, meta, onClose }: { regency: Regency; meta: Meta; onClose: () => void }) {
  const [lang, setLang] = useState<Lang>("id");
  const [saving, setSaving] = useState(false);
  const [compare] = useCompareSeason();
  const card = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const message = fieldMessage(regency, lang, meta.chirps_data_status === "preliminary");
  const text = whatsappText(message);
  const masked = meta.rain_basis === "cropland";

  useEffect(() => title.current?.focus(), [regency.regency_id]);
  useEffect(() => {
    const close = (event: KeyboardEvent) => { if (event.key === "Escape" && !event.defaultPrevented) onClose(); };
    addEventListener("keydown", close);
    return () => removeEventListener("keydown", close);
  }, [onClose]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success("Brief copied. Paste it into the group.", { id: "brief" });
    } catch {
      copyByHand(text);
    }
  };

  const save = async () => {
    if (!card.current) return;
    setSaving(true);
    try {
      await document.fonts.ready;
      const { toPng } = await import("html-to-image");
      const link = document.createElement("a");
      link.href = await toPng(card.current, { width: 540, height: 675, pixelRatio: 2 });
      link.download = `tanijawa-${displayName(regency).toLowerCase().replace(/[^a-z]+/g, "-")}-${meta.active_dekad.toLowerCase()}-${lang}.png`;
      link.click();
      toast.success("Card saved as PNG.", { id: "card" });
    } catch {
      toast.error("The card could not be saved. Copy the message instead.", { id: "card" });
    } finally {
      setSaving(false);
    }
  };

  const actions = (size: string) => (
    <>
      <Button variant="accent" onClick={copy} className={cn("flex-1", size)}><Icon of={Copy} />Copy for WhatsApp</Button>
      <Button variant="raised" onClick={save} disabled={saving} className={size}><Icon of={ImageDown} />{saving ? "Saving" : "Save PNG"}</Button>
    </>
  );

  return (
    <aside
      aria-labelledby="regency-name"
      className="md:animate-slide-in flex min-h-0 flex-1 flex-col max-md:fixed max-md:inset-0 max-md:z-40 max-md:bg-frame"
    >
      <div className="flex h-13 shrink-0 items-center gap-2 px-2 text-on-dark md:hidden">
        <button type="button" onClick={onClose} className="hit flex items-center gap-2 rounded-md text-label font-bold">
          <span className="grid size-10 place-items-center rounded-md bg-frame-raised"><Icon of={ArrowLeft} size={20} /></span>Planting map
        </button>
      </div>

      <div className="relative flex min-h-0 flex-1 flex-col gap-3 overflow-x-hidden overflow-y-auto overscroll-contain max-md:rounded-xl max-md:bg-sheet max-md:p-4 max-md:pb-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id="regency-name" ref={title} tabIndex={-1} className="text-page font-bold outline-none">{displayName(regency)}</h2>
            <p className="text-caption text-muted">{regency.province}{regency.cropland_area_km2 !== null && `, ${regency.cropland_area_km2} km² of cropland`}</p>
          </div>
          <IconButton label="Close and go back to the list" onClick={onClose} className="hover:bg-card max-md:hidden"><Icon of={X} size={20} /></IconButton>
          <span className="mt-1 md:hidden"><StatusPill status={regency.planting_status} /></span>
        </div>
        <span className="max-md:hidden"><StatusPill status={regency.planting_status} /></span>
        <p className="text-body">{advice(regency)}</p>

        {regency.planting_status && <DekadChart history={regency.dekad_history} compare={compare} masked={masked} />}

        <div className="flex gap-3">
          {regency.planting_status && (
            <Hazard icon={Sun} label="Drought" figure={`${signed(regency.rainfall_anomaly_pct ?? 0, 1)}%`} caption={`rain since 1 Oct, vs ${seasonLabel(meta.normal_season)}`} />
          )}
          <Hazard icon={CloudLightning} label="Extreme cloud" figure={plural(regency.extreme_cloud_events_30d, "event")} caption={`in 30 days, top at ${regency.min_bt_b13_k.toFixed(1)} K`} />
        </div>

        {regency.planting_status && (
          <section aria-labelledby="advisory-title" className="flex flex-1 flex-col rounded-lg bg-frame p-4 text-on-dark">
            <div className="flex items-center justify-between">
              <h3 id="advisory-title" className="text-label font-bold">Field advisory</h3>
              <Segmented dark label="Language of the message" value={lang} options={[{ value: "id", label: "ID" }, { value: "en", label: "EN" }]} onChange={setLang} />
            </div>
            <p lang={lang} className="mt-2 mb-4 text-body whitespace-pre-line">{text}</p>
            <div className="mt-auto flex gap-2 max-md:hidden">{actions("")}</div>
          </section>
        )}
      </div>

      {regency.planting_status && <div className="flex shrink-0 gap-2 bg-frame px-4 pt-3 pb-[max(12px,env(safe-area-inset-bottom))] md:hidden">{actions("h-12")}</div>}

      {/* Drawn off screen, only to be turned into a picture. */}
      <div aria-hidden inert className="pointer-events-none fixed top-0 -left-[2000px]"><FieldCard ref={card} regency={regency} message={message} lang={lang} /></div>
    </aside>
  );
}
