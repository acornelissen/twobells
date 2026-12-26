// The reminders set with "Remind me" in the departure sheet or the hero, and
// the in-page alerts they fire.

import { $, h, setText, store, str, num, obj, validId } from "./dom.js";
import { bookedText, hhmm, now, parseAt } from "./time.js";
import { trainNoun, tramNoun } from "./extras.js";

const KEY = "dashboard.alerts";
const LEAD_MS = 60_000; // an alert fires when it is a minute to leaving time
const LATE_MS = 5 * 60_000; // and not at all once leaving time is this far gone

// One key per departure: tabs changing different reminders never overwrite
// one another, even when their storage events have yet to arrive.
const PREFIX = KEY + ".";
const alerts = {};
const localOnly = new Set();

function restore(id, value) {
  if (!validId(id)) return;
  if (obj(value) && num(value.expires) > Date.now()) {
    alerts[id] = { expires: value.expires, fired: !!value.fired, cancelled: !!value.cancelled,
      name: str(value.name).slice(0, 250), original: hhmm(value.original) ? value.original : "",
      prediction: str(value.prediction).slice(0, 200), lost: !!value.lost };
  } else {
    delete alerts[id];
  }
}

function save(id) {
  try {
    if (isOn(id)) localStorage.setItem(PREFIX + id, JSON.stringify(alerts[id]));
    else localStorage.removeItem(PREFIX + id);
    localOnly.delete(id);
  } catch {
    if (isOn(id)) localOnly.add(id);
    else localOnly.delete(id);
  }
}

export const isOn = (id) => Object.hasOwn(alerts, id);

function load() {
  try {
    // Move reminders saved by earlier releases before dropping the old key.
    for (const [id, value] of Object.entries(obj(store.getJSON(KEY)) || {})) {
      restore(id, value);
      if (isOn(id) && localStorage.getItem(PREFIX + id) === null) {
        localStorage.setItem(PREFIX + id, JSON.stringify(alerts[id]));
      }
    }
    localStorage.removeItem(KEY);
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (!key?.startsWith(PREFIX)) continue;
      const id = key.slice(PREFIX.length);
      restore(id, store.getJSON(key));
      if (validId(id) && !isOn(id)) localStorage.removeItem(key);
    }
  } catch { /* storage unavailable */ }
}
load();

export function watchAlerts(changed) {
  window.addEventListener("storage", ({ key }) => {
    if (key === null) {
      for (const id of Object.keys(alerts)) delete alerts[id];
    } else {
      if (!key.startsWith(PREFIX)) return;
      restore(key.slice(PREFIX.length), store.getJSON(key));
    }
    changed();
  });
}

const notifySupported = () => "Notification" in globalThis;
const canNotify = () => globalThis.isSecureContext === true && notifySupported();

function showNote(text) {
  const note = $("notify-note");
  setText(note, text);
  note.hidden = !text;
}

// What a reminder can do in this browser, said before it is set. Notifications
// need a secure context: on the LAN's plain http they can't be had at all.
export function remindNote() {
  if (!canNotify()) {
    return globalThis.isSecureContext === true
      ? "The reminder shows only on this page, while it is open: this browser can't show notifications."
      : "The reminder shows only on this page, while it is open.";
  }
  if (Notification.permission === "denied") return "Notifications are blocked, so the reminder shows only on this page.";
  return "A minute before you need to leave, the page shows a reminder, and a notification if you allow them.";
}

// What a row is called in an alert: "the 07:12 train to Manchester Piccadilly"
// (or "replacement bus"), plus ", platform 1" or " from Henry Street (Stop A)"
// when `where` is set.
export function describe(row, mode, where = true) {
  const scheduled = bookedText(row);
  const dest = str(row.destination);
  if (mode === "bus") {
    const stop = str(row.stop_name) || (str(row.stop) ? `Stop ${str(row.stop)}` : "");
    return `the ${scheduled} ${str(row.line)} bus to ${dest}${where && stop ? ` from ${stop}` : ""}`;
  }
  if (mode === "metro") {
    const stop = str(row.stop_name);
    const line = row.live === true && str(row.line) ? ` ${str(row.line)}` : "";
    return `the ${scheduled}${line} ${tramNoun(row)} to ${dest}${where && stop ? ` from ${stop}` : ""}`;
  }
  const platform = str(row.platform);
  return `the ${scheduled} ${trainNoun(row)} to ${dest}${where && platform ? `, platform ${platform}` : ""}`;
}

// Turns a row's reminder on or off. Runs inside the click, so the browser lets
// it ask for notification permission; `note` is told what the reminder can do.
export function toggle(id, row, note = showNote, mode = "train") {
  if (isOn(id)) {
    removeReminder(id);
    return false;
  }
  const latest = Math.max(...["leave_at", "expected_at", "scheduled_at"].map((k) => parseAt(row[k]) ?? 0));
  alerts[id] = { expires: Date.now() + Math.max(0, latest - now()) + 60 * 60_000, fired: false, cancelled: false,
    name: describe(row, mode).slice(0, 250), original: row.leave_at,
    prediction: row.anonymous_prediction === true ? describe(row, "metro", false) : "" };
  save(id);
  if (canNotify() && Notification.permission === "default") {
    Notification.requestPermission().then(() => note(remindNote())).catch(() => {});
  } else {
    note(remindNote());
  }
  return true;
}

// Shows the in-page alert (role=alert speaks it) and, where allowed, a
// system notification with the same words. While a dialog is open the page
// behind it is inert, so the alert shows in the dialog too; dismissing either
// copy dismisses both.
function fire(id, title, body) {
  const dialog = document.querySelector("dialog[open]");
  const banners = [$("alert-banner"), dialog && dialog.querySelector("[data-alerts]")].filter(Boolean);
  const copies = [];
  const dismiss = () => {
    const focused = copies.find((item) => item.contains(document.activeElement));
    const inDialog = !!focused && !!dialog && dialog.contains(focused);
    for (const item of copies) item.remove();
    if (inDialog) dialog.querySelector("[data-dialog-title]").focus();
    else if (focused) $("leave-heading").focus();
  };
  for (const banner of banners) {
    const item = h("div", { class: "alert-item" },
      h("p", {}, h("strong", {}, `${title}.`), " ", body),
      h("button", { type: "button", class: "quiet", on: { click: dismiss } }, "Dismiss"));
    copies.push(item);
    banner.append(item);
  }
  if (canNotify() && Notification.permission === "granted") {
    try { new Notification(title, { body, tag: id }); } catch { /* some phones need a service worker */ }
  }
}

// Re-read before changing a saved reminder. Another tab may already have
// removed it, or marked it as fired, even before its storage event arrives.
function current(id) {
  if (isOn(id) && !localOnly.has(id)) {
    try { restore(id, JSON.parse(localStorage.getItem(PREFIX + id))); } catch { /* storage unavailable */ }
  }
  return alerts[id];
}

// Another tab may have fired or cleared this reminder before its storage
// event reached us. Check and record the decision under one lock where
// possible. On plain HTTP the same check is best effort.
function fireOnce(id, flag, title, body) {
  const claim = () => {
    const alert = current(id);
    if (!alert || alert[flag]) return;
    alerts[id][flag] = true;
    save(id);
    fire(id, title, body);
  };
  try {
    const locks = globalThis.navigator?.locks;
    if (locks) {
      locks.request(PREFIX + id, claim).catch(claim);
      return;
    }
  } catch { /* locks unavailable */ }
  claim();
}

// Fires due alerts. rowsById maps id to { row, mode }.
export function tickAlerts(rowsById, metro) {
  const t = now();
  for (const [id, a] of Object.entries(alerts)) {
    const entry = rowsById.get(id);
    if (Date.now() > a.expires) { delete alerts[id]; save(id); continue; }
    if (a.lost) continue;
    if (!entry) {
      // A failed poll or a board still loading says nothing about this train.
      if (a.prediction && !a.fired && metro?.live && metro.status?.last_success && !metro.status.stale &&
          Array.isArray(metro.rows) && !metro.rows.some((r) => r?.id === id)) {
        fireOnce(id, "lost", "Tracking lost", "We can no longer identify " + a.prediction +
          ". Check the latest departures and set a new reminder.");
      }
      continue;
    }
    const { row, mode } = entry;
    if (row.status === "cancelled") {
      if (!a.cancelled) {
        const what = describe(row, mode, false);
        const noun = mode === "bus" ? "bus" : mode === "metro" ? tramNoun(row) : trainNoun(row);
        fireOnce(id, "cancelled", `${noun[0].toUpperCase()}${noun.slice(1)} cancelled`, `${what[0].toUpperCase()}${what.slice(1)} is cancelled.`);
      }
      continue;
    }
    const leave = parseAt(row.leave_at);
    if (leave === null || a.fired) continue;
    // A long delay can move the leave time past the original expiry.
    // Extend once per revised minute, never once per clock tick.
    const expires = Date.now() + leave - t + 60 * 60_000;
    if (expires >= a.expires + 60_000) {
      const alert = current(id);
      if (!alert || alert.lost || alert.fired) continue;
      if (expires > alert.expires) {
        alert.expires = expires;
        save(id);
      }
    }
    if (t >= leave - LEAD_MS && t <= leave + LATE_MS) {
      fireOnce(id, "fired", "Time to leave", `Leave now for ${describe(row, mode)}.`);
    }
  }
}

export function removeReminder(id) {
  if (!isOn(id)) return;
  delete alerts[id];
  save(id);
}

function reminderStatus(alert, row) {
  if (alert.lost) return "Tracking lost. Check departures and set a new reminder.";
  if (row?.status === "cancelled" || (!row && alert.cancelled)) return "Cancelled";
  const leave = hhmm(row?.leave_at);
  const original = hhmm(alert.original);
  const revised = original && original !== leave ? ` (was ${original})` : "";
  const time = leave ? `Leave at ${leave}${revised}` : "Leave time unavailable";
  return alert.fired ? `Reminder sent · ${time}` : time;
}

export function reminderList(rowsById) {
  return Object.entries(alerts).map(([id, alert]) => {
    const entry = rowsById.get(id);
    return {
      id, name: entry ? describe(entry.row, entry.mode) : alert.name || alert.prediction || "Departure",
      status: reminderStatus(alert, entry?.row),
      time: parseAt(entry?.row.leave_at) ?? parseAt(alert.original) ?? alert.expires,
    };
  }).sort((a, b) => a.time - b.time);
}
