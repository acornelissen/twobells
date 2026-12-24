// The same bus can call at two nearby stops. Match the live feed at each
// stop first, then keep the best reachable stop for that trip.
import { list, str, num, validId } from "./dom.js";
import { parseAt, hhmm } from "./time.js";

const MINUTE = 60000;
const clock = /^([01]\d|2[0-3]):[0-5]\d$/;
const key = row => JSON.stringify([row.trip, row.stop, row.scheduled_at]);
const place = name => str(name).trim().toLocaleLowerCase("en-GB");

export function preference(value) {
  const destination = str(value?.destination).trim();
  const days = list(value?.days);
  if (!destination || destination.length > 150 || !clock.test(str(value?.by)) ||
      !Number.isInteger(value.buffer) || value.buffer < 0 || value.buffer > 60 ||
      !days.length || days.length > 7 || !days.every(n => Number.isInteger(n) && n >= 0 && n <= 6)) return null;
  return { destination, by: value.by, buffer: value.buffer, days };
}

export function options(snapshot, schedules, connected = true) {
  const result = [];
  const calls = new Map();
  const cancelled = new Set();
  const missing = new Set();
  const estimates = new Map();
  const current = connected && !snapshot?.buses?.status?.stale && !snapshot?.buses?.status?.error;
  for (const data of schedules) {
    for (const row of list(data?.buses?.rows)) {
      if (validId(row?.trip)) calls.set(key(row), row);
    }
  }
  for (const row of list(snapshot?.buses?.rows)) {
    if (!validId(row?.trip)) continue;
    if (row.status === "cancelled") cancelled.add(row.trip);
    if (row.ghost) missing.add(row.trip);
    if (!current) continue;
    calls.set(key(row), row);
    const time = parseAt(row.arrives?.at_iso);
    if (!row.live || time === null) continue;
    const previous = estimates.get(row.trip);
    const conflict = !!previous && (previous.conflict || previous.time !== time);
    const latest = previous && previous.time > time ? previous : { time, arrival: row.arrives.at_iso };
    estimates.set(row.trip, { ...latest, conflict });
  }
  function add(mode, row, destination, arrival, skipped = false) {
    const booked = parseAt(row.scheduled_at);
    if (booked === null || !str(destination).trim()) return;
    const expected = parseAt(row.expected_at);
    const departure = Math.min(booked, expected ?? booked);
    const walk = num(row.walk_min);
    const leave = walk === null || walk < 0 ? null : departure - walk * MINUTE;
    const stopped = skipped || row.status === "cancelled" || cancelled.has(row.trip);
    const warning = stopped ? "Cancelled" : missing.has(row.trip) ? "May not be running" :
      mode === "train" && (snapshot.trains.status?.stale || snapshot.trains.status?.error) ? "Train data out of date" :
      leave === null ? "No walk time" : "";
    const estimate = estimates.get(row.trip);
    result.push({ mode, row, destination, arrival: estimate?.arrival || arrival, leave, warning, departure,
      conflict: !!estimate?.conflict, liveArrival: !!estimate,
      trip: mode === "bus" ? row.trip : row.id, live: mode === "train" || row.live === true });
  }
  for (const row of calls.values()) add("bus", row, row.destination, row.arrives?.at_iso || row.arrives_at);
  if (!connected) return result;
  for (const row of list(snapshot?.trains?.rows)) {
    if (!validId(row?.id)) continue;
    const points = list(row.calling_points);
    const filter = snapshot.trains.filter;
    const target = filter && points.find(point => point?.crs === filter);
    const destination = row.arrives?.name || target?.name || row.destination;
    const point = points.find(p => place(p?.name) === place(destination));
    add("train", row, destination, row.arrives?.at_iso, point?.cancelled);
    // Intermediate calls carry only wall-clock times. Use a reported time
    // on this day, never guess an arrival from a skipped or delayed call.
    for (const call of points) {
      if (!str(call?.name) || place(call.name) === place(destination)) continue;
      const at = call.actual || call.expected;
      const start = row.expected_at || row.scheduled_at;
      const sameDay = clock.test(str(at)) && hhmm(start) && at > hhmm(start);
      const arrival = sameDay ? start.slice(0, 11) + at + ":00" + (start.endsWith("Z") ? "Z" : start.slice(-6)) : null;
      add("train", row, call.name, arrival, call.cancelled);
    }
  }
  return result;
}

function bestStops(rows) {
  const byTrip = new Map();
  for (const row of rows) {
    const before = byTrip.get(row.trip);
    if (!before || row.leave > before.leave) byTrip.set(row.trip, row);
  }
  return [...byTrip.values()].sort((a, b) => b.leave - a.leave || Number(b.live) - Number(a.live));
}

export function usual(rows, plan, day, now) {
  const weekday = new Date(day + "T00:00:00Z").getUTCDay();
  if (!plan.days.includes(weekday)) return null;
  const inTime = [], uncertain = [], later = [], issues = [];
  for (const row of rows) {
    if (place(row.destination) !== place(plan.destination) || row.departure < now ||
        row.row.scheduled_at.slice(0, 10) !== day) continue;
    const leave = row.leave === null ? null : row.leave - plan.buffer * MINUTE;
    if (row.warning || leave === null) { issues.push(row); continue; }
    if (leave < now) continue;
    const item = { ...row, leave };
    const at = parseAt(item.arrival);
    if (at === null || at < row.departure) uncertain.push(item);
    else if (item.arrival.slice(0, 10) === day && hhmm(item.arrival) <= plan.by) inTime.push(item);
    else later.push(item);
  }
  const ranked = bestStops(inTime);
  const seen = new Set(ranked.map(r => r.trip));
  return { ranked, uncertain: bestStops(uncertain.filter(r => !seen.has(r.trip))),
    later: bestStops(later.filter(r => !seen.has(r.trip))).sort((a, b) => parseAt(a.arrival) - parseAt(b.arrival)),
    issues: issues.filter(r => !seen.has(r.trip)) };
}

export function lastBuses(rows, day, tomorrow, now, buffer = 0) {
  const groups = new Map();
  for (const item of rows) {
    if (item.mode !== "bus") continue;
    const date = item.row.scheduled_at.slice(0, 10);
    if (date !== day && !(date === tomorrow && hhmm(item.row.scheduled_at) < "03:00")) continue;
    const name = place(item.destination);
    if (!groups.has(name)) groups.set(name, { destination: item.destination, trips: [], warnings: new Set() });
    const group = groups.get(name);
    if (item.warning) group.warnings.add(item.warning);
    else if (item.leave - buffer * MINUTE >= now) {
      group.trips.push({ ...item, leave: item.leave - buffer * MINUTE });
    } else if (item.live && parseAt(item.row.expected_at) > now && parseAt(item.row.expected_at) > item.departure) {
      group.warnings.add(`Expected ${hhmm(item.row.expected_at)} but the safe leave time has passed`);
    }
  }
  for (const group of groups.values()) group.trips = bestStops(group.trips).slice(0, 2);
  return [...groups.values()].sort((a, b) => (a.trips[0]?.leave ?? Infinity) - (b.trips[0]?.leave ?? Infinity)
    || a.destination.localeCompare(b.destination));
}
