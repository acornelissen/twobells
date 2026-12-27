// "Around here": the trains on the line, drawn as a list of stations with
// each placed train between them (across the page where it is wide enough:
// the stations in a row, a marker per train on the rail and the trains
// listed under it), and the area map of train reports and live buses on
// your lines near your stops (GET /api/area). The map loads Leaflet only
// when opened; its markers and popups are DOM nodes, never strings (Leaflet
// would parse a string as HTML), and a list beside it says the same in words.

import { $, h, fill, setText, str, num, list, obj, openDialog, setUpDialog, focusKey, refocus, reduceMotion } from "./dom.js";
import { getJSON } from "./api.js";
import { age, now, parseAt } from "./time.js";
import { loadLeaflet, makeMap } from "./basemap.js";
import { busPin, roadLine } from "./map.js";
import { icon } from "./icons.js";
import { shows } from "./show.js";

const AREA_EVERY_MS = 25_000; // the summary asks for the area at most this often
const MAX_VEHICLES = 80;

let L = null;
let map = null;
let layers = null;
let markers = new Map(); // list index -> Leaflet marker
let area = null; // the last /api/area answer
let areaAsked = 0;
let request = 0;
let fitted = false;
let followArea = true;
let trainLocations = "";

const dialog = () => $("area-dialog");

// --- The line: stations in order, trains placed between them.

// One train's stations in calling order: before this station, this station, after.
function journeyNames(row, station) {
  const names = (points) => list(points).map((p) => str(obj(p)?.name)).filter(Boolean);
  return [...names(row.previous_points), station, ...names(row.calling_points)];
}

// Joins journeys into one line of stations. The longest leads; a station
// another journey adds goes in next to its neighbour there.
export function lineOf(journeys) {
  const sorted = journeys.filter((j) => j.length > 1).sort((a, b) => b.length - a.length);
  if (!sorted.length) return [];
  const line = [...new Set(sorted[0])];
  for (const journey of sorted.slice(1)) {
    const shared = journey.filter((name) => line.includes(name));
    // Run the same way as the line: reverse a journey whose shared stations go backwards.
    const ordered = shared.length > 1 && line.indexOf(shared[0]) > line.indexOf(shared[shared.length - 1])
      ? [...journey].reverse() : journey;
    ordered.forEach((name, i) => {
      if (line.includes(name)) return;
      const before = ordered.slice(0, i).reverse().find((n) => line.includes(n));
      const after = ordered.slice(i + 1).find((n) => line.includes(n));
      if (before !== undefined) line.splice(line.indexOf(before) + 1, 0, name);
      else if (after !== undefined) line.splice(line.indexOf(after), 0, name);
    });
  }
  return line;
}

// Where a train is on the line: { at: index } at a station, or
// { from, to } between two; null when it isn't on the line or not placed.
export function placeOnLine(row, line) {
  const strip = obj(obj(row.position)?.strip);
  const at = num(strip?.train_at);
  const stops = list(strip?.stops).map(str);
  if (!strip || at === null || stops.length < 2) return null;
  const i = Math.max(0, Math.min(Math.floor(at), stops.length - 1));
  const part = at - i;
  const here = line.indexOf(stops[i]);
  if (here < 0) return null;
  if (part < 0.05 || i === stops.length - 1) return { at: here };
  const next = line.indexOf(stops[i + 1]);
  if (next < 0) return null;
  if (part > 0.95) return { at: next };
  return { from: Math.min(here, next), to: Math.max(here, next) };
}

// The way a train at line position `index` is going: up or down the line,
// or left and right when it runs `across`; null when it leaves the line.
function arrow(row, line, index, across) {
  const towards = line.indexOf(str(row.destination));
  if (towards < 0) return null;
  const back = towards < index;
  return icon(across ? (back ? "arrow-left" : "arrow-right") : (back ? "arrow-up" : "arrow-down"));
}

// One train in the line, at line position `index`; the arrow points the way
// it is going, and the words say it too.
function trainItem(row, line, index, across = false) {
  const where = str(obj(row.position)?.where);
  return h("li", { class: "line-train" },
    h("span", { class: "glyph", "aria-hidden": "true" }, arrow(row, line, index, across)), " ",
    h("strong", {}, `${str(row.scheduled)} to ${str(row.destination)}`), where ? `: ${where}` : "");
}

// A train's marker on the rail across the page: its arrow and time, at line
// position `index` (x.5 between two stations). The list under the rail says it in words.
function trainMarker(row, line, index, stack) {
  const marker = h("span", { class: "line-marker" },
    h("span", { class: "glyph" }, arrow(row, line, index, true)), str(row.scheduled));
  marker.style.setProperty("--at", String(index));
  marker.style.setProperty("--stack", String(stack));
  return marker;
}

// Moves Manchester (the filter station) to the top when it's at the bottom.
function oriented(line, filterName) {
  if (filterName && line.indexOf(filterName) > line.length / 2) return [...line].reverse();
  return line;
}

export function renderLine(snapshot) {
  const trains = obj(snapshot.trains);
  const part = $("line-part");
  part.hidden = !trains;
  if (!trains) return;
  const station = str(trains.station) || "This station";
  const rows = list(trains.rows).filter(obj);
  const filterName = rows.flatMap((r) => list(r.calling_points)).map(obj).filter(Boolean)
    .find((p) => str(p.crs) && str(p.crs) === str(trains.filter))?.name;
  const line = oriented(lineOf(rows.map((r) => journeyNames(r, station))), str(filterName));
  const at = new Map(); // station index -> [rows]
  const between = new Map(); // "from" index of a stretch -> [rows]
  let placed = 0;
  for (const row of rows) {
    const where = placeOnLine(row, line);
    if (!where) continue;
    placed++;
    const bucket = where.at !== undefined ? at : between;
    const key = where.at !== undefined ? where.at : where.from;
    bucket.set(key, [...(bucket.get(key) || []), row]);
  }
  setText($("line-summary"), !line.length ? "The line shows once trains with calling points are listed."
    : placed ? `${placed} ${placed === 1 ? "train" : "trains"} placed on the line.`
      : "No live train positions right now.");
  const items = [];
  const along = []; // [row, line position] in line order, for the rail across the page
  line.forEach((name, i) => {
    const trainsHere = at.get(i) || [];
    items.push(h("li", { class: ["line-station", name === station ? "yours" : null] },
      h("span", { class: "line-label" },
        h("span", { class: "line-name" }, name), name === station ? h("span", { class: "cp-state" }, " (this station)") : null),
      trainsHere.length ? h("ul", { class: "line-trains" }, trainsHere.map((r) => trainItem(r, line, i))) : null));
    along.push(...trainsHere.map((r) => [r, i]));
    const moving = between.get(i) || [];
    if (moving.length && i + 1 < line.length) {
      items.push(h("li", { class: "line-between" },
        h("span", { class: "vh" }, `Between ${name} and ${line[i + 1]}: `),
        h("ul", { class: "line-trains" }, moving.map((r) => trainItem(r, line, i + 0.5)))));
      along.push(...moving.map((r) => [r, i + 0.5]));
    }
  });
  fill($("line-diagram"), items);
  // Across the page the names are slanted over the rail: room above it for
  // the longest and to the right of it for the last, by their lengths.
  const labels = line.map((name) => (name === station ? `${name} (this station)` : name));
  const track = $("line-track");
  track.style.setProperty("--stations", String(line.length));
  track.style.setProperty("--longest", String(Math.max(0, ...labels.map((l) => l.length))));
  track.style.setProperty("--last", String(labels.at(-1)?.length ?? 0));
  const stacked = new Map(); // line position -> markers there so far
  fill($("line-rail"), along.map(([r, index]) => {
    const stack = stacked.get(index) || 0;
    stacked.set(index, stack + 1);
    return trainMarker(r, line, index, stack);
  }));
  track.style.setProperty("--deepest", String(Math.max(1, ...stacked.values()) - 1));
  $("line-rail").hidden = !line.length;
  fill($("line-train-list"), along.map(([r, index]) => trainItem(r, line, index, true)));
}

// --- The area map.

function reported(vehicle) {
  const recorded = parseAt(vehicle.recorded_at);
  const seconds = recorded !== null ? (now() - recorded) / 1000 : num(vehicle.age_s);
  return seconds === null ? "" : `reported ${age(seconds)}`;
}

function trains(data) {
  const seconds = now() / 1000;
  return list(data?.trains).filter((t) => obj(t) && num(t.lat) !== null && num(t.lon) !== null
    && num(t.timestamp) !== null && t.timestamp <= seconds && seconds - t.timestamp < 300)
    .slice(0, 10).map((t) => ({ ...t, rail: true, line: str(t.headcode) }));
}

function vehicles(data) {
  return [...trains(data), ...buses(data)];
}

function buses(data) {
  return list(data?.vehicles).filter((v) => obj(v) && num(v.lat) !== null && num(v.lon) !== null)
    .slice(0, MAX_VEHICLES);
}

function describe(vehicle) {
  if (vehicle.rail) {
    return `Train ${vehicle.line} to ${str(vehicle.destination)}, last reported near ${str(vehicle.station)} ${age(now() / 1000 - vehicle.timestamp)}`;
  }
  const next = str(vehicle.next_stop);
  return [`${str(vehicle.line)} to ${str(vehicle.destination)}`, next ? `next stop ${next}` : "",
    reported(vehicle)].filter(Boolean).join(", ");
}

function summary(data) {
  if (Array.isArray(data?.trains)) {
    const n = trains(data).length;
    const b = buses(data).length;
    const rail = n ? `${n} ${n === 1 ? "train" : "trains"} reported in the last five minutes.` : "No recent train reports.";
    return Array.isArray(data.vehicles) ? `${rail} ${b} ${b === 1 ? "bus" : "buses"} nearby.` : rail;
  }
  const found = buses(data);
  if (!data) return "No live buses around your stops yet.";
  if (!found.length) return "No live buses on your lines around your stops right now.";
  return `${found.length} ${found.length === 1 ? "bus" : "buses"} on your lines around your stops.`;
}

// A train carries its headcode, a bus its line number as in map.js.
function vehicleIcon(vehicle) {
  if (vehicle.rail) return L.divIcon({
    html: h("span", { class: "rail-pin" }, vehicle.line),
    className: "area-marker", iconSize: [58, 28], iconAnchor: [29, 14],
  });
  return L.divIcon({
    html: busPin(num(vehicle.bearing), str(vehicle.line)),
    className: "area-marker", iconSize: [34, 34], iconAnchor: [17, 17],
  });
}

function ensureMap() {
  if (map) return;
  map = makeMap($("area-map"), { zoomControl: false });
  layers = L.layerGroup().addTo(map);
  map.on?.("dragstart zoomstart", () => { followArea = false; });
}

function fitAll() {
  if (!map || !area) return;
  const points = [...list(area.stops), ...vehicles(area)].filter(obj)
    .filter((p) => num(p.lat) !== null && num(p.lon) !== null).map((p) => [p.lat, p.lon]);
  const box = list(area.box).map(num);
  if (points.length > 1) map.fitBounds(points, { padding: [32, 32], maxZoom: 16, animate: false });
  else if (box.length === 4 && box.every((v) => v !== null)) map.fitBounds([[box[1], box[0]], [box[3], box[2]]], { animate: false });
  else if (points.length) map.setView(points[0], 14, { animate: false });
  followArea = true;
}

// Each marker's key, the same from one answer to the next while it is listed:
// /api/area has no ids, so its line, destination and place among the buses
// with both (they are sorted by line and destination).
function vehicleKeys(found) {
  const seen = new Map();
  return found.map((vehicle) => {
    const name = `${str(vehicle.line)}:${str(vehicle.destination)}`;
    const n = (seen.get(name) || 0) + 1;
    seen.set(name, n);
    return `area-${vehicle.rail ? "train" : "bus"}:${name}:${n}`;
  });
}

function drawMap() {
  // The vehicle whose popup is open keeps it open on its new marker.
  const found = vehicles(area);
  const keys = vehicleKeys(found);
  const opened = [...markers].find(([, marker]) => marker.isPopupOpen())?.[1].vehicleKey;
  layers.clearLayers();
  markers = new Map();
  for (const route of list(area.routes).filter(obj)) {
    // The road through the route's stops, straight where there is none.
    const road = roadLine(route.path);
    if (road.length > 1) L.polyline(road, { className: "area-route", interactive: false }).addTo(layers);
  }
  for (const stop of list(area.stops).filter(obj)) {
    if (num(stop.lat) === null || num(stop.lon) === null) continue;
    L.circleMarker([stop.lat, stop.lon], { className: "stop-yours", radius: 8 })
      .bindTooltip(h("span", {}, h("strong", {}, str(stop.name) || `Stop ${str(stop.label)}`)),
        { permanent: true, direction: "top", offset: [0, -6] })
      .addTo(layers);
  }
  found.forEach((vehicle, i) => {
    const marker = L.marker([vehicle.lat, vehicle.lon], {
      icon: vehicleIcon(vehicle), keyboard: false, zIndexOffset: vehicle.rail ? 1100 : 1000,
    })
      .bindPopup(h("span", {}, describe(vehicle)))
      .addTo(layers);
    marker.vehicleKey = keys[i];
    markers.set(i, marker);
    if (keys[i] === opened) marker.openPopup();
  });
}

// Shows one vehicle on the map, from its button in the list. The map is scrolled
// into view first: on a phone the list is below it, and nothing else would
// show that anything happened. A reader who asks for less motion gets a jump.
function showVehicle(i) {
  const marker = markers.get(i);
  if (!map || !marker) return;
  $("area-map").scrollIntoView({ block: "nearest", behavior: reduceMotion() ? "auto" : "smooth" });
  followArea = false;
  map.setView(marker.getLatLng(), Math.max(map.getZoom(), 16), { animate: !reduceMotion() });
  marker.openPopup();
}

// Drawn again with each snapshot while the map is open: a focused button
// keeps the focus, found again by its vehicle's key.
function drawList() {
  const found = vehicles(area);
  const keys = vehicleKeys(found);
  const key = focusKey();
  const rail = Array.isArray(area?.trains);
  const stops = list(area?.stops).length > 0;
  setText($("area-lines"), rail ? "Last reported positions" : "Buses on your lines");
  if ($("area-rail-note")) $("area-rail-note").hidden = !rail;
  if ($("area-stop-heading")) $("area-stop-heading").hidden = !stops;
  setText($("area-dialog-summary"), summary(area));
  fill($("area-vehicles"), found.map((vehicle, i) => h("li", {},
    h("span", {}, describe(vehicle)), " ",
    L ? h("button", { type: "button", class: "link", dataset: { focusKey: keys[i] }, on: { click: () => showVehicle(i) } },
      "Show on map", h("span", { class: "vh" }, `: ${str(vehicle.line)} to ${str(vehicle.destination)}`)) : null)));
  refocus(key);
  fill($("area-stops"), list(area?.stops).filter(obj).map((stop) =>
    h("li", {}, h("strong", {}, str(stop.name) || `Stop ${str(stop.label)}`))));
}

function show() {
  setText($("area-status"), area ? "" : "There's no area map yet: the buses haven't been checked, or there's no timetable.");
  drawList();
  if (!L || !area) return;
  $("area-map").hidden = false;
  ensureMap();
  map.invalidateSize();
  drawMap();
  const locations = trains(area).map((v) => v.station).sort().join("|");
  const refit = followArea && locations && locations !== trainLocations;
  trainLocations = locations;
  if ((!fitted || refit) && (vehicles(area).length || list(area.stops).length || list(area.box).length)) {
    fitAll();
    fitted = true;
  }
  $("area-map").hidden = !fitted;
}

async function fetchArea() {
  areaAsked = Date.now();
  const mine = ++request;
  try {
    const data = await getJSON("/api/area");
    if (mine === request) area = obj(data);
  } catch { /* keep the last one */ }
}

// The signal feed changes independently of the departure board.
export async function tickArea() {
  if (!dialog().open || !Array.isArray(area?.trains) || Date.now() - areaAsked < 10000) return;
  await fetchArea();
  setText($("area-summary"), summary(area));
  if (dialog().open) show();
}

export function setUpArea() {
  setUpDialog(dialog(), () => { $("osm-credit").hidden = true; });
  $("area-open").addEventListener("click", (event) => openArea(event.currentTarget));
  $("area-zoom-in").addEventListener("click", () => map && map.zoomIn(1, { animate: !reduceMotion() }));
  $("area-zoom-out").addEventListener("click", () => map && map.zoomOut(1, { animate: !reduceMotion() }));
  $("area-fit").addEventListener("click", fitAll);
}

async function openArea(opener) {
  fitted = false;
  setText($("area-status"), "Loading the map…");
  $("osm-credit").hidden = false;
  openDialog(dialog(), opener);
  try {
    const [, module] = await Promise.all([fetchArea(), loadLeaflet()]);
    L = module;
    show();
  } catch {
    setText($("area-status"), "The map couldn't be loaded. Try again in a moment.");
    drawList();
  }
}

// --- Timetable changes: "New 341 timetable from Sun 25 Oct".

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// "Sun 25 Oct", with "tomorrow" when it is; "" for anything but YYYY-MM-DD.
export function dayText(day, today) {
  const m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(str(day));
  if (!m) return "";
  const at = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  const words = `${DAYS[at.getUTCDay()]} ${at.getUTCDate()} ${MONTHS[at.getUTCMonth()]}`;
  const t = /^(\d{4})-(\d\d)-(\d\d)/.exec(str(today));
  const tomorrow = t && new Date(Date.UTC(Number(t[1]), Number(t[2]) - 1, Number(t[3]) + 1)).getTime() === at.getTime();
  return tomorrow ? `tomorrow, ${words}` : words;
}

export function renderChanges(snapshot) {
  const el = $("timetable-changes");
  const changes = list(snapshot.timetable_changes).filter(obj)
    .map((c) => [str(c.line), dayText(c.from, snapshot.generated_at)]).filter(([line, day]) => line && day);
  el.hidden = !changes.length;
  fill(el, changes.map(([line, day]) => h("li", {},
    h("span", { class: "glyph", "aria-hidden": "true" }, icon("info")), " ", `New ${line} timetable from ${day}.`)));
}

// Called with each snapshot: the line, the summary, and the open map.
// Left out by the settings (show.js), none of it is drawn or fetched; the
// bus timetable changes, in the buses section, still are.
export async function renderArea(snapshot) {
  renderChanges(snapshot);
  const section = $("area");
  if (!shows("area_map")) {
    section.hidden = true;
    return;
  }
  renderLine(snapshot);
  section.hidden = !obj(snapshot.trains) && !obj(snapshot.buses) && !snapshot.train_map;
  const rail = snapshot.train_map === true;
  const hasBuses = !!obj(snapshot.buses);
  $("area-buses").hidden = !hasBuses && !rail;
  if (!hasBuses && !rail) return;
  setText($("area-nearby"), rail ? (hasBuses ? "Trains and buses nearby" : "Trains nearby") : "Buses nearby");
  if (dialog().open || Date.now() - areaAsked > AREA_EVERY_MS) await fetchArea();
  setText($("area-summary"), summary(area));
  if (dialog().open) show();
}
