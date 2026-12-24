"""A dashboard browser's own journeys, through the actual editor controls."""

import pytest

from tests.dashboard.test_static import needs_node, run_js

EDITOR = """
import { h } from "./dom.js";
import { setUpJourneys } from "./savedjourneys.js";
const root = h("div", { id: "journey-editor" });
document.body.append(root);
let saved = null;
globalThis.localStorage = {
  getItem() { return saved; },
  setItem(key, value) { saved = value; },
};
const events = [];
const start = () => setUpJourneys(plans => events.push(plans));
const find = selector => root.querySelector(selector);
function fire(el, type) {
  const listener = el.listeners.find(([t]) => t === type)[1];
  listener({ preventDefault() {} });
}
function click(label) {
  fire(root.querySelectorAll("button").find(b => b.firstChild.textContent === label), "click");
}
function set(name, value) {
  find("#journey-" + name).value = value;
}
function submit() { fire(find("form"), "submit"); }
function enter(name) {
  click("Add journey");
  set("name", name);
  set("destination", " Glossop ");
  set("by", "09:15");
  set("buffer", "5");
}
"""


@needs_node
def test_save_edit_cancel_delete_and_reopen():
    result = run_js(EDITOR + """
        start();
        enter(" Work ");
        submit();
        enter("Club");
        for (const box of root.querySelectorAll('input[type="checkbox"]')) box.checked = box.value === "0";
        submit();
        click("Edit");
        set("name", "Do not keep");
        click("Cancel");
        click("Edit");
        set("buffer", "60");
        submit();
        start();
        click("Delete");
        click("Cancel");
        click("Delete");
        click("Delete journey");
        console.log(JSON.stringify({events, saved: JSON.parse(saved), focus: document.activeElement.textContent}));
    """)
    empty, first, both, edited, reloaded, final = result["events"]
    assert empty == []
    assert first == [{"name": "Work", "destination": "Glossop", "days": [1, 2, 3, 4, 5], "by": "09:15", "buffer": 5}]
    assert both == [*first, {**first[0], "name": "Club", "days": [0]}]
    assert edited == reloaded == [{**first[0], "buffer": 60}, both[1]]
    assert final == result["saved"] == [both[1]]
    assert result["focus"] == "Edit Club"


@needs_node
def test_suggestions_are_plain_text_and_do_not_replace_unsaved_fields():
    result = run_js(EDITOR + """
        const suggest = start();
        enter("Evening");
        suggest(["Glossop", " Glossop ", null, {}, "", "<b>Leeds</b>", "x".repeat(151)]);
        const options = find("datalist").options.map(option => option.value);
        suggest(["York"]);
        console.log(JSON.stringify([options, find("datalist").options.map(o => o.value),
          find("#journey-destination").value, find("#journey-name").value, events]));
    """)
    assert result == [["<b>Leeds</b>", "Glossop"], ["York"], " Glossop ", "Evening", [[]]]


@needs_node
def test_invalid_forms_do_not_replace_saved_values():
    result = run_js(EDITOR + """
        start();
        enter("Work");
        submit();
        const initial = saved;
        click("Edit");
        const problems = [];
        for (const [field, invalid] of [["name", " "], ["name", "x".repeat(61)], ["destination", ""],
             ["by", "24:00"], ["buffer", ""], ["buffer", "2.5"], ["buffer", "61"], ["buffer", "-1"]]) {
          const input = find("#journey-" + field);
          const before = input.value;
          set(field, invalid);
          submit();
          problems.push(document.activeElement === input && !!find('[role="alert"]').textContent);
          set(field, before);
        }
        for (const box of root.querySelectorAll('input[type="checkbox"]')) box.checked = false;
        submit();
        console.log(JSON.stringify([problems, initial === saved, events.length, find('[role="alert"]').textContent]));
    """)
    assert result == [[True] * 8, True, 2, "Choose at least one day."]


@needs_node
def test_bad_stored_entries_are_ignored_without_writing_on_load():
    result = run_js(EDITOR + """
        const valid = { name: "<em>Work</em>", destination: "York", by: "08:15", days: [0], buffer: 0 };
        saved = JSON.stringify([valid, null, {}, {...valid, name: 42}, {...valid, days: [1, 1]},
          {...valid, destination: []}, {...valid, days: [7]}, {...valid, by: "9"}, {...valid, buffer: "3"}]);
        const before = saved;
        start();
        console.log(JSON.stringify([events[0], before === saved, find("strong").textContent, !!find("em")]));
    """)
    assert result == [[{"name": "<em>Work</em>", "destination": "York", "by": "08:15", "days": [0], "buffer": 0}],
                      True, "<em>Work</em>", False]


@needs_node
@pytest.mark.parametrize("fault", ["read", "write", "json"])
def test_storage_failures_leave_the_editor_usable_and_warn_the_reader(fault):
    result = run_js(EDITOR + f'const fault = "{fault}";' + """
        if (fault === "read") localStorage.getItem = () => {throw Error("blocked")};
        if (fault === "write") localStorage.setItem = () => {throw Error("full")};
        if (fault === "json") saved = "{";
        start();
        enter("Work");
        submit();
        console.log(JSON.stringify([events[0], events[1][0].name, find('[role="status"]').textContent]));
    """)
    assert result[:2] == [[], "Work"]
    assert "reload" in result[2]


@needs_node
@pytest.mark.parametrize("operation", ["save", "delete"])
def test_other_tabs_changes_are_not_overwritten_and_a_draft_survives(operation):
    result = run_js(EDITOR + f'const operation = "{operation}";' + """
        start();
        enter("First");
        submit();
        if (operation === "save") {
          click("Edit");
          set("name", "My draft");
        } else click("Delete");
        const other = JSON.parse(saved);
        other[0].name = "Updated elsewhere";
        saved = JSON.stringify(other);
        if (operation === "save") submit();
        else click("Delete journey");
        const after = [JSON.parse(saved)[0].name, find("#journey-name")?.value,
          find('[role="status"]').textContent];
        click("Reload journeys");
        console.log(JSON.stringify([...after, events.at(-1)[0].name, find("strong").textContent]));
    """)
    assert result[:2] == ["Updated elsewhere", "My draft" if operation == "save" else None]
    assert "another tab" in result[2]
    assert result[3:] == ["Updated elsewhere", "Updated elsewhere"]
