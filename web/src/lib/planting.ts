/** Rules, wording and sorting for the planting calendar. Pure functions, tested in planting.test.ts. */

export type PlantingStatus = "delay_planting" | "false_start" | "transition_caution" | "ready_to_plant";
export type Lang = "id" | "en";
export type Season = "2015_16" | "2023_24" | "2024_25";
export type LayerId = "status" | "onset" | "rain";
export type Area = "farm" | "all";

export interface DekadRain {
  dekad: string;
  rain_mm: number;
  normal_mm: number;
  el_nino_2015_mm: number;
  el_nino_2023_mm: number;
}

export interface Regency {
  regency_id: string;
  name: string;
  province: string;
  cropland_area_km2: number | null;
  planting_status: PlantingStatus | null;
  wet_dekads_in_a_row: number;
  onset_delay_dekads: number | null;
  rain_since_oct1_mm: number;
  normal_since_oct1_mm: number;
  rainfall_anomaly_pct: number | null;
  extreme_cloud_events_30d: number;
  min_bt_b13_k: number;
  dekad_history: DekadRain[];
}

export const STATUS_ORDER: PlantingStatus[] = ["delay_planting", "false_start", "transition_caution", "ready_to_plant"];

export const STATUS_LABEL: Record<PlantingStatus, { full: string; short: string }> = {
  delay_planting: { full: "Delay planting", short: "Delay" },
  false_start: { full: "False start risk", short: "False start" },
  transition_caution: { full: "Transition caution", short: "Caution" },
  ready_to_plant: { full: "Ready to plant", short: "Ready" },
};

export const COMPARE_KEY: Record<Season, "normal_mm" | "el_nino_2015_mm" | "el_nino_2023_mm"> = {
  "2015_16": "el_nino_2015_mm",
  "2023_24": "el_nino_2023_mm",
  "2024_25": "normal_mm",
};

export const seasonLabel = (season: string) => season.replace("_", "/");

// ----------------------------------------------------------------- Numbers
export const signed = (value: number, digits = 0) => `${value < 0 ? "−" : value > 0 ? "+" : ""}${Math.abs(value).toFixed(digits)}`;
export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

export function delayText(delay: number | null): string {
  if (delay === null) return "Onset date unknown";
  if (delay === 0) return "Not late";
  return `${plural(Math.abs(delay), "dekad")} ${delay > 0 ? "late" : "early"}`;
}

// ------------------------------------------------------------------- Dates
const MONTHS: Record<Lang, string[]> = {
  en: ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
  id: ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"],
};

const parts = (dekad: string) => ({ year: Number(dekad.slice(0, 4)), month: Number(dekad.slice(5, 7)), part: Number(dekad.slice(-1)) });

/** "2026-12-D1" -> "1–10 December", with the year on request. */
export function dekadRange(dekad: string, lang: Lang = "en", options: { year?: boolean; short?: boolean } = {}): string {
  const { year, month, part } = parts(dekad);
  const last = part === 3 ? new Date(Date.UTC(year, month, 0)).getUTCDate() : part * 10;
  const name = MONTHS[lang][month - 1];
  return `${part * 10 - 9}–${last} ${options.short ? name.slice(0, 3) : name}${options.year ? ` ${year}` : ""}`;
}

/** "2026-12-D1" -> "Dec D1" */
export const dekadShort = (dekad: string) => `${MONTHS.en[parts(dekad).month - 1].slice(0, 3)} D${parts(dekad).part}`;

export function nextDekad(dekad: string): string {
  const { year, month, part } = parts(dekad);
  if (part < 3) return `${dekad.slice(0, -1)}${part + 1}`;
  return month === 12 ? `${year + 1}-01-D1` : `${year}-${String(month + 1).padStart(2, "0")}-D1`;
}

export function dateTimeWib(iso: string, options: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }): string {
  return new Intl.DateTimeFormat("en-GB", { ...options, timeZone: "Asia/Jakarta" }).format(new Date(iso));
}

// ------------------------------------------------------------------- Lists
/** Worst first: by status, then by rain deficit. Regencies without a status come last. */
export function byRisk(a: Regency, b: Regency): number {
  const rank = (item: Regency) => (item.planting_status ? STATUS_ORDER.indexOf(item.planting_status) : STATUS_ORDER.length);
  return rank(a) - rank(b) || (a.rainfall_anomaly_pct ?? 0) - (b.rainfall_anomaly_pct ?? 0);
}

const plain = (text: string) => text.toLowerCase().replace(/\b(kab|kabupaten|kota|city|regency)\b\.?/g, " ").replace(/\s+/g, " ").trim();

/** Matches with or without "Kab." or "Kota"; typing "kota" alone lists the cities. */
export function matchesSearch(regency: Regency, query: string): boolean {
  const typed = query.trim().toLowerCase();
  if (!typed) return true;
  const label = displayName(regency).toLowerCase();
  if (label.startsWith(typed) || label.includes(` ${typed}`)) return true;
  const word = plain(typed);
  if (!word || (/^kota\b/.test(typed) && !label.startsWith("kota")) || (/^kab/.test(typed) && !label.startsWith("kab"))) return false;
  return plain(label).includes(word) || regency.province.toLowerCase().includes(word);
}

export const displayName = (regency: Pick<Regency, "name">) => (/^(Kota|Kepulauan)\b/.test(regency.name) ? regency.name : `Kab. ${regency.name}`);

/** Every kabupaten on Java has more cropland than this, and nearly every city has less. */
export const FARM_MIN_KM2 = 40;

/** Counted under "Farming areas". The class is all annual crops, so this does not mean paddy. */
export const isFarmArea = ({ cropland_area_km2 }: Pick<Regency, "cropland_area_km2">) => cropland_area_km2 === null || cropland_area_km2 >= FARM_MIN_KM2;

export function countByStatus(regencies: Regency[]): Record<PlantingStatus, number> {
  const counts = { delay_planting: 0, false_start: 0, transition_caution: 0, ready_to_plant: 0 };
  for (const { planting_status } of regencies) if (planting_status) counts[planting_status] += 1;
  return counts;
}

const listWords = (words: string[]) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`);

/** One sentence on where planting can start, written from the data. */
export function headline(all: Regency[], short = false, noun = "regencies"): string {
  const regencies = all.filter((item) => item.planting_status);
  const ready = regencies.filter((item) => item.planting_status === "ready_to_plant");
  if (!ready.length) return "No regency is ready to plant yet. Keep the seed dry until the rain has settled.";
  const first = `${ready.length} of ${regencies.length} ${noun} ${ready.length === 1 ? "is" : "are"} ready to plant`;
  if (short) return `${first}.`;
  const provinces = [...new Set(regencies.map((item) => item.province))];
  const count = (province: string) => ready.filter((item) => item.province === province).length;
  const leading = provinces.filter((province) => count(province) >= ready.length / 4).sort((a, b) => count(b) - count(a)).slice(0, 2);
  const none = provinces.filter((province) => !count(province));
  return `${first}${leading.length ? `, most of them in ${listWords(leading)}` : ""}.${none.length ? ` None yet in ${listWords(none)}.` : ""}`;
}

// ------------------------------------------------------------------ Advice
const SMALL_NUMBERS = ["No", "One", "Two", "Three", "Four", "Five", "Six"];

/** Advice shown at the top of the regency panel. */
export function advice(regency: Regency): string {
  const streak = regency.wet_dekads_in_a_row;
  const wet = `${SMALL_NUMBERS[streak] ?? streak} wet dekad${streak === 1 ? "" : "s"}${streak === 1 ? "" : " in a row"} so far`;
  switch (regency.planting_status) {
    case "ready_to_plant":
      return streak ? "Three dekads in a row passed 50 mm, so the wet season has started. Planting can begin." : "The wet season has started, but the latest dekad stayed under 50 mm. Check field water before planting.";
    case "false_start":
    case "transition_caution":
      if (streak === 2) return `Wait one more dekad. ${wet}; a third at 50 mm or more confirms the onset.`;
      if (streak === 1) return `Wait two more dekads. ${wet}; the onset needs three in a row at 50 mm or more.`;
      return "The rain came, then stopped. Hold planting until three dekads in a row reach 50 mm.";
    case "delay_planting":
      return "No dekad has reached 50 mm since 1 October. Hold planting and save the seed.";
    default:
      return "There is hardly any cropland here, so we give no planting status. Extreme cloud is still counted.";
  }
}

export interface FieldMessage {
  place: string;
  dates: string;
  alert: string;
  headline: string;
  body: string;
  footer: string;
}

/** The field advisory in Indonesian or English, used for WhatsApp and for the PNG card. */
export function fieldMessage(regency: Regency, lang: Lang, preliminary: boolean): FieldMessage {
  const dekad = regency.dekad_history.at(-1)!.dekad;
  const next = dekadRange(nextDekad(dekad), lang);
  const streak = regency.wet_dekads_in_a_row;
  const id = lang === "id";
  const base = {
    place: displayName(regency),
    dates: dekadRange(dekad, lang, { year: true }),
    footer: id ? `Data ${preliminary ? "sementara" : "final"} CHIRPS` : `${preliminary ? "Preliminary" : "Final"} CHIRPS data`,
  };
  const wait = id
    ? [
        "Tunggu sampai hujan minimal 50 mm selama 3 dasarian berturut-turut.",
        "Baru 1 dasarian basah. Tunggu 2 dasarian lagi dengan hujan minimal 50 mm.",
        `Sudah 2 dasarian basah. Jika ${next} hujan lagi minimal 50 mm, sawah siap tanam.`,
      ]
    : [
        "Wait until it rains at least 50 mm in 3 dekads in a row.",
        "Only 1 wet dekad so far. Wait for 2 more with at least 50 mm of rain.",
        `2 wet dekads so far. If ${next} also brings at least 50 mm, the field is ready.`,
      ];

  switch (regency.planting_status) {
    case "ready_to_plant":
      return {
        ...base,
        alert: id ? "SIAP TANAM." : "READY TO PLANT.",
        headline: id ? "Boleh mulai tanam" : "You can start planting",
        body: streak
          ? id ? "Hujan sudah minimal 50 mm selama 3 dasarian berturut-turut. Musim hujan sudah mulai." : "It rained at least 50 mm in 3 dekads in a row. The wet season has started."
          : id ? "Musim hujan sudah mulai, tetapi dasarian terakhir di bawah 50 mm. Cek air di sawah dulu." : "The wet season has started, but the last dekad was under 50 mm. Check the field water first.",
      };
    case "false_start":
      return {
        ...base,
        alert: id ? "WASPADA HUJAN PALSU." : "FALSE START RISK.",
        headline: id ? "Jangan tanam dulu" : "Do not plant yet",
        body: streak ? wait[streak] : `${id ? "Hujan sempat turun, lalu berhenti." : "The rain came, then stopped."} ${wait[0]}`,
      };
    case "transition_caution":
      return { ...base, alert: id ? "WASPADA TRANSISI." : "TRANSITION CAUTION.", headline: id ? "Tunggu sebentar lagi" : "Wait a little longer", body: wait[streak] };
    case "delay_planting":
      return {
        ...base,
        alert: id ? "TUNDA TANAM." : "DELAY PLANTING.",
        headline: id ? "Jangan tanam dulu" : "Do not plant yet",
        body: `${id ? "Belum ada hujan yang cukup sejak 1 Oktober." : "There has not been enough rain since 1 October."} ${wait[0]}`,
      };
    default:
      return { ...base, alert: "", headline: id ? "Tidak ada status tanam" : "No planting status", body: id ? "Hampir tidak ada lahan pertanian di wilayah ini." : "There is hardly any cropland here." };
  }
}

/** The advisory as plain text for a WhatsApp group. */
export function whatsappText(message: FieldMessage): string {
  const title = /hujan palsu|false start/i.test(message.alert) ? `${message.alert} ${message.headline}.` : message.alert || `${message.headline}.`;
  return [`${message.place}, ${message.dates}`, title, message.body, `${message.footer}, TaniJawa Watch`].join("\n");
}

/** The three dekads that decide the onset: the wet run so far, then the ones still awaited. */
export function onsetBoxes(regency: Regency): { dekad: string; rain: number | null }[] {
  const history = regency.dekad_history;
  const streak = Math.min(regency.wet_dekads_in_a_row, 3);
  if (regency.planting_status === "ready_to_plant") return history.slice(-3).map(({ dekad, rain_mm }) => ({ dekad, rain: rain_mm }));
  const boxes: { dekad: string; rain: number | null }[] = history.slice(history.length - streak).map(({ dekad, rain_mm }) => ({ dekad, rain: rain_mm }));
  let upcoming = history.at(-1)!.dekad;
  while (boxes.length < 3) {
    upcoming = nextDekad(upcoming);
    boxes.push({ dekad: upcoming, rain: null });
  }
  return boxes;
}

// ------------------------------------------------------------- Map classes
export const DELAY_CLASSES = ["On time or early", "1 dekad late", "2 dekads late", "3 dekads late", "4 or more late"];
export const RAIN_CLASSES = ["Within 20% of normal", "20 to 35% below", "35 to 50% below", "50 to 62% below", "More than 62% below"];

export const delayClass = (delay: number | null) => (delay === null ? null : Math.min(Math.max(delay, 0), 4));
export function rainClass(anomaly: number | null): number | null {
  if (anomaly === null) return null;
  const limits = [-20, -35, -50, -62];
  const index = limits.findIndex((limit) => anomaly >= limit);
  return index === -1 ? 4 : index;
}
