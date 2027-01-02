import { Check, CloudRain } from "lucide-react";
import type { Ref } from "react";
import { StatusMark } from "@/components/status";
import { Icon } from "@/components/ui/icon";
import { dekadRange, onsetBoxes, type FieldMessage, type Lang, type Regency } from "@/lib/planting";

/** The picture sent to farmers' groups: 540 x 675, saved at twice that size. */
export function FieldCard({ regency, message, lang, ref }: { regency: Regency; message: FieldMessage; lang: Lang; ref: Ref<HTMLDivElement> }) {
  const boxes = onsetBoxes(regency);
  const wet = boxes.filter((box) => box.rain !== null).length;
  const id = lang === "id";
  return (
    <div ref={ref} lang={lang} className="flex h-[675px] w-[540px] flex-col justify-between bg-frame p-8 text-on-dark">
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-page font-bold">{message.place}</p>
          <p className="text-label text-on-dark-muted">{message.dates}</p>
        </div>
        <StatusMark status={regency.planting_status} large />
      </div>
      <div>
        <p className="text-field-status font-bold text-accent">{message.headline}</p>
        <p className="mt-3 text-field">{message.body}</p>
      </div>
      {regency.planting_status && (
        <div className="rounded-xl bg-sheet p-5 text-ink">
          <p className="text-section font-bold">{id ? `${wet} dari 3 dasarian sudah basah` : `${wet} of 3 dekads are wet`}</p>
          <div className="mt-3 flex gap-2">
            {boxes.map((box) =>
              box.rain !== null ? (
                <div key={box.dekad} className="flex-1 rounded-md bg-frame p-3 text-on-dark">
                  <Icon of={Check} size={20} className="text-accent" />
                  <p className="mt-2 text-figure-md font-bold">{Math.round(box.rain)} mm</p>
                  <p className="text-caption text-on-dark-muted">{dekadRange(box.dekad, lang, { short: true })}</p>
                </div>
              ) : (
                <div key={box.dekad} className="flex-1 rounded-md border-[1.5px] border-dashed border-baseline bg-card p-[10.5px]">
                  <Icon of={CloudRain} size={20} className="text-muted" />
                  <p className="mt-2 text-figure-md font-bold">{id ? "Ditunggu" : "Awaited"}</p>
                  <p className="text-caption text-muted">{dekadRange(box.dekad, lang, { short: true })}</p>
                </div>
              ),
            )}
          </div>
        </div>
      )}
      <div className="flex items-center justify-between">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <span className="flex items-center gap-2 text-title font-bold"><img src="/brand-mark.svg" alt="" width={32} height={32} />TaniJawa Watch</span>
        <span className="text-label text-on-dark-muted">{message.footer}</span>
      </div>
    </div>
  );
}
