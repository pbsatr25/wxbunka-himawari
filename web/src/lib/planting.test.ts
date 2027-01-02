import assert from "node:assert/strict";
import { test } from "node:test";
import {
  advice, byRisk, countByStatus, dekadRange, dekadShort, delayText, displayName, fieldMessage, headline, isFarmArea, matchesSearch, nextDekad, onsetBoxes, rainClass, whatsappText,
  type Regency,
} from "./planting.ts";

const DEKADS = ["2026-11-D2", "2026-11-D3", "2026-12-D1", "2026-12-D2", "2026-12-D3", "2027-01-D1"];

function regency(changes: Partial<Regency> = {}): Regency {
  return {
    regency_id: "3404", name: "Sleman", province: "DI Yogyakarta", cropland_area_km2: null, planting_status: "false_start", wet_dekads_in_a_row: 2,
    onset_delay_dekads: 3, rain_since_oct1_mm: 250, normal_since_oct1_mm: 500, rainfall_anomaly_pct: -50, extreme_cloud_events_30d: 4, min_bt_b13_k: 204.2,
    dekad_history: [18, 65, 22, 30, 55, 61].map((rain_mm, index) => ({ dekad: DEKADS[index], rain_mm, normal_mm: 80, el_nino_2015_mm: 30, el_nino_2023_mm: 40 })),
    ...changes,
  };
}

test("dekads are written as date ranges", () => {
  assert.equal(dekadRange("2027-01-D1", "id", { year: true }), "1–10 Januari 2027");
  assert.equal(dekadRange("2024-02-D3"), "21–29 February");
  assert.equal(dekadRange("2026-12-D3", "id", { short: true }), "21–31 Des");
  assert.equal(dekadShort("2026-11-D2"), "Nov D2");
  assert.deepEqual(["2026-12-D3", "2027-01-D3", "2027-01-D1"].map(nextDekad), ["2027-01-D1", "2027-02-D1", "2027-01-D2"]);
});

test("the WhatsApp message follows the design", () => {
  assert.equal(
    whatsappText(fieldMessage(regency(), "id", true)),
    "Kab. Sleman, 1–10 Januari 2027\nWASPADA HUJAN PALSU. Jangan tanam dulu.\nSudah 2 dasarian basah. Jika 11–20 Januari hujan lagi minimal 50 mm, sawah siap tanam.\nData sementara CHIRPS, TaniJawa Watch",
  );
  for (const planting_status of ["delay_planting", "false_start", "transition_caution", "ready_to_plant", null] as const)
    for (const lang of ["id", "en"] as const)
      for (const wet_dekads_in_a_row of planting_status === "transition_caution" ? [1, 2] : planting_status === "ready_to_plant" ? [0, 3] : planting_status === "false_start" ? [0, 1, 2] : [0]) {
        const item = regency({ planting_status, wet_dekads_in_a_row });
        assert.doesNotMatch(whatsappText(fieldMessage(item, lang, false)) + advice(item), /undefined|null|NaN/);
      }
});

test("the onset boxes show what is still awaited", () => {
  assert.deepEqual(onsetBoxes(regency()), [{ dekad: "2026-12-D3", rain: 55 }, { dekad: "2027-01-D1", rain: 61 }, { dekad: "2027-01-D2", rain: null }]);
  assert.equal(onsetBoxes(regency({ planting_status: "delay_planting", wet_dekads_in_a_row: 0 })).filter((box) => box.rain === null).length, 3);
  assert.equal(onsetBoxes(regency({ planting_status: "ready_to_plant", wet_dekads_in_a_row: 5 })).every((box) => box.rain !== null), true);
});

test("search ignores the kind of regency", () => {
  const kab = regency(), city = regency({ name: "Kota Yogyakarta" });
  for (const query of ["sleman", "Kab. Sleman", "kab sleman", "kabupaten sleman", "SLE", ""]) assert.ok(matchesSearch(kab, query), query);
  assert.ok(matchesSearch(city, "yogya") && matchesSearch(city, "kota yogyakarta") && matchesSearch(kab, "yogyakarta"));
  assert.ok(!matchesSearch(kab, "kota sleman") && !matchesSearch(kab, "solo"));
  assert.equal(displayName({ name: "Kepulauan Seribu" }), "Kepulauan Seribu");
});

test("farming areas leave out the cities with little cropland", () => {
  assert.deepEqual([0.03, 26, 39.9, 40, 48, null].map((cropland_area_km2) => isFarmArea({ cropland_area_km2 })), [false, false, false, true, true, true]);
  assert.equal(headline([regency({ planting_status: "ready_to_plant" })], true, "farming regencies"), "1 of 1 farming regencies is ready to plant.");
});

test("ranking, classes and the sentence", () => {
  const list = [
    regency({ planting_status: "ready_to_plant", province: "West Java" }), regency({ planting_status: null }),
    regency({ rainfall_anomaly_pct: -40 }), regency({ rainfall_anomaly_pct: -70 }), regency({ planting_status: "delay_planting", rainfall_anomaly_pct: -10 }),
  ].sort(byRisk);
  assert.deepEqual(list.map((item) => item.planting_status), ["delay_planting", "false_start", "false_start", "ready_to_plant", null]);
  assert.equal(list[1].rainfall_anomaly_pct, -70);
  assert.equal(countByStatus(list).false_start, 2);
  assert.equal(headline(list), "1 of 4 regencies is ready to plant, most of them in West Java. None yet in DI Yogyakarta.");
  assert.deepEqual([5, -20, -20.1, -50, -62, -62.1, null].map(rainClass), [0, 0, 1, 2, 3, 4, null]);
  assert.deepEqual([1, 2, 0, -1, null].map(delayText), ["1 dekad late", "2 dekads late", "Not late", "1 dekad early", "Onset date unknown"]);
});
