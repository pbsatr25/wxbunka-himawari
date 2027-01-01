"use strict";

const { rain, cloud, regencies, provinces } = window.JAVA;
const $ = (id) => document.getElementById(id);
const format = (value, digits = 0) => value.toLocaleString("id-ID", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const monthName = (month) => new Date(`${month}-15`).toLocaleDateString("id-ID", { month: "long", year: "numeric" });
const escape = (text) => text.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);

// Class limits and colours per layer; the lightest colour is below the first limit.
const LAYERS = {
  rain: {
    subtitle: `Jumlah hujan selama ${monthName(rain.month)}. Pilih kabupaten di peta untuk melihat rinciannya.`,
    legend: `Hujan ${monthName(rain.month)} (mm)`, limits: [50, 100, 150, 200, 250],
    colors: ["#f5f9fc", "#cfe2f3", "#93bfe3", "#4f93cb", "#1f66a8", "#0c3a70"],
    value: (code) => rain.values[code].total, text: (value) => `${format(value)} mm`, most: "Paling basah", least: "Paling kering",
  },
  cloud: {
    subtitle: `Rata-rata luas yang tertutup awan badai selama ${monthName(cloud.month)}. Pilih kabupaten di peta untuk melihat rinciannya.`,
    legend: `Luas tertutup awan badai, ${monthName(cloud.month)} (%)`, limits: [4, 5, 6, 7, 8],
    colors: ["#fbf8fd", "#e3d3ee", "#c3a3da", "#9a6dc0", "#70409e", "#43186e"],
    value: (code) => cloud.values[code].average, text: (value) => `${format(value, 1)}%`, most: "Paling sering tertutup awan badai", least: "Paling jarang",
  },
};
const places = regencies.features.map((feature) => feature.properties);
const byCode = new Map(places.map((place) => [place.code, place]));
for (const layer of Object.values(LAYERS)) {
  layer.ranked = [...places].sort((a, b) => layer.value(b.code) - layer.value(a.code));
  layer.median = layer.value(layer.ranked[Math.floor(places.length / 2)].code);
}
// One scale for all regencies, so that the bars can be compared when switching.
const DAILY_MAX = Object.fromEntries([["rain", rain], ["cloud", cloud]].map(([name, block]) => [name, Math.max(...Object.values(block.values).flatMap((entry) => entry.daily))]));
const HOURLY_MAX = Math.max(...Object.values(cloud.values).flatMap((entry) => entry.hourly));

let active = "rain";
let selected = null;
let map = null;

/* ---------- Detail panel ---------- */

function dailyChart(title, name, month, values, text) {
  const short = new Date(`${month}-15`).toLocaleDateString("id-ID", { month: "short" });
  const date = (i) => `${i + 1} ${short}`;
  const top = values.reduce((best, value, i) => (value !== null && (best < 0 || value > values[best]) ? i : best), -1);
  const summary = values[top] > 0 ? `Tertinggi ${date(top)}: ${text(values[top])}` : "Tidak ada";
  const bars = values.map((value, i) => {
    const label = `${date(i)}: ${value === null ? "tidak ada data" : text(value)}`;
    return `<div class="bar${value === null ? " none" : ""}" data-label="${label}"><i style="--h:${value ? Math.max(2, (100 * value) / DAILY_MAX[name]) : 0}%"></i></div>`;
  }).join("");
  return `<div class="chart"><div class="chart-head"><h3>${title}</h3><output data-rest="${summary}">${summary}</output></div>
    <div class="bars" role="img" aria-label="${title}. ${summary}">${bars}</div>
    <div class="axis"><span>1</span><span>${Math.ceil(values.length / 2)}</span><span>${values.length}</span></div></div>`;
}

function hourChart(title, values) {
  const columns = values.map((value, i) => `<div><b>${format(value, 1)}%</b><i style="--h:${value / HOURLY_MAX}"></i><span>${String(cloud.hours[i]).padStart(2, "0")}.00</span></div>`);
  return `<div class="chart"><h3>${title}</h3><div class="hours">${columns.join("")}</div></div>`;
}

const rankLine = (layer, code, word) => {
  const rank = layer.ranked.findIndex((place) => place.code === code) + 1;
  return `${word} ke-${rank} dari ${places.length} kabupaten dan kota. Nilai tengahnya ${layer.text(layer.median)}.`;
};

function regencyDetail(place) {
  const wet = rain.values[place.code];
  const storm = cloud.values[place.code];
  const time = new Date(storm.coldest_time);
  return `<h2>${escape(place.name)}</h2><p>${escape(place.province)}</p><button type="button" class="back" data-code="">Kembali ke seluruh Jawa</button>
    <section class="measure rain"><p class="figure">${format(wet.total)} mm <small>hujan, ${monthName(rain.month)}</small></p>
      <p class="soft">${rankLine(LAYERS.rain, place.code, "Terbasah")}</p>
      ${dailyChart("Hujan per hari", "rain", rain.month, wet.daily, (value) => `${format(value, 1)} mm`)}</section>
    <section class="measure cloud"><p class="figure">${format(storm.average, 1)}% <small>tertutup awan badai, ${monthName(cloud.month)}</small></p>
      <p class="soft">${rankLine(LAYERS.cloud, place.code, "Tertinggi")}</p>
      ${dailyChart("Awan badai per hari", "cloud", cloud.month, storm.daily, LAYERS.cloud.text)}
      ${hourChart("Menurut jam (WIB)", storm.hourly)}
      <p class="soft chart">Puncak awan terdingin ${format(storm.coldest_c).replace("-", "−")} °C, pada ${time.getDate()} ${time.toLocaleDateString("id-ID", { month: "long" })} jam ${String(time.getHours()).padStart(2, "0")}.00 WIB.</p></section>`;
}

function javaDetail() {
  const layer = LAYERS[active];
  const list = (items) => `<ol class="ranking">${items.map((place) => `<li><button type="button" data-code="${place.code}">${escape(place.name)}<b>${layer.text(layer.value(place.code))}</b></button></li>`).join("")}</ol>`;
  const entries = Object.values(cloud.values);
  const hourly = cloud.hours.map((_, i) => entries.reduce((sum, entry) => sum + entry.hourly[i], 0) / entries.length);
  return `<h2>Seluruh Jawa</h2><p>${places.length} kabupaten dan kota</p>
    <section class="measure"><h3>${layer.most}</h3>${list(layer.ranked.slice(0, 5))}</section>
    <section class="measure"><h3>${layer.least}</h3>${list(layer.ranked.slice(-3).reverse())}</section>
    ${active === "cloud" ? `<section class="measure cloud">${hourChart("Luas awan badai menurut jam (WIB)", hourly)}<p class="soft chart">Rata-rata semua kabupaten dan kota, ${monthName(cloud.month)}. Satelit hanya dipakai pada empat jam ini.</p></section>` : ""}`;
}

/* ---------- State ---------- */

function renderPanel() {
  $("detail").innerHTML = selected ? regencyDetail(byCode.get(selected)) : javaDetail();
  $("pick").value = selected ?? "";
}

function select(code, move = false) {
  const before = selected;
  selected = code || null;
  renderPanel();
  if (!map) return;
  map.setFilter("selected", ["==", ["get", "code"], selected ?? 0]);
  if (move && selected) {
    const box = new maplibregl.LngLatBounds();
    const walk = (part) => (typeof part[0] === "number" ? box.extend(part) : part.forEach(walk));
    walk(regencies.features.find((feature) => feature.id === selected).geometry.coordinates);
    map.fitBounds(box, { padding: 60, maxZoom: 8.5 });
  } else if (before && !selected) {
    map.fitBounds(HOME, { padding: 12 });
  }
}

const fill = (layer) => ["step", ["get", active], layer.colors[0], ...layer.limits.flatMap((limit, i) => [limit, layer.colors[i + 1]])];

function showLayer(name) {
  active = name;
  const layer = LAYERS[name];
  document.body.dataset.layer = name;
  $("subtitle").textContent = layer.subtitle;
  const labels = [`< ${layer.limits[0]}`, ...layer.limits.slice(1).map((limit, i) => `${layer.limits[i]}–${limit}`), `≥ ${layer.limits.at(-1)}`];
  $("legend").innerHTML = `<p>${layer.legend}</p><ol>${labels.map((label, i) => `<li style="--swatch:${layer.colors[i]}">${label.replace("<", "&lt;")}</li>`).join("")}</ol>`;
  $("rows").innerHTML = layer.ranked.map((place) => `<tr><td><button type="button" data-code="${place.code}">${escape(place.name)}</button></td><td>${escape(place.province)}</td><td class="number">${format(rain.values[place.code].total)}</td><td class="number">${format(cloud.values[place.code].average, 1)}</td></tr>`).join("");
  for (const key of Object.keys(LAYERS)) $(`head-${key}`).ariaSort = key === name ? "descending" : null;
  if (!selected) renderPanel();
  if (map?.getLayer("regencies")) map.setPaintProperty("regencies", "fill-color", fill(layer));
}

/* ---------- Map ---------- */

const HOME = [[105.0, -8.85], [114.75, -5.45]];
const CITIES = [["Jakarta", 106.83, -6.2], ["Bandung", 107.61, -6.92, "minor"], ["Semarang", 110.42, -6.98], ["Yogyakarta", 110.37, -7.8, "minor"], ["Surabaya", 112.74, -7.25]];
const WATERS = [["Laut Jawa", 109.4, -6.1], ["Samudra Hindia", 108.9, -8.5]];

function label(className, text, lngLat, offset) {
  const element = document.createElement("div");
  element.className = className;
  element.textContent = text;
  element.ariaHidden = "true";
  new maplibregl.Marker({ element, anchor: className === "water" ? "center" : "left", offset }).setLngLat(lngLat).addTo(map);
}

function startMap() {
  for (const { properties } of regencies.features) {
    properties.rain = LAYERS.rain.value(properties.code);
    properties.cloud = LAYERS.cloud.value(properties.code);
  }
  map = new maplibregl.Map({
    container: "map", bounds: HOME, fitBoundsOptions: { padding: 12 }, maxBounds: [[101, -12], [119, -2]], maxZoom: 11,
    cooperativeGestures: true, dragRotate: false, pitchWithRotate: false, attributionControl: false,
    locale: { "CooperativeGesturesHandler.WindowsHelpText": "Tekan Ctrl sambil menggulir untuk memperbesar peta", "CooperativeGesturesHandler.MacHelpText": "Tekan ⌘ sambil menggulir untuk memperbesar peta", "CooperativeGesturesHandler.MobileHelpText": "Pakai dua jari untuk menggeser peta", "NavigationControl.ZoomIn": "Perbesar", "NavigationControl.ZoomOut": "Perkecil" },
    style: { // no background layer: the page colour is the sea
      version: 8,
      sources: { regencies: { type: "geojson", data: regencies }, provinces: { type: "geojson", data: provinces } },
      layers: [
        { id: "regencies", type: "fill", source: "regencies", paint: { "fill-color": fill(LAYERS[active]) } },
        { id: "borders", type: "line", source: "regencies", paint: { "line-color": "#8aa4ab", "line-width": 0.6 } },
        { id: "provinces", type: "line", source: "provinces", paint: { "line-color": "#12313a", "line-width": 1.1 } },
        { id: "hover", type: "line", source: "regencies", filter: ["==", ["get", "code"], 0], paint: { "line-color": "#12313a", "line-width": 2.5 } },
        { id: "selected", type: "line", source: "regencies", filter: ["==", ["get", "code"], 0], layout: { "line-join": "round" }, paint: { "line-color": "#e8590c", "line-width": 3.5 } },
      ],
    },
  });
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
  for (const [text, lng, lat, extra = ""] of CITIES) label(`city ${extra}`.trim(), text, [lng, lat], [-3, 0]);
  for (const [text, lng, lat] of WATERS) label("water", text, [lng, lat]);

  const hover = (code) => map.setFilter("hover", ["==", ["get", "code"], code]);
  map.on("mousemove", "regencies", ({ features: [{ properties }], originalEvent }) => {
    map.getCanvas().style.cursor = "pointer";
    hover(properties.code);
    const tip = $("tip");
    tip.innerHTML = `<b>${escape(properties.name)}</b>${LAYERS[active].text(properties[active])}`;
    tip.hidden = false;
    tip.style.left = `${Math.min(originalEvent.clientX + 14, innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${Math.max(8, originalEvent.clientY - tip.offsetHeight - 10)}px`;
  });
  map.on("mouseleave", "regencies", () => { map.getCanvas().style.cursor = ""; hover(0); $("tip").hidden = true; });
  map.on("movestart", () => { $("tip").hidden = true; });
  map.on("click", (event) => select(map.queryRenderedFeatures(event.point, { layers: ["regencies"] })[0]?.properties.code));
}

/* ---------- Start ---------- */

for (const name of [...new Set(places.map((place) => place.province))]) {
  const group = document.createElement("optgroup");
  group.label = name;
  for (const place of places.filter((item) => item.province === name).sort((a, b) => a.name.localeCompare(b.name, "id"))) group.append(new Option(place.name, place.code));
  $("pick").append(group);
}
$("pick").addEventListener("change", ({ target }) => select(Number(target.value), true));
document.querySelectorAll("[name=layer]").forEach((input) => input.addEventListener("change", () => showLayer(input.value)));
document.addEventListener("click", ({ target }) => {
  const button = target.closest("button[data-code]");
  if (!button) return;
  const fromTable = button.closest("table");
  select(Number(button.dataset.code), true);
  if (fromTable) document.querySelector(".panel").scrollIntoView({ block: "nearest" });
});
// The line above a chart shows the bar under the pointer.
$("detail").addEventListener("pointerover", ({ target }) => {
  $("detail").querySelectorAll("output").forEach((output) => { output.textContent = output.dataset.rest; });
  const bar = target.closest(".bar");
  if (bar) bar.closest(".chart").querySelector("output").textContent = bar.dataset.label;
});

showLayer(document.querySelector("[name=layer]:checked").value);
try {
  startMap();
} catch (error) {
  console.error(error);
  map = null;
  $("map").classList.add("failed");
  $("map").textContent = "Peta tidak bisa dimuat. Periksa koneksi internet, lalu muat ulang halaman. Daftar dan tabel tetap bisa dipakai.";
}
