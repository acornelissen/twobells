// The server's clock and the wording of times.
//
// Countdowns run against the server clock, not the device's, so a phone with
// a wrong clock still says "Leave in 4 min" correctly. Each observation says
// "the server's clock read at least T when this arrived"; a snapshot may be a
// little old when it lands, never from the future, so the largest recent
// observation is the best estimate.

const WINDOW_MS = 15 * 60 * 1000;
let observations = []; // [localMs, offsetMs]
let offsetMs = 0;
let boardOffsetMin = null; // the board's UTC offset, from generated_at

export function observe(serverMs) {
  if (!Number.isFinite(serverMs)) return;
  const local = Date.now();
  observations.push([local, serverMs - local]);
  observations = observations.filter(([t]) => local - t <= WINDOW_MS).slice(-50);
  offsetMs = Math.max(...observations.map(([, o]) => o));
}

// From a snapshot's generated_at, which also carries the board's UTC offset.
export function observeSnapshot(generatedAt) {
  const ms = parseAt(generatedAt);
  if (ms === null) return;
  observe(ms);
  const m = /([+-])(\d\d):(\d\d)$/.exec(generatedAt);
  if (m) boardOffsetMin = (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3]));
  else if (generatedAt.endsWith("Z")) boardOffsetMin = 0;
}

// From an HTTP Date header (whole seconds, so it can only read low).
export function observeHeader(dateHeader) {
  const ms = Date.parse(dateHeader || "");
  if (Number.isFinite(ms)) observe(ms);
}

export const now = () => Date.now() + offsetMs;

const ISO = /^\d{4}-\d\d-\d\dT(\d\d):(\d\d)(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)$/;

// Milliseconds since the epoch for an ISO time with an offset, or null.
export function parseAt(iso) {
  if (typeof iso !== "string" || !ISO.test(iso)) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms : null;
}

// "07:12" from an ISO time, in the board's own offset as the server wrote it.
export function hhmm(iso) {
  const m = typeof iso === "string" ? ISO.exec(iso) : null;
  return m ? `${m[1]}:${m[2]}` : "";
}

const DAY = /^(\d{4})-(\d\d)-(\d\d)$/;
const dayFormat = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

// "Fri 9 Oct" from a day as "2026-10-09"; anything else as it is, or "".
export function dayText(day) {
  const text = typeof day === "string" ? day : "";
  const m = DAY.exec(text);
  return m ? dayFormat.format(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]))) : text;
}

const FAR_MS = 12 * 60 * 60_000;

// Whether a row leaves so far ahead that its time alone doesn't say which day.
export const isFar = (row) => (parseAt(row.scheduled_at) ?? 0) - now() > FAR_MS;

// A row's booked time: "07:15", or "Mon 07:15" more than 12 hours ahead, as
// the board says it (board/view.py).
export function bookedText(row) {
  const time = typeof row.scheduled === "string" ? row.scheduled : "";
  if (!isFar(row)) return time;
  return `${dayText(row.scheduled_at.slice(0, 10)).slice(0, 3)} ${time}`;
}

// The board's wall clock now, as a Date whose UTC fields read it.
function boardDate() {
  const shift = (boardOffsetMin ?? -new Date().getTimezoneOffset()) * 60000;
  return new Date(now() + shift);
}

// The board's wall-clock time now, as "07:12".
export const boardDay = () => boardDate().toISOString().slice(0, 10);
export const clockText = () => boardDate().toISOString().slice(11, 16);

const longDayFormat = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

// The board's date today, as "Friday 17 October".
export const dateText = () => longDayFormat.format(boardDate());

// The board's wall-clock time now, as [hour, minute, second].
export function clockParts() {
  const at = boardDate();
  return [at.getUTCHours(), at.getUTCMinutes(), at.getUTCSeconds()];
}

// A length of time in whole minutes, from an hour up in hours and from a day up
// in days, closed up and leaving out any part that is none: "45 min", "1h 5m",
// "2h", "1d 3h". As core/words.py's span.
export function span(minutes) {
  if (minutes < 60) return `${minutes} min`;
  const parts = [[Math.floor(minutes / 1440), "d"], [Math.floor(minutes / 60) % 24, "h"], [minutes % 60, "m"]];
  return parts.filter(([n]) => n).map(([n, unit]) => `${n}${unit}`).join(" ");
}

// "in 5 min", "in 1h 5m", "now", or "2 min ago". Whole minutes rounded
// towards zero, so "in 4 min" never promises more time than there is.
export function relative(ms) {
  const mins = Math.trunc(ms / 60000);
  if (mins === 0) return "now";
  return mins > 0 ? `in ${span(mins)}` : `${span(-mins)} ago`;
}

// "40 s ago" or "3 min ago", for how old a report is.
export function age(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0;
  if (seconds < 90) return `${Math.round(seconds)} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  return `${Math.round(seconds / 3600)} h ago`;
}
