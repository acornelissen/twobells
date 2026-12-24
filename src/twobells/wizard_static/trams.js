// The tram stops step: Manchester's Metrolink, or London's Underground, DLR,
// trams, cable car or river buses (whose times come live from TfL). It lists
// those near home, and finds any of them by name, for those who want trams
// they don't live near. They come from lists bundled with the app, so
// finding them sends home nowhere. Each ticked stop gets a label on the
// board, T then U, V and W, in the order listed.

import { $, h, fill, str, num, list, obj } from "../dashboard_static/dom.js";
import { call } from "./api.js";
import { note, refuse, say, setError, shout } from "./say.js";
import { distance, homeKey, state } from "./state.js";
import { go, numberSteps, once } from "./steps.js";
import { enterWalk } from "./walk.js";

// A Metrolink stop's code, or TfL's for a London one.
const METROLINK = /^9400ZZMA[A-Z]{3}$/;
const LONDON = /^(?:940GZZ(?:LU|DL|CR|AL)[A-Z]{3}|930G[A-Z]{3,4})$/;
export const TRAM_CODE = { test: (code) => METROLINK.test(code) || LONDON.test(code) };
// What each kind of stop is called after its name; a pier's name says so.
const NOUNS = {
  metrolink: " tram stop", tube: " Underground station", dlr: " DLR station", tram: " tram stop",
  "cable-car": " cable car station", "river-bus": "",
};
export const tramKind = (kind) => (Object.hasOwn(NOUNS, str(kind)) ? kind : "metrolink");
const LABELS = ["T", "U", "V", "W"];
export const MAX_TRAMS = LABELS.length;

const ticked = () => state.trams.filter((stop) => state.tramsTicked.has(stop.code));

// The tram stops near home, once for each home; and today's, so a stop
// chosen before is listed even when it isn't among the nearest. Those found
// by name and ticked stay too.
async function findTrams(current) {
  if (state.tramsFor === homeKey()) return;
  const kept = state.trams.filter((stop) => stop.found && state.tramsTicked.has(stop.code));
  let nearby = [];
  if (state.home) {
    const data = await call("trams", { lat: state.home.lat, lon: state.home.lon });
    if (!current()) return;
    nearby = list(data.trams).map(obj)
      .filter((s) => s && TRAM_CODE.test(str(s.code)))
      .map((s) => ({ code: s.code, name: str(s.name) || s.code, kind: tramKind(s.kind), distance_m: num(s.distance_m) }));
  }
  state.trams = nearby;
  for (const saved of state.saved.trams) {
    if (!state.trams.some((stop) => stop.code === saved.code)) {
      state.trams.push({ code: saved.code, name: saved.name || saved.code, kind: tramKind(saved.kind), distance_m: null });
    }
  }
  for (const stop of kept) if (!state.trams.some((s) => s.code === stop.code)) state.trams.push(stop);
  state.tramsFor = homeKey();
}

// The step's words for the stops near home: Manchester's, London's, both, or none.
function sayWhere() {
  const near = state.trams.filter((stop) => !stop.found);
  const london = near.some((stop) => LONDON.test(stop.code));
  const metrolink = near.some((stop) => METROLINK.test(stop.code));
  const [legend, hint] = !near.length
    ? ["Tram stops", "There are no tram stops near home. To show trams all the same, find Manchester Metrolink "
      + "or London stops by name below, up to 4; or go on with none."]
    : london && !metrolink
    ? ["London stops near home", "Home is near London's Underground, DLR, trams or river buses. Tick the stations "
      + "and piers you use, up to 4, or none. Their times come live from TfL."]
    : london
      ? ["Stops near home", "Tick the stops you use, up to 4, all Metrolink or all London, or none."]
      : ["Metrolink stops near home", "Home is near Manchester's Metrolink. Tick the tram stops you use, up to 4, "
        + "or none for no trams. Tram times come from TfGM's timetable, as live tram times aren't open to new users."];
  $("trams-legend").textContent = legend;
  $("trams-hint").textContent = hint;
}

// Stops found by name, added to those listed. Ticked ones stay; the last
// search's unticked ones make way for this one's.
async function findByName(event) {
  event.preventDefault();
  const query = $("trams-query").value.trim();
  setError("trams-query", "");
  if (query.length < 2) return refuse("trams-query", "Type at least 2 letters of the stop's name.");
  await once(event.submitter || $("trams-find").querySelector("button"), async () => {
    const attempt = lookup;
    let found = [];
    try {
      const data = await call("trams", { lat: state.home.lat, lon: state.home.lon, query });
      if (attempt !== lookup || state.step !== "trams") return;
      found = list(data.trams).map(obj).filter((s) => s && TRAM_CODE.test(str(s.code)));
    } catch (error) {
      if (attempt !== lookup || state.step !== "trams") return;
      refuse("trams-query", error.message);
      shout(error.message);
      return;
    }
    if (!found.length) {
      refuse("trams-query", "No Metrolink or London stop has that in its name.");
      return;
    }
    state.trams = state.trams.filter((stop) => !stop.found || state.tramsTicked.has(stop.code));
    for (const s of found) {
      if (state.trams.some((stop) => stop.code === s.code)) continue;
      state.trams.push({ code: s.code, name: str(s.name) || s.code, kind: tramKind(s.kind), distance_m: num(s.distance_m),
                         found: true });
    }
    drawTrams();
    // Focus on the first found, which may have been listed already.
    const box = $(`tram-${state.trams.findIndex((stop) => stop.code === found[0].code)}`);
    say(`${found.length} ${found.length === 1 ? "stop" : "stops"} found and listed.`);
    if (box) box.focus();
  });
  return true;
}

function drawTrams() {
  $("trams-set").hidden = !state.trams.length;
  fill($("trams-list"), state.trams.map((stop, i) => {
    const id = `tram-${i}`;
    const about = stop.distance_m === null ? "One of your stops now" : `${distance(stop.distance_m)} away`;
    const box = h("input", {
      type: "checkbox", id, value: stop.code, checked: state.tramsTicked.has(stop.code), "aria-describedby": `${id}-about`,
    });
    box.addEventListener("change", () => {
      setError("trams", "");
      if (box.checked && state.tramsTicked.size >= MAX_TRAMS) {
        box.checked = false;
        setError("trams", `Pick at most ${MAX_TRAMS} tram stops.`);
        shout(`Pick at most ${MAX_TRAMS} tram stops.`);
        return;
      }
      if (box.checked) state.tramsTicked.add(stop.code);
      else state.tramsTicked.delete(stop.code);
    });
    return h("li", { class: "stop" },
      h("div", { class: "option" }, box, h("label", { for: id }, `${stop.name}${NOUNS[stop.kind]}`)),
      h("p", { class: "hint about", id: `${id}-about` }, `${about}.`));
  }));
}

function enterTrams() {
  go("trams");
  sayWhere();
  drawTrams();
}

let lookup = 0;

// After the bus stops: the tram step, else, where the bundled lists can't be
// read, on to the walk times. With nothing picked yet (no station, no stops),
// there must be tram stops to pick from: false, and why, if there are none.
export async function afterStops(nothingYet) {
  const from = state.step;
  const home = homeKey();
  const attempt = ++lookup;
  const current = () => lookup === attempt && state.step === from && homeKey() === home;
  state.askTrams = true;
  try {
    await findTrams(current);
    if (!current()) return true;
  } catch (error) {
    if (!current()) return true;
    if (state.saved.trams.length) {
      // A failed lookup does not mean the person chose to remove their stops.
      state.keepTrams = true;
      $("trams-hint").textContent = error.message + " Retry, or continue with your saved stops and walk times.";
      $("trams-set").hidden = true;
      $("trams-find").hidden = true;
      $("trams-retry").hidden = false;
      numberSteps();
      go("trams");
      return true;
    }
    note("stops-status", `${error.message} Tram stops aren't offered.`);
    state.trams = [];
    state.tramsFor = "";
    state.askTrams = false;
  }
  numberSteps();
  if (!state.askTrams) {
    state.chosenTrams = [];
    if (nothingYet) return false;
    enterWalk();
    return true;
  }
  state.keepTrams = false;
  $("trams-retry").hidden = true;
  $("trams-find").hidden = false;
  enterTrams();
  return true;
}

function leaveTrams() {
  setError("trams", "");
  setError("trams-query", "");
  if (state.keepTrams) {
    state.chosenTrams = state.saved.trams;
    enterWalk();
    return true;
  }
  const chosen = ticked().map((stop, i) => ({
    label: LABELS[i], code: stop.code, name: stop.name, kind: stop.kind, place: `${stop.name}${NOUNS[stop.kind]}`,
  }));
  if (new Set(chosen.map((stop) => LONDON.test(stop.code))).size > 1) {
    const first = $("trams-list").querySelector("input");
    return refuse("trams", "Pick Metrolink stops or London ones, not both.", first || $("trams-heading"));
  }
  if (!chosen.length && !state.station && !state.chosen.length) {
    const why = `Pick at least one: with no station, bus stops or tram stops, the ${state.noun} has nothing to show.`;
    // With none listed, the list is hidden: the error goes by the search.
    if (!state.trams.length) return refuse("trams-query", why);
    return refuse("trams", why, $("trams-list").querySelector("input"));
  }
  state.chosenTrams = chosen;
  say(chosen.length ? `${chosen.length} tram ${chosen.length === 1 ? "stop" : "stops"} picked.` : "No trams.");
  enterWalk();
  return true;
}

export function setUpTrams() {
  $("trams-retry").addEventListener("click", (event) => once(event.currentTarget, () => afterStops(false)));
  $("trams-find").addEventListener("submit", findByName);
  $("trams-next").addEventListener("click", leaveTrams);
}
