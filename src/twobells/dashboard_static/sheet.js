// The departure sheet: one dialog for any row, opened from its destination.
// It holds the status, reasons and facts; Remind me; the journey for a train,
// or the strip, map and stops for a bus; and the departure's punctuality,
// loaded when it opens. A new snapshot updates it in place (dom.js patch), so
// a screen reader's place in it stays put. What the settings leave out
// (show.js) isn't there: Remind me, Announce, the punctuality, and a bus's
// fleet number, tracker record and last bus.

import { $, h, fill, patch, setText, str, num, obj, openDialog, setUpDialog } from "./dom.js";
import { bookedText, hhmm, parseAt } from "./time.js";
import { lastBusFor, statusBadge, stopText, tramNoun, tramStopText } from "./board.js";
import { trainJourney, trainSummary } from "./train.js";
import { arrivesFact, fact, ghostBadge, inboundText, noShowPhrase, trainNoun } from "./extras.js";
import { renderStrip } from "./strip.js";
import { closeMap, refreshMap, showBus } from "./map.js";
import { closeHistory, loadHistory } from "./history.js";
import { isOn, remindNote, toggle } from "./alerts.js";
import { announcementText, hush, say, unlock } from "./pa.js";
import { icon } from "./icons.js";
import { shows } from "./show.js";

const dialog = () => $("sheet");
let openId = null;
let openMode = "";
let openRow = null;
// What the rows don't say: { station, stops (stopNames), generatedMs, lastBuses }.
let context = { station: "", stops: {}, generatedMs: null, lastBuses: [] };
let onRemind = () => {};
let announcing = false; // the sheet's Announce is speaking

// `remindChanged` runs when Remind me turns a reminder on or off.
export function setUpSheet(remindChanged) {
  onRemind = remindChanged;
  setUpDialog(dialog(), () => {
    openId = null;
    openRow = null;
    if (announcing) hush();
    closeMap();
    closeHistory();
  });
  $("sheet-remind").addEventListener("click", () => {
    if (!openId || !openRow) return;
    toggle(openId, openRow, (text) => setText($("remind-note"), text), openMode);
    drawRemind(openRow);
    onRemind();
  });
  $("sheet-announce").addEventListener("click", () => {
    if (announcing) {
      hush();
      return;
    }
    const text = openMode === "train" ? announcementText(openRow) : "";
    if (!text) return;
    unlock(); // in the press, as browsers want
    hush(); // a wall tablet's own, or another sheet's
    announcing = true;
    drawAnnounce(openRow);
    say(text, showAnnouncement);
  });
}

// Announce: says the train's announcements (pa.js), its words shown under
// the button while they are said. Pressed again while it speaks, it stops.
function showAnnouncement(words) {
  const el = $("announce-words");
  setText(el, words);
  el.hidden = !words;
  if (!words) {
    announcing = false;
    drawAnnounce(openRow);
  }
}

function drawAnnounce(row) {
  const button = $("sheet-announce");
  // While it speaks it stays, to be stopped, though the train has gone.
  const hide = !announcing && !(openMode === "train" && !!row && shows("announce") && announcementText(row) !== "");
  // Hiding the focused button would drop the focus out of the dialog.
  if (hide && document.activeElement === button) $("sheet-title").focus();
  button.hidden = hide;
  setText(button, announcing ? "Stop announcement" : "Announce");
}

function title(row) {
  const scheduled = bookedText(row);
  const destination = str(row.destination);
  if (openMode === "bus") return `${scheduled} ${str(row.line)} to ${destination}`;
  if (openMode === "metro") return `${scheduled} ${tramNoun(row)} to ${destination}`;
  const via = str(row.via) ? ` ${str(row.via)}` : "";
  const noun = trainNoun(row);
  return `${scheduled}${noun === "train" ? "" : ` ${noun}`} to ${destination}${via}`;
}

// When the last bus of the row's line and destination goes today: "23:05",
// with its stop when it leaves from another of yours, or that this is it.
export function lastBusFact(row, buses, stops) {
  const last = lastBusFor(row, buses);
  if (!last) return "";
  if (str(last.scheduled_at) && str(last.scheduled_at) === str(row.scheduled_at)) return "This is the last today";
  const from = str(last.stop) && str(last.stop) !== str(row.stop) ? ` from ${stopText(last, stops)}` : "";
  return `${str(last.scheduled)}${from}${num(last.remaining) === 0 ? ", gone" : ""}`;
}

const FLEET_NUMBER = /^[0-9]{1,6}$/;
const REGISTRATION = /^[A-Z0-9]{1,4} [A-Z0-9]{1,4}$/;

// Which bus it is, from its live position: "3017 (AB25 CDE)", the fleet
// number or the registration alone, or "" when the feed doesn't say. With a
// registration, a link to look the bus up on bustimes.org, whose search finds
// a vehicle by its registration.
export function busFact(row) {
  const vehicle = obj(row.vehicle);
  if (!vehicle) return "";
  const fleet = FLEET_NUMBER.test(str(vehicle.fleet_number)) ? str(vehicle.fleet_number) : "";
  const reg = REGISTRATION.test(str(vehicle.registration)) ? str(vehicle.registration) : "";
  if (!fleet && !reg) return "";
  const text = fleet && reg ? `${fleet} (${reg})` : fleet || reg;
  if (!reg) return text;
  const href = `https://bustimes.org/search?q=${encodeURIComponent(reg.replace(" ", ""))}`;
  return [text, " ", h("a", { href, rel: "noopener noreferrer" }, "Look it up on bustimes.org (leaves this app)")];
}

// A bus's status, the warning when it may not be running, its facts, and
// where it is now on the strip.
function busSummary(row) {
  const scheduled = str(row.scheduled);
  const expected = str(row.expected);
  const walk = num(row.walk_min);
  const stop = stopText(row, context.stops);
  return [
    h("p", { class: "dialog-status" }, statusBadge(row.status, row.status_text, row.status_spoken)),
    h("p", { class: "dialog-status", hidden: row.ghost !== true }, ghostBadge(row)),
    h("dl", { class: "facts" },
      fact("Stop", walk !== null ? `${stop}, ${walk} min walk` : stop),
      fact("Scheduled", bookedText(row)),
      fact("Expected", expected && expected !== scheduled ? expected : ""),
      fact("Leave by", hhmm(row.leave_at)),
      fact("Arrives", arrivesFact(row)),
      fact("Bus coming in", inboundText(row)),
      fact("Tracker", shows("punctuality") ? noShowPhrase(row) : ""),
      fact("Bus", shows("fleet_numbers") ? busFact(row) : ""),
      fact("Last bus", shows("last_buses") ? lastBusFact(row, context.lastBuses || [], context.stops) : ""),
    ),
    h("h3", {}, "Where it is now"),
    renderStrip(row, context.generatedMs),
  ];
}

// A tram's facts: from TfGM's timetable alone, so its time is the booked one
// and there is no punctuality to show.
function tramSummary(row) {
  const walk = num(row.walk_min);
  const stop = tramStopText(row, context.tramStops);
  if (row.live === true) return liveSummary(row, stop, walk);
  return [
    h("p", { class: "dialog-status" }, statusBadge(row.status, row.status_text, row.status_spoken)),
    h("dl", { class: "facts" },
      fact("Line", tramNoun(row) === "tram" ? str(row.line) : "Replacement bus"),
      fact("Stop", stop && walk !== null ? `${stop}, ${walk} min walk` : stop),
      fact("Scheduled", bookedText(row)),
      fact("Leave by", hhmm(row.leave_at)),
    ),
    h("p", { class: "note" }, "From TfGM's timetable: Metrolink's live tram times aren't open to new users, "
      + "so trams have no expected times, and no punctuality to show."),
  ];
}

// A London train's, tram's or river bus's facts, live from TfL: when it is
// expected and where it is now. TfL gives predictions only, so there is no
// booked time to be late against, and no punctuality to show.
function liveSummary(row, stop, walk) {
  const platform = str(row.platform);
  const where = [str(row.bound), platform ? `platform ${platform}` : ""].filter(Boolean).join(", ");
  return [
    h("p", { class: "dialog-status" }, statusBadge(row.status, row.status_text, row.status_spoken)),
    h("dl", { class: "facts" },
      fact("Line", str(row.line)),
      fact("Platform", where ? where.charAt(0).toUpperCase() + where.slice(1) : ""),
      fact("Stop", stop && walk !== null ? `${stop}, ${walk} min walk` : stop),
      fact("Expected", hhmm(row.expected_at)),
      fact("Where it is", shows("where") ? str(row.where) : ""),
      fact("Leave by", hhmm(row.leave_at)),
    ),
    h("p", { class: "note" }, "Live from TfL. TfL gives predictions only, with no timetable to compare them "
      + "with, so there is no punctuality to show."),
  ];
}

// Remind me, for a row with a time to leave; a cancelled departure or one
// with no walk time has none.
function drawRemind(row) {
  const button = $("sheet-remind");
  const can = !!row && parseAt(row.leave_at) !== null && shows("remind");
  const on = can && isOn(openId);
  // Hiding the focused button would drop the focus out of the dialog.
  if (!can && document.activeElement === button) $("sheet-title").focus();
  button.hidden = !can;
  button.setAttribute("aria-pressed", String(on));
  fill(button, h("span", { class: "glyph", "aria-hidden": "true" }, icon(on ? "bell-ring" : "bell")), "Remind me");
  let note = "";
  if (can) note = remindNote();
  else if (row && row.status !== "cancelled" && shows("remind")) note = "Set a walk time in the settings for a reminder.";
  setText($("remind-note"), note);
}

function draw(row) {
  const before = openRow;
  openRow = row;
  if (!row) {
    const noun = { bus: "bus", metro: tramNoun(before) }[openMode] || "train";
    patch($("sheet-summary"), h("p", {}, `This ${noun} has left the board.`));
    patch($("sheet-train"));
    drawRemind(null);
    drawAnnounce(null);
    return;
  }
  setText($("sheet-title"), title(row));
  const summary = { bus: busSummary, metro: tramSummary }[openMode] || trainSummary;
  patch($("sheet-summary"), summary(row));
  if (openMode === "train") patch($("sheet-train"), trainJourney(row, context.station));
  drawRemind(row);
  drawAnnounce(row);
}

// Opens the sheet for entry { row, mode }, from the button `opener`.
export function openSheet(entry, opener, ctx) {
  const row = obj(entry?.row);
  if (!row) return;
  openId = str(row.id);
  openMode = ["bus", "metro"].includes(entry.mode) ? entry.mode : "train";
  context = ctx;
  const sheet = dialog();
  sheet.dataset.mode = openMode;
  $("sheet-train").hidden = openMode !== "train";
  $("sheet-bus").hidden = openMode !== "bus";
  draw(row);
  // Punctuality left out by the settings (show.js) isn't loaded at all, nor
  // a tram's, which comes from the timetable alone.
  const punctuality = shows("punctuality") && openMode !== "metro";
  const history = $("sheet-history");
  if (history) history.hidden = !punctuality;
  openDialog(sheet, opener);
  if (openMode === "bus") showBus(openId);
  if (punctuality) loadHistory(openId, ctx?.stops);
}

// Called with each new snapshot: updates the open sheet from its row.
// rowsById maps id to { row, mode }.
export function refreshSheet(rowsById, ctx) {
  if (!openId || !dialog().open) return;
  context = ctx;
  const entry = rowsById.get(openId);
  draw(entry ? entry.row : null);
  if (openMode === "bus") refreshMap();
}
