// Row extras (docs/dashboard-api.md, "Row extras"): when a train or bus gets
// where it's going, the bus coming in to work a departure, and a calm warning
// for a bus due soon with no tracker. All feed text goes in as text; the
// words carry the meaning and colour only reinforces them.

import { h, vh, str, num, obj, setText } from "./dom.js";
import { age, now } from "./time.js";
import { icon } from "./icons.js";

const lowerFirst = (text) => text.charAt(0).toLowerCase() + text.slice(1);

function arrival(row) {
  const a = obj(row.arrives);
  const at = a ? str(a.at) : "";
  if (!at) return null;
  const name = str(a.name);
  return {
    at,
    // The place is only worth saying when it isn't the destination already shown.
    name: name && name !== str(row.destination) ? name : "",
    fullName: name || str(row.destination),
    minutes: num(a.minutes),
  };
}

// "arr 23:31 · 32 min" under the destination; read out in full words.
export function arrivesLine(row) {
  const a = arrival(row);
  if (!a) return null;
  const shown = `arr ${a.at}${a.name ? ` at ${a.name}` : ""}${a.minutes !== null ? ` · ${a.minutes} min` : ""}`;
  return h("span", { class: "sub arrives" }, h("span", { "aria-hidden": "true" }, shown), vh(arrivesWords(row)));
}

// "Arrives Manchester Piccadilly 23:31, a 32 minute journey."
function arrivesWords(row) {
  const a = arrival(row);
  if (!a) return "";
  const journey = a.minutes !== null ? `, a ${a.minutes} minute journey` : "";
  return `Arrives ${a.fullName ? `${a.fullName} ` : ""}${a.at}${journey}.`;
}

// For the dialogs' facts: "23:31 at Manchester Piccadilly (32 min journey)".
export function arrivesFact(row) {
  const a = arrival(row);
  if (!a) return "";
  return `${a.at}${a.fullName ? ` at ${a.fullName}` : ""}${a.minutes !== null ? ` (${a.minutes} min journey)` : ""}`;
}

// "Bus arriving from Ashton, 4 min late (due 23:29), 3 stops away": the
// inbound bus's own facts, never a new time for this departure.
export function inboundText(row) {
  const inbound = obj(row.inbound);
  const text = inbound ? str(inbound.text) : "";
  if (!text) return "";
  const where = str(inbound.where);
  return where ? `${text}, ${lowerFirst(where)}` : text;
}

export function inboundLine(row) {
  const text = inboundText(row);
  if (!text) return null;
  return h("span", { class: "reason inbound" }, h("span", { class: "glyph", "aria-hidden": "true" }, icon("corner-down-right")), " ", text);
}

// The ghost warning: words plus an icon, calm rather than alarming.
export function ghostBadge(row) {
  if (row.ghost !== true) return null;
  return h("span", { class: ["badge", "ghost"] },
    h("span", { class: "glyph", "aria-hidden": "true" }, icon("circle-dashed")),
    h("span", { class: "badge-text" }, "May not be running: no tracker yet"));
}

export const noShowPhrase = (row) => str(obj(row.history)?.no_show_phrase);

// What the status cell adds for a bus: the ghost warning with how often
// that has happened, and the bus coming in to work it.
export function busStatusExtras(row) {
  const noShow = row.ghost === true ? noShowPhrase(row) : "";
  return [
    ghostBadge(row),
    noShow ? h("span", { class: "reason" }, noShow) : null,
    inboundLine(row),
  ];
}

// What a row in the trains is: "train", or "replacement bus" for a rail
// replacement bus and "ferry" for a ferry, which Darwin lists with them.
export function trainNoun(row) {
  if (row?.replacement_bus === true) return "replacement bus";
  return row?.ferry === true ? "ferry" : "train";
}

// What a row in the trams is: "tram", or "replacement bus" for one standing
// in; a London one from TfL by its kind: "train" on the Underground and the DLR.
const KIND_NOUNS = { tube: "train", dlr: "train", tram: "tram", "cable-car": "cable car", "river-bus": "river bus" };
export function tramNoun(row) {
  if (row?.replacement_bus === true) return "replacement bus";
  const kind = typeof row?.kind === "string" ? row.kind : "";
  return Object.hasOwn(KIND_NOUNS, kind) ? KIND_NOUNS[kind] : "tram";
}

// What a replacement bus or a ferry, which has no platform, says in the
// Platform column: "Bus" or "Ferry"; "" for a train.
export const platformWord = (row) => ({ "replacement bus": "Bus", ferry: "Ferry" })[trainNoun(row)] || "";

// One term and value for the departure sheet's facts list, or nothing when
// there's no value.
export function fact(term, value) {
  return value ? [h("dt", {}, term), h("dd", {}, value)] : [];
}

// The signal describes a recent movement near a station. Darwin separately
// places the train along the route. Never turn a berth into a platform fix.
export function signalReport(row, sheet = false) {
  if (trainNoun(row) !== "train" || row.status === "cancelled") return null;
  const signal = obj(row.signal);
  const code = str(signal?.headcode);
  if (!code) return null;
  const stamp = num(signal.timestamp);
  const station = str(signal.station);
  const seconds = stamp === null ? -1 : now() / 1000 - stamp;
  const fresh = station && seconds >= 0 && seconds < 300;
  if (sheet && !fresh) return null;
  return h(sheet ? "p" : "span", { class: sheet ? "signal-detail" : "sub signal" },
    sheet ? null : h("strong", { class: "headcode" }, code),
    fresh ? h("span", { dataset: { signalTime: stamp } },
      sheet ? "Signal report near " : " · Near ", station, " ",
      h("span", { class: "signal-age" }, age(seconds))) : null);
}

// The open page may have lost its connection before the server expired a step.
export function tickSignals() {
  for (const el of document.querySelectorAll("[data-signal-time]")) {
    const seconds = now() / 1000 - Number(el.dataset.signalTime);
    el.hidden = !(seconds >= 0 && seconds < 300);
    if (!el.hidden) setText(el.querySelector(".signal-age"), age(seconds));
  }
}
