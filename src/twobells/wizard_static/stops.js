// Step 3: bus stops.

import { $, h, fill, str, num, list, obj, vh } from "../dashboard_static/dom.js";
import { call } from "./api.js";
import { L, addHome, fit, isOpen, mapFor, pin, setUpMapToggle } from "./maps.js";
import { note, refuse, say, setError, shout } from "./say.js";
import { distance, homeKey, state, stopName } from "./state.js";
import { go, once } from "./steps.js";
import { afterStops } from "./trams.js";
import { enterWalk } from "./walk.js";

const LABEL = /^[A-Za-z0-9]{1,3}$/;
const ATCO = /^[0-9]{3}[0-9A-Za-z]{1,9}$/;
const SPARE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("");
const MAX_STOPS = 10;
const BEARINGS = {
  N: "north", NE: "north-east", E: "east", SE: "south-east",
  S: "south", SW: "south-west", W: "west", NW: "north-west",
};

function tickedCount() {
  return $("stops-list").querySelectorAll('input[type="checkbox"]:checked').length;
}

function toggleStop(stop, checkbox) {
  if (checkbox.checked && tickedCount() > MAX_STOPS) {
    checkbox.checked = false;
    setError("stops", `Pick at most ${MAX_STOPS} stops.`);
    shout(`Pick at most ${MAX_STOPS} stops.`);
    return;
  }
  setError("stops", "");
  if (checkbox.checked) state.labels.set(stop.atco, state.labels.get(stop.atco) || stop.label);
  else state.labels.delete(stop.atco);
  $(`${checkbox.id}-label-box`).hidden = !checkbox.checked;
  if (isOpen("stops")) drawStopsMap();
}

function drawStops() {
  fill($("stops-list"), state.stops.map((stop, i) => {
    const id = `stop-${i}`;
    const ticked = state.labels.has(stop.atco);
    const about = [stop.distance_m === null ? "One of your stops now" : `${distance(stop.distance_m)} away`];
    if (BEARINGS[stop.bearing]) about.push(`buses head ${BEARINGS[stop.bearing]}`);
    const checkbox = h("input", { type: "checkbox", id, value: stop.atco, checked: ticked, "aria-describedby": `${id}-about` });
    const label = h("input", {
      id: `${id}-label`, type: "text", class: "short", maxlength: 3, autocomplete: "off", spellcheck: "false",
      value: state.labels.get(stop.atco) || stop.label, "aria-describedby": `${id}-label-hint ${id}-label-error`,
      on: {
        input: (event) => {
          state.labels.set(stop.atco, event.currentTarget.value.trim());
          setError(`${id}-label`, ""); // checked again on Next
        },
      },
    });
    checkbox.addEventListener("change", () => toggleStop(stop, checkbox));
    return h("li", { class: "stop" },
      h("div", { class: "option" }, checkbox,
        h("label", { for: id }, h("span", { class: "num" }, `${i + 1}.`), ` ${stopName(stop)}`)),
      h("p", { class: "hint about", id: `${id}-about` }, `${about.join(", ")}.`),
      h("div", { class: "field nested", id: `${id}-label-box`, hidden: !ticked },
        h("label", { for: `${id}-label` }, `Label on the ${state.noun}`, vh(` for ${stopName(stop)}`)),
        h("p", { class: "hint", id: `${id}-label-hint` }, "1 to 3 letters or digits."),
        h("p", { class: "error", id: `${id}-label-error`, hidden: true }),
        label));
  }));
  if (isOpen("stops")) drawStopsMap();
}

function drawStopsMap() {
  const { layer } = mapFor("stops");
  layer.clearLayers();
  addHome(layer);
  const points = state.home ? [[state.home.lat, state.home.lon]] : [];
  state.stops.forEach((stop, i) => {
    if (stop.lat === null) return; // a shortcut's stop not found near home: in the list only
    points.push([stop.lat, stop.lon]);
    const ticked = state.labels.has(stop.atco);
    L.marker([stop.lat, stop.lon], { icon: pin(String(i + 1), ticked ? "pin-chosen" : ""), keyboard: false })
      .bindTooltip(h("span", {}, `${i + 1}. ${stopName(stop)}${ticked ? " (ticked)" : ""}`), { direction: "top", offset: [0, -14] })
      .on("click", () => {
        const checkbox = $(`stop-${i}`);
        if (!checkbox) return;
        checkbox.checked = !checkbox.checked;
        toggleStop(stop, checkbox);
        say(`${stopName(stop)} ${checkbox.checked ? "ticked" : "unticked"}.`);
      })
      .addTo(layer);
  });
  fit("stops", points, 16);
}

// A shortcut lists today's stops even where they aren't among those found
// near home, so each can be kept: after the rest, with no place on the map.
function keepSavedStops() {
  for (const saved of state.saved.stops) {
    if (state.stops.some((stop) => stop.atco === saved.atco)) continue;
    state.stops.push({
      atco: saved.atco, name: saved.name || `Stop code ${saved.atco}`, indicator: saved.indicator, bearing: "",
      lat: null, lon: null, distance_m: null, label: saved.label,
    });
  }
}

// A stop as the server sends it, checked, or null.
function readStop(s) {
  if (!s || !ATCO.test(str(s.atco)) || num(s.lat) === null || num(s.lon) === null) return null;
  return {
    atco: s.atco, name: str(s.name), indicator: str(s.indicator), bearing: str(s.bearing),
    lat: s.lat, lon: s.lon, distance_m: num(s.distance_m), label: LABEL.test(str(s.label)) ? s.label : "",
  };
}

async function findStops() {
  note("stops-status", "Finding the bus stops near home. This downloads your area's stop list and can take a minute…");
  say("Finding the bus stops near home. This can take a minute.");
  try {
    const data = await call("stops", { lat: state.home.lat, lon: state.home.lon });
    state.stops = list(data.stops).map(obj).map(readStop).filter(Boolean);
    state.stopsFor = homeKey();
    note("stops-status", state.stops.length ? "" : `No bus stops within a kilometre. Carry on for a ${state.noun} with trains only.`);
    say(state.stops.length ? `${state.stops.length} bus stops found.` : "No bus stops found nearby.");
  } catch (error) {
    note("stops-status", `${error.message} Go back and forward to try again, or carry on without buses.`);
    shout(error.message);
  }
}

// A stop added by its code, from wherever it is: listed and ticked as any
// other, within the same limit, with a label no stop listed has; one listed
// already is ticked instead. The server checks the code and says why not:
// its words go by the box and are said at once, as focus may already be there.
async function addByCode(event) {
  event.preventDefault();
  const input = $("stops-code");
  const code = input.value.trim();
  // Not while the list is being found: it is drawn afresh when it lands, and a stop added before would go.
  if ($("stops-find").hidden) return false;
  setError("stops-code", "");
  if (!code) return refuseCode("Type the stop's code first.");
  const home = homeKey();
  await once(event.submitter || $("stops-find").querySelector("button"), async () => {
    let found = null;
    try {
      const data = await call("stop", { code, lat: state.home.lat, lon: state.home.lon });
      found = readStop(obj(data.stop));
    } catch (error) {
      refuseCode(error.message);
      return;
    }
    // Home changed while it was looked for: its distance is from the old one, and so is the list.
    if (homeKey() !== home) return;
    if (!found) {
      refuseCode(`The ${state.noun} sent a stop that doesn't fit. Try again.`);
      return;
    }
    input.value = "";
    listFound(found);
  });
  return true;
}

function refuseCode(why) {
  shout(why);
  return refuse("stops-code", why);
}

function listFound(found) {
  let i = state.stops.findIndex((stop) => stop.atco === found.atco);
  const listed = i >= 0;
  if (!listed) {
    const taken = new Set(state.stops.map((stop) => (state.labels.get(stop.atco) || stop.label).toUpperCase()));
    const label = found.label && !taken.has(found.label.toUpperCase()) ? found.label
      : SPARE.find((letter) => !taken.has(letter)) || "";
    state.stops.push({ ...found, label });
    i = state.stops.length - 1;
  } else if (state.stops[i].lat === null) {
    // One of today's stops, listed without a place: it has one now.
    Object.assign(state.stops[i], { ...found, label: state.stops[i].label });
  }
  const stop = state.stops[i];
  const ticked = state.labels.has(stop.atco) || tickedCount() < MAX_STOPS;
  if (ticked) state.labels.set(stop.atco, state.labels.get(stop.atco) || stop.label);
  const full = `Pick at most ${MAX_STOPS} stops: untick one to tick this one.`;
  setError("stops", ticked ? "" : full);
  drawStops();
  const where = stop.distance_m === null ? "" : `, ${distance(stop.distance_m)} away`;
  const said = listed ? `${stopName(stop)} is listed already, as number ${i + 1}` : `${stopName(stop)} added as number ${i + 1}${where}`;
  if (ticked) say(`${said}, and ticked.`);
  else shout(`${said}. ${full}`);
  $(`stop-${i}`).focus();
}

export async function enterStops() {
  go("stops");
  $("stops-near").hidden = !(state.only && state.home);
  // Without home, a stop's distance can't be said, nor its areas looked in.
  $("stops-find").hidden = !state.home;
  if (state.home && state.stopsFor === homeKey()) return;
  state.stops = [];
  fill($("stops-list"));
  // The code box comes with the list: a stop added while it was on its way would be drawn over.
  $("stops-find").hidden = true;
  if (state.home) {
    await findStops();
    $("stops-find").hidden = false;
  } else note("stops-status", "Home isn't saved, so only your stops now are listed. To find others, run the full setup.");
  if (state.only) keepSavedStops();
  // Today's stops ticked, with their labels, wherever they are listed.
  state.labels = new Map(state.saved.stops.filter((saved) => state.stops.some((stop) => stop.atco === saved.atco))
    .map((saved) => [saved.atco, saved.label]));
  drawStops();
}

async function leaveStops(button) {
  setError("stops", "");
  const chosen = [];
  const seen = new Set();
  for (const [i, stop] of state.stops.entries()) {
    if (!state.labels.has(stop.atco)) continue;
    const field = `stop-${i}-label`;
    const label = $(field).value.trim();
    setError(field, "");
    if (!LABEL.test(label)) return refuse(field, "Use 1 to 3 letters or digits, like A.");
    if (seen.has(label.toUpperCase())) return refuse(field, "Another stop has this label; give each its own.");
    seen.add(label.toUpperCase());
    chosen.push({ label, atco: stop.atco, name: stop.name, indicator: stop.indicator });
  }
  if (chosen.length > MAX_STOPS) return refuse("stops", `Pick at most ${MAX_STOPS} stops.`, $("stops-list").querySelector("input"));
  state.chosen = chosen;
  if (state.only) {
    if (!chosen.length && !state.station && !state.saved.trams.length) return refuseNoStops();
    enterWalk(); // a shortcut leaves the trams as they are
    return true;
  }
  // Tram stops next, where home is near some; with nothing picked yet, there must be.
  let went = true;
  await once(button, async () => { went = await afterStops(!chosen.length && !state.station); });
  return went || refuseNoStops();
}

function refuseNoStops() {
  const first = $("stops-list").querySelector("input");
  return refuse("stops", `Pick at least one stop: with no station and no stops, the ${state.noun} has nothing to show.`,
    first || $("stops-heading"));
}

export function setUpStops() {
  setUpMapToggle("stops", drawStopsMap);
  $("stops-find").addEventListener("submit", addByCode);
  $("stops-next").addEventListener("click", (event) => leaveStops(event.currentTarget));
}
