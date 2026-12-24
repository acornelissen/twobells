import { $, h, patch, focusKey, refocus, openDialog, setUpDialog, setText } from "./dom.js";
import { reminderList, removeReminder } from "./alerts.js";

export function setUpReminders(changed) {
  const button = $("reminders");
  const dialog = $("reminders-dialog");
  const list = $("reminders-list");
  let rows = new Map();
  function draw() {
    const items = reminderList(rows);
    setText(button, items.length ? `Reminders (${items.length})` : "Reminders");
    if (!dialog.open) return;
    const focus = focusKey();
    patch(list, items.length ? items.map(({ id, name, status }) =>
      h("div", { class: "reminder-entry" },
        h("div", {}, h("strong", {}, status), h("div", {}, name)),
        h("button", { class: "quiet", type: "button", "aria-label": "Remove reminder for " + name,
          dataset: { id, focusKey: "remove-" + id } }, "Remove"))) :
      h("p", {}, "No reminders. Choose Remind me on a departure to add one."));
    refocus(focus, "reminders-title");
  }
  setUpDialog(dialog);
  button.addEventListener("click", () => { openDialog(dialog, button); draw(); });
  list.addEventListener("click", (event) => {
    const id = event.target.closest("button")?.dataset.id;
    if (!id) return;
    removeReminder(id);
    draw();
    changed();
  });
  return (current, enabled) => {
    button.hidden = !enabled;
    if (!enabled && dialog.open) dialog.close();
    rows = current;
    if (enabled) draw();
  };
}
