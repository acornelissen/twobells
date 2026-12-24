// Group a day's booked times by route and boarding stop. Keep the calls at
// both stops here, even if the journey planner would suggest just one.
import { h, list, own, str } from "./dom.js";
import { hhmm } from "./time.js";
import { stopNames } from "./board.js";

export function stopName(names, row) {
  return str(own(names, row.stop)) || str(row.stop_name) || "Stop " + str(row.stop);
}

export function groups(rows, names) {
  const routes = new Map();
  for (const row of list(rows)) {
    const time = hhmm(row?.scheduled_at);
    if (!time || !str(row.destination) || !str(row.stop)) continue;
    const key = JSON.stringify([row.line, row.destination, row.stop]);
    if (!routes.has(key)) routes.set(key, {
      heading: [str(row.line), row.destination].filter(Boolean).join(" to "),
      from: stopName(names, row), times: [],
    });
    routes.get(key).times.push(time);
  }
  return [...routes.values()].sort((a, b) => a.heading.localeCompare(b.heading, "en-GB", { numeric: true })
    || a.from.localeCompare(b.from));
}

export function dayView(data, snapshot) {
  const parts = [];
  for (const [key, title] of [["buses", "Buses"], ["metro", "Trams"]]) {
    const part = data?.[key];
    if (!part || part.state === "off") continue;
    const routes = groups(part.rows, stopNames(snapshot?.[key]?.stops));
    parts.push(h("section", {}, h("h3", {}, title),
      str(part.note) && h("p", { class: "coverage" }, str(part.note)),
      part.state === "ready" && !routes.length && h("p", {}, "No departures in the timetable for this day."),
      routes.map(({ heading, from, times }) =>
        h("details", { class: "journey-entry" },
          h("summary", {}, h("strong", {}, heading), " from ", from, " · ",
            times.length === 1 ? times[0] : `${times.length} departures, ${times[0]} to ${times.at(-1)}`),
          h("ul", { class: "booked-times" }, times.map(time => h("li", {}, time)))))));
  }
  return parts.length ? parts : [h("p", {}, "No bus or tram timetable is set up for this dashboard.")];
}
