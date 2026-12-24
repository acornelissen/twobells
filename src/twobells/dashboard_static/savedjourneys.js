// Journeys stay in this browser. Treat stored values and feed suggestions
// like form input, including when the storage was written by an older page.
import { $, fill, h, list, str, vh } from "./dom.js";
import { preference } from "./planner.js";

const KEY = "dashboard.journeys.v1";
const MAX_PLANS = 24;
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const WEEK = [1, 2, 3, 4, 5, 6, 0];
const WEEKDAYS = WEEK.slice(0, 5);

function text(value, limit) {
  const s = str(value).trim();
  return s.length <= limit && !/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(s) ? s : "";
}

function checked(value) {
  const name = text(value?.name, 60);
  const plan = preference(value);
  if (!name || !plan || !text(plan.destination, 150) || new Set(plan.days).size !== plan.days.length) return null;
  return { name, ...plan };
}

function button(label, click, name = "") {
  return h("button", { type: "button", class: "quiet", on: { click } }, label, name && vh(" " + name));
}

function when(days) {
  if (days.length === 7) return "Every day";
  if (days.length === 5 && WEEKDAYS.every(d => days.includes(d))) return "Weekdays";
  return WEEK.filter(d => days.includes(d)).map(d => DAYS[d].slice(0, 3)).join(", ");
}

export function setUpJourneys(onChange) {
  const root = $("journey-editor");
  const warning = h("p", { role: "status" });
  const content = h("div");
  const suggestions = h("datalist", { id: "journey-destinations" });
  fill(root, content, suggestions, warning);
  let plans = [];
  let readable = true;
  let baseline;
  function load() {
    try {
      baseline = localStorage.getItem(KEY);
      const saved = baseline === null ? [] : baseline.length <= 65536 && JSON.parse(baseline);
      if (!Array.isArray(saved)) throw new Error("Invalid journeys");
      plans = saved.slice(0, MAX_PLANS).map(checked).filter(Boolean);
      fill(warning, plans.length === saved.length ? "" : "Some saved journeys could not be read.");
      return true;
    } catch {
      fill(warning, "Saved journeys are unavailable. Changes will last only until you reload this page.");
      return false;
    }
  }

  function reload() {
    if (!load()) return;
    render(0);
    onChange(plans);
  }

  function save(next, focus) {
    const commit = () => {
      if (readable) {
        try {
          // Storage events can be waiting behind this click. Check the list
          // itself before using an index from an older copy.
          if (localStorage.getItem(KEY) !== baseline) {
            fill(warning, "Journeys changed in another tab. Reloading will discard any unsaved edits. ",
              button("Reload journeys", reload));
            return;
          }
          const updated = JSON.stringify(next);
          localStorage.setItem(KEY, updated);
          baseline = updated;
          fill(warning);
        } catch {
          fill(warning, "This browser could not save your changes. They will be lost when you reload.");
        }
      }
      plans = next;
      render(focus);
      onChange(plans);
    };
    // Web Locks also cover simultaneous saves on secure origins.
    const locks = globalThis.navigator?.locks;
    if (readable && locks) {
      const original = plans;
      locks.request(KEY, () => { if (plans === original) commit(); }).catch(() => {
        fill(warning, "Could not save journeys. Try again.");
      });
    } else commit();
  }

  function render(focus) {
    const add = button("Add journey", () => edit(plans.length));
    const entries = plans.map((plan, i) => {
      const change = button("Edit", () => edit(i), plan.name);
      const remove = button("Delete", () => {
        const yes = button("Delete journey", () => save(plans.filter((_, j) => j !== i), i));
        const no = button("Cancel", () => render(i));
        fill(row, "Delete “" + plan.name + "”? ", yes, " ", no);
        no.focus();
      }, plan.name);
      const row = h("li", {}, h("strong", {}, plan.name), " · ", plan.destination, " by ", plan.by,
        " · ", when(plan.days), plan.buffer ? " · " + plan.buffer + " min extra" : "", " ", change, " ", remove);
      return row;
    });
    const full = plans.length >= MAX_PLANS;
    fill(content, entries.length ? h("ul", {}, entries) : null,
      full ? h("p", {}, "Delete a journey to add another.") : add);
    if (focus !== undefined) {
      const target = entries[focus] || (full ? entries.at(-1) : null);
      (target ? target.querySelector("button") : add).focus();
    }
  }

  function edit(index) {
    const plan = plans[index];
    const name = h("input", { id: "journey-name", required: true, maxlength: 60, value: plan?.name || "" });
    const destination = h("input", { id: "journey-destination", required: true, maxlength: 150,
      list: suggestions.id, value: plan?.destination || "" });
    const by = h("input", { id: "journey-by", type: "time", required: true, value: plan?.by || "" });
    const buffer = h("input", { id: "journey-buffer", type: "number", required: true,
      min: 0, max: 60, step: 1, value: plan?.buffer ?? 0 });
    const boxes = WEEK.map(day => h("input", { type: "checkbox", value: day,
      checked: (plan?.days || WEEKDAYS).includes(day) }));
    const error = h("p", { role: "alert" });
    function invalid(input, message) {
      fill(error, message);
      input.focus();
    }
    function submit(event) {
      event.preventDefault();
      if (!text(name.value, 60)) return invalid(name, "Enter a journey name of up to 60 characters.");
      if (!text(destination.value, 150)) return invalid(destination, "Enter a destination of up to 150 characters.");
      const days = boxes.filter(box => box.checked).map(box => Number(box.value));
      if (!days.length) return invalid(boxes[0], "Choose at least one day.");
      if (!/^\d{1,2}$/.test(buffer.value) || Number(buffer.value) > 60) {
        return invalid(buffer, "Enter 0 to 60 whole minutes.");
      }
      const item = checked({ name: name.value, destination: destination.value, days, by: by.value,
        buffer: Number(buffer.value) });
      if (!item) return invalid(by, "Enter an arrival time, such as 09:00.");
      const next = [...plans];
      next[index] = item;
      save(next, index);
    }
    fill(content, h("form", { on: { submit } },
      h("div", { class: "journey-fields" },
        h("label", {}, "Journey name", name), h("label", {}, "Destination", destination),
        h("label", {}, "Arrive by", by), h("label", {}, "Extra minutes before leaving", buffer)),
      h("fieldset", {}, h("legend", {}, "Travel days"),
        boxes.map((box, i) => h("label", {}, box, DAYS[WEEK[i]]))),
      error, h("button", { type: "submit", class: "quiet" }, "Save journey"), " ",
      button("Cancel", () => render(index))));
    name.focus();
  }

  readable = load();
  render();
  onChange(plans);
  return destinations => {
    const names = new Set(list(destinations).map(s => text(s, 150)).filter(Boolean));
    fill(suggestions, [...names].sort().map(value => h("option", { value })));
  };
}
