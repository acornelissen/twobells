// Journeys uses the dashboard's live snapshot and the same two local days
// for all saved journeys. Looking up a different date never changes them.
import { $, h, fill, patch, str, setText } from "./dom.js";
import { connect, getJSON, STATE } from "./api.js";
import { boardDay, dayText, hhmm, now, parseAt } from "./time.js";
import { stopNames } from "./board.js";
import { trainNoun } from "./extras.js";
import { setUpLook } from "./look.js";
import { pointSettingsLink } from "./settingslink.js";
import { lastBuses, options, usual } from "./planner.js";
import { setUpJourneys } from "./savedjourneys.js";
import { dayView, stopName } from "./timetable.js";

let snapshot, today, tomorrow, schedules = [], plans = [], rows = [], names = {};
let connected = false, loaded = 0, request = 0, refreshId = 0;
const dayInput = $("travel-day");
const buffer = $("last-buffer");
const plus = (day, n) => new Date(Date.parse(day + "T00:00:00Z") + n * 86400000).toISOString().slice(0, 10);
const read = day => getJSON("/api/timetable/" + day).catch(() => null);

function departure(item, label) {
  const { row, mode, leave, arrival, live } = item;
  const service = mode === "train" ? trainNoun(row) : str(row.line) + " bus";
  const where = mode === "bus" ? " from " + stopName(names, row) : row.platform ? " · Platform " + row.platform : "";
  const expected = hhmm(row.expected_at);
  const booked = hhmm(row.scheduled_at);
  const after = row.scheduled_at.slice(0, 10) === tomorrow ? " tomorrow" : "";
  const estimate = expected && expected !== booked ? ` · Expected ${expected}` : "";
  const reaches = parseAt(arrival) === null ? "" : " · Arrives " + hhmm(arrival) +
    (arrival.slice(0, 10) === tomorrow ? " tomorrow" : "");
  const when = item.warning || "Leave by " + leaveTime(leave, item);
  return h("div", { class: "journey-choice" },
    h("div", {}, h("strong", {}, label, when), h("div", {}, `${booked}${after} ${service} to ${str(row.destination)}${where}`,
      estimate, reaches)),
    h("span", { class: "journey-source" }, live ? "Live board" :
      item.liveArrival ? "Booked departure · Live arrival" : "Timetable only"),
    item.conflict && h("p", { class: "coverage" }, "Live arrival estimates disagree. Using the latest."));
}

let formatter;
function leaveTime(ms, item) {
  if (formatter) return formatter.format(ms);
  // With no timetable response, use the offset of the live departure.
  const at = item.row.scheduled_at;
  const offset = Date.parse(at.slice(0, 16) + ":00Z") - parseAt(at);
  return new Date(ms + offset).toISOString().slice(11, 16);
}

function suggestions(plan, time) {
  const result = usual(rows, plan, today, time);
  const heading = h("h3", {}, plan.name, " · ", plan.destination, " by ", plan.by);
  if (!result) return h("div", { class: "journey-entry" }, heading, "Not scheduled for today.");
  const { ranked, later, uncertain, issues } = result;
  return h("div", { class: "journey-entry" }, heading,
    ranked.length ? ranked.slice(0, 2).map((r, i) => departure(r, i ? "Alternative · " : "")) :
      h("p", {}, "No known journey still gets you there in time."),
    issues.slice(0, 2).map(r => departure(r, "")),
    uncertain.length > 0 && departure(uncertain.at(-1), "Arrival unknown · "),
    !ranked.length && later.length > 0 && departure(later[0], "After deadline · "));
}

function draw() {
  if (!snapshot) return;
  const time = now();
  const busStale = !connected || snapshot.buses?.status?.stale || snapshot.buses?.status?.error;
  const stale = busStale || snapshot.trains?.status?.stale || snapshot.trains?.status?.error;
  setText($("journey-status"), !connected ? "Live updates unavailable. Only saved timetable times can be shown." :
    stale ? "Some updates are unavailable. Check times before travelling." :
    `Today, ${dayText(today)} · Times at your board`);
  patch($("journey-results"), plans.map(plan => suggestions(plan, time)));
  const complete = schedules.length === 2 && schedules.every(d => d?.buses?.state === "ready");
  const notes = new Set(schedules.map(d => str(d?.buses?.note)).filter(Boolean));
  setText($("last-coverage"), complete && !busStale ? "" :
    ["Limited coverage. Later buses may be missing.", ...notes].join(" "));
  if (!buffer.validity.valid) {
    patch($("last-results"), "Enter a whole number of extra minutes from 0 to 60.");
    return;
  }
  const groups = lastBuses(rows, today, tomorrow, time, buffer.valueAsNumber);
  patch($("last-results"), groups.length ? groups.map(({ destination, trips, warnings }) =>
    h("div", { class: "journey-entry" }, h("h3", {}, destination),
      trips.length ? trips.map((r, i) => departure(r, i ? "Earlier option · " :
        complete && !busStale ? "Last · " : "Latest shown · ")) : "No confirmed leave time left.",
      [...warnings].map(text => h("p", { class: "coverage" }, text)))) : "No buses to show.");
}

function update() {
  names = stopNames(snapshot.buses?.stops);
  rows = options(snapshot, schedules, connected);
  destinations([...new Set(rows.map(r => r.destination))].sort());
  draw();
}

async function showDay(day) {
  const token = ++request;
  setText($("day-status"), "Reading timetable…");
  fill($("day-results"));
  const data = schedules.find(d => d?.date === day) || await read(day);
  if (token !== request) return;
  setText($("day-status"), data ? dayText(day) : "Timetable unavailable. Try again.");
  if (data) fill($("day-results"), dayView(data, snapshot));
}

async function refresh() {
  const day = boardDay();
  const changed = day !== today;
  if (!changed && Date.now() - loaded < 300000) return;
  loaded = Date.now();
  today = day;
  tomorrow = plus(day, 1);
  dayInput.min = day;
  dayInput.max = plus(day, 28);
  dayInput.disabled = false;
  if (changed) {
    dayInput.value = today;
    schedules = schedules.filter(d => d?.date === day);
    rows = options(snapshot, schedules, connected);
    ++request;
    fill($("day-results"));
    setText($("day-status"), "Reading timetable…");
  }
  if (!connected) {
    if (changed) setText($("day-status"), "Waiting for a connection to read the timetable.");
    loaded = 0;
    return;
  }
  const attempt = ++refreshId;
  const token = request;
  const first = await read(day);
  if (attempt !== refreshId) return;
  const second = first?.buses?.state === "off" ? null : await read(tomorrow);
  if (attempt !== refreshId) return;
  schedules = [first, second];
  try {
    formatter = first?.zone && new Intl.DateTimeFormat("en-GB", { timeZone: first.zone, hour: "2-digit", minute: "2-digit" });
  } catch { formatter = null; }
  update();
  if (token === request && dayInput.value === day && (changed || !$("day-results").firstChild)) showDay(day);
}

setUpLook();
pointSettingsLink();
const destinations = setUpJourneys(saved => { plans = saved; draw(); });
buffer.addEventListener("input", draw);
$("timetable-form").addEventListener("submit", event => {
  event.preventDefault();
  if (dayInput.value) showDay(dayInput.value);
});
connect({
  onSnapshot(data) { snapshot = data; refresh(); update(); },
  onState(state) {
    connected = state === STATE.live || state === STATE.polling;
    if (!snapshot) {
      if (state === STATE.offline) setText($("journey-status"), "Waiting for the dashboard to reconnect.");
      return;
    }
    if (connected) refresh();
    else {
      // An interrupted request must neither replace the saved days nor
      // postpone the next attempt for five minutes after reconnecting.
      ++refreshId;
      loaded = 0;
    }
    update();
  },
});
setInterval(() => { if (snapshot) { refresh(); draw(); } }, 15000);
