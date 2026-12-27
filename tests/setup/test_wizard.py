"""Static checks on the setup wizard's browser files, as for the dashboard's.

The page runs under setupapi.PAGE_HEADERS (`script-src 'self'; style-src
'self'`), sets server text only as text, and borrows the dashboard's dom.js,
icons.js, vendored Leaflet and Inter through the paths setupapi.static_files()
serves. These tests keep it that way without a browser.

The script is wizard.js and the modules beside it, one per step and a few
they share; the checks on a step's code read that step's module.
"""

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from urllib.parse import urljoin

import pytest

from tests.contrast import assert_contrast
from tests.paths import FIXTURES, ROOT
from twobells.settings.schema import keys
from twobells.setup import keytest
from twobells.setup.api import PAGE_HEADERS, static_files

DASHBOARD = ROOT / "src" / "twobells" / "dashboard_static"

# The wizard offers only the keys every view uses; each view's own are on its settings tab.
KEYS = keys("general")

STATIC = ROOT / "src" / "twobells" / "wizard_static"
OWN = sorted(p for p in STATIC.rglob("*") if p.is_file())
PREFIX = "http://pi.local/setup/"  # any prefix ending in a slash
STEPS = ("home", "station", "stops", "trams", "walk", "keys", "views", "show", "finish", "done")
SCRIPTS = ("api.js", "finish.js", "home.js", "keys.js", "maps.js", "presets.js", "roads.js", "say.js", "state.js",
           "station.js",
           "steps.js", "stops.js", "trams.js", "views.js", "walk.js", "wizard.js")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []  # (tag, attrs)
        self.inline_script = False
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        self._in_script = tag == "script"

    def handle_startendtag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_script = True


def _page():
    parser = _Page()
    parser.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    return parser


def _ids():
    return {attrs["id"]: (tag, attrs) for tag, attrs in _page().elements if "id" in attrs}


def _js(name):
    return (STATIC / name).read_text(encoding="utf-8")


def _all_js():
    """Every module's text, for checks on the script as a whole."""
    return "\n".join(_js(name) for name in SCRIPTS)


def _served(url):
    """The file a host answers a URL under the prefix with, per static_files()."""
    assert url.startswith(PREFIX), f"{url} is outside the wizard's prefix"
    return static_files().get(url.removeprefix(PREFIX))


def test_only_the_listed_files_are_shipped_and_each_is_served():
    assert [p.name for p in OWN] == sorted(["index.html", "wizard.css", *SCRIPTS])
    served = {path for path in static_files() if path.startswith("wizard_static/")}
    assert served == {f"wizard_static/{p.name}" for p in OWN if p.name != "index.html"}


def test_every_served_file_exists():
    for path in static_files().values():
        assert path.is_file(), path


def test_page_has_no_inline_script_style_or_handlers():
    page = _page()
    assert not page.inline_script
    assert "style" not in [tag for tag, _ in page.elements]
    for tag, attrs in page.elements:
        assert "style" not in attrs, f"<{tag}> has a style attribute"
        assert not [name for name in attrs if name.startswith("on")], f"<{tag}> has a handler attribute"
        if tag == "script":
            assert attrs.get("src") and attrs.get("type") == "module"


def test_page_references_resolve_to_served_files():
    refs = [attrs.get(name) for _, attrs in _page().elements for name in ("href", "src")]
    refs = [ref for ref in refs if ref and not ref.startswith(("#", "https://"))]
    assert "wizard_static/wizard.js" in refs
    for ref in refs:
        assert not ref.startswith("/"), f"{ref}: relative, so any prefix works"
        found = _served(urljoin(PREFIX, ref))
        assert found is not None and found.is_file(), ref


IMPORT = re.compile(
    r"""(?:\bimport\s*\(\s*|\bimport\s+(?:[\w*{}\s,$]+\s+from\s+)?|\bexport\s+[\w*{}\s,$]+\s+from\s+)["']([^"']+)["']"""
)


@pytest.mark.parametrize("name", SCRIPTS)
def test_js_imports_resolve_to_served_files(name):
    js_url = urljoin(PREFIX, f"wizard_static/{name}")
    specs = IMPORT.findall(_js(name))
    assert "../dashboard_static/dom.js" in specs
    for spec in specs:
        assert spec.startswith(("./", "../")), f"bare or absolute import {spec!r}"
        assert (STATIC / spec).resolve().is_file(), spec  # in the source tree
        found = _served(urljoin(js_url, spec))  # and where a host serves it
        assert found is not None and found.resolve() == (STATIC / spec).resolve(), spec
    # The dashboard's modules the wizard imports may import nothing the host doesn't serve.
    for borrowed in ("dom.js", "icons.js", "basemap.js"):
        url = urljoin(PREFIX, f"dashboard_static/{borrowed}")
        for spec in IMPORT.findall((DASHBOARD / borrowed).read_text(encoding="utf-8")):
            found = _served(urljoin(url, spec))
            assert found is not None and found.resolve() == (DASHBOARD / spec).resolve(), (borrowed, spec)


def test_leaflet_resolves_to_served_files():
    basemap = (DASHBOARD / "basemap.js").read_text(encoding="utf-8")
    base = re.search(r'const LEAFLET = "([^"]+)"', basemap).group(1)
    module = re.search(r'import\("([^"]+)"\)', basemap).group(1)
    for spec in (f"{base}leaflet.css", module):
        assert _served(urljoin(urljoin(PREFIX, "dashboard_static/basemap.js"), spec)) is not None, spec


def test_inter_resolves_to_the_dashboards_served_copy():
    css = (STATIC / "wizard.css").read_text(encoding="utf-8")
    [src] = re.findall(r'src: url\("([^"]+)"\) format\("woff2"\)', css)
    found = _served(urljoin(urljoin(PREFIX, "wizard_static/wizard.css"), src))
    assert found is not None and found.resolve() == (DASHBOARD / "vendor/inter-4.1/InterVariable.woff2").resolve()
    assert re.search(r'--font: "Inter", system-ui', css)


def _icon_names():
    return set(re.findall(r'^  "([a-z-]+)": \[', (DASHBOARD / "icons.js").read_text(encoding="utf-8"), re.M))


def test_every_icon_the_wizard_asks_for_is_in_the_set():
    asked = set()
    for name in SCRIPTS:
        for call in re.findall(r"\bicon\(([^()]*)\)", _js(name)):
            asked.update(re.findall(r'"([a-z-]+)"', call))
    assert asked and asked <= _icon_names(), asked - _icon_names()


PICTOGRAPHS = re.compile("[←-⇿⌀-⏿①-⓿■-➿⬀-⯿︎️]")


def test_no_text_glyphs_stand_in_for_icons():
    # They fall back to whatever font has them, so they come out at odd sizes.
    for path in OWN:
        found = PICTOGRAPHS.findall(path.read_text(encoding="utf-8"))
        assert not found, f"{path.name}: {found}"


def test_a_done_step_shows_a_tick_and_says_so():
    steps = _between(_js("steps.js"), "export function numberSteps", "export function go")
    assert 'item.append(icon("check"), h("span", { class: "vh" }, " (done)"))' in steps
    css = (STATIC / "wizard.css").read_text(encoding="utf-8")
    assert ".progress li:not(.done) .icon, .progress li:not(.done) .vh { display: none; }" in css


def test_every_box_to_type_in_is_styled_full_size():
    # A box the stylesheet doesn't name is drawn by the browser, a sliver
    # below the 24 px a target needs, as the tram search's was.
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    types = set(re.findall(r'<input[^>]*\btype="(\w+)"', page)) | set(re.findall(r'\btype: "(\w+)"', _all_js()))
    typed = types - {"checkbox", "radio", "hidden", "submit", "button", "module"}
    assert typed >= {"text", "number", "search"}
    css = (STATIC / "wizard.css").read_text(encoding="utf-8")
    rule = re.search(r"^(input\[type=[^{]+)\{[^}]*min-height: 2\.75rem;", css, re.M)
    assert rule
    assert {t for t in typed if f'input[type="{t}"]' not in rule[1]} == set()


STATIC_IMPORT = re.compile(r"""^\s*import\s+(?:[^"'();]*?\s+from\s+)?["']([^"']+)["']""", re.M)


def test_leaflet_loads_only_when_a_map_opens():
    assert STATIC_IMPORT.findall(_js("wizard.js")) == [
        "../dashboard_static/dom.js", "./api.js", "./finish.js", "./home.js", "./keys.js", "./presets.js", "./say.js",
        "./state.js", "./station.js", "./steps.js", "./stops.js", "./trams.js", "./views.js", "./walk.js",
    ]
    # No module loads Leaflet up front: maps.js has the dashboard's basemap.js import it
    # when the first map opens.
    for name in SCRIPTS:
        assert not [spec for spec in STATIC_IMPORT.findall(_js(name)) if "leaflet" in spec], name
    assert not [name for name in SCRIPTS if "leaflet-src" in _js(name)]
    assert '"../dashboard_static/basemap.js"' in _js("maps.js")
    assert "L = await loadLeaflet();" in _js("maps.js")


BANNED = [
    (re.compile(r"\binnerHTML\b"), "innerHTML"),
    (re.compile(r"\bouterHTML\b"), "outerHTML"),
    (re.compile(r"\binsertAdjacentHTML\b"), "insertAdjacentHTML"),
    (re.compile(r"\bdocument\.write"), "document.write"),
    (re.compile(r"\beval\s*\("), "eval("),
    (re.compile(r"\bnew\s+Function\b"), "new Function"),
    (re.compile(r"""setAttribute\(\s*["'`]style"""), "setAttribute('style'"),
    (re.compile(r"""setTimeout\(\s*["'`]"""), "string setTimeout"),
    (re.compile(r"""setInterval\(\s*["'`]"""), "string setInterval"),
    (re.compile(r"\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b"), "browser storage"),
    (re.compile(r"\bconsole\.\w+\("), "console logging"),
    # Leaflet parses a string it is given as content as HTML: popups, tooltips and icons get nodes.
    (re.compile(r"""\.(?:bindPopup|bindTooltip|setContent)\(\s*["'`]"""), "Leaflet content given a string"),
    (re.compile(r"""\bhtml:\s*["'`]"""), "divIcon html given a string"),
]


@pytest.mark.parametrize("path", OWN, ids=lambda p: p.name)
def test_no_html_sinks_storage_or_logging(path):
    text = path.read_text(encoding="utf-8")
    found = [name for pattern, name in BANNED if pattern.search(text)]
    assert not found, f"{path.name} uses {found}"


def test_leaflet_gets_nodes_never_strings():
    text = _all_js()
    calls = re.findall(r"\.bind(?:Popup|Tooltip)\(\s*([^,)]+)", text)
    assert calls
    for call in calls:
        assert call.strip().startswith("h("), call
    icons = re.findall(r"divIcon\(\{\s*html:\s*([^,]+)", text)
    assert icons and all(icon.strip().startswith("h(") for icon in icons), icons
    assert "const map = makeMap(" in text  # basemap.js leaves the credit to our own text under each map
    assert "matchMedia" not in text  # dom.js's reduceMotion, through makeMap
    assert "keyboard: false" in text  # markers repeat the list, so they aren't extra tab stops


def test_the_api_is_called_by_relative_url_with_the_csrf_token():
    text = _js("api.js")
    assert "fetch(`api/${name}`" in text and 'fetch("api/session"' in text
    assert '"X-CSRF-Token": state.csrf' in text and 'credentials: "same-origin"' in text
    assert [name for name in SCRIPTS if "fetch(" in _js(name)] == ["api.js"]
    assert not re.search(r"""fetch\(\s*["'`](/|https?:)""", _all_js())


def test_key_inputs_are_write_only():
    text = _js("keys.js")
    draw = text[text.index("function drawKeys"):text.index("function enterKeys")]
    assert 'autocomplete: "off"' in draw and "value:" not in draw  # never filled in from the server
    assert "keyTestButton(key.name, input)" in draw  # the hook for "Test this key" (bead 0fm.8)


def _between(text, start, end):
    return text[text.index(start):text.index(end)]


def test_key_test_says_its_result_politely_in_words():
    text = _js("keys.js")
    hook = _between(text, "function keyTestButton", "function signUp")
    assert 'type: "button"' in hook and '"Test this key"' in hook
    assert 'role: "status", "aria-live": "polite"' in hook
    # Every state the host can answer has an icon and words; the icon is
    # hidden from screen readers (icons.js), which read the words.
    found = re.findall(r'(\w+): \["([^"]+)", "([^"]+)"\]', _between(text, "const RESULTS", "function showResult"))
    results = {state: (shape, words) for state, shape, words in found}
    assert set(keytest.STATES) <= set(results)
    assert all(shape in _icon_names() and words for shape, words in results.values())
    assert 'fill(region, icon(shape), h("strong", {}, `${words}:`)' in text
    css = (STATIC / "wizard.css").read_text(encoding="utf-8")
    for state in keytest.STATES:
        assert re.search(r"\.key-result-%s\b[^{]*\{ color: var\(--(ok-fg|bad-fg|late-fg)\); \}" % state, css), state


def test_the_wizard_says_nothing_of_the_keys_on_the_views_tabs():
    # TransportAPI's and the dashboard's own keys are signed up for and tested on their tabs.
    text = _all_js()
    for gone in ("TAPI", "TransportAPI", "RDM_DETAILS_API_KEY", "RDM_KB_API_KEY", "LOOKUP_WARNING", "confirm("):
        assert gone not in text, gone
    assert 'call("testkey", body)' in _between(_js("keys.js"), "async function testKey", "function keyTestButton")


def test_every_key_on_the_page_says_how_to_get_it():
    text = _js("keys.js")
    sign_up = _between(text, "const SIGN_UP", "const TESTED")
    assert re.findall(r"^  (\w+): \[$", sign_up, re.MULTILINE) == [name for name, _, _ in KEYS]
    assert "The full guide (opens in a new tab)" in text and 'rel: "noopener noreferrer"' in text


def test_every_key_the_wizard_offers_has_a_test_button():
    text = _js("keys.js")
    tested = set(re.findall(r'"([A-Z_]+)"', _between(text, "const TESTED", "const RESULTS")))
    assert tested == {name for name, _, _ in KEYS}
    assert tested <= set(keytest.KEY_NAMES)


# Accessibility.


def test_page_is_british_english_and_says_what_it_is():
    page = _page()
    assert [attrs for tag, attrs in page.elements if tag == "html"] == [{"lang": "en-GB"}]
    # The page is the Pi's and the dashboard's: each host names it in begin's
    # answer, set as text, so until then it says only what it is for.
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<title>Setup</title>" in html and '<h1 id="title">Setup</h1>' in html
    assert "board" not in _between(html, "<title>", "<main")
    begin = _between(_js("wizard.js"), "async function begin", "begin();")
    assert 'state.title = str(data.title).slice(0, 60) || state.title;' in begin
    assert 'fill($("title"), state.title);' in begin
    assert "document.title = `${TITLES[step]}: ${state.title}`;" in _js("steps.js")


BOARD = re.compile(r"\bboards?\b", re.IGNORECASE)
PRODUCTS = re.compile(r"Live (Fastest )?Departure Boards?")  # Rail Data Marketplace's names, not the host


def test_the_script_says_the_hosts_noun_never_board():
    # The dashboard's wizard says "dashboard": every "board" the person reads
    # comes from begin's noun, and "board" is only the default until then.
    text = _all_js()
    code = re.sub(r"(^\s*|\s)//.*$", "", text, flags=re.MULTILINE)  # comments aren't read by anyone
    lines = [line.strip() for line in PRODUCTS.sub("", code).splitlines() if BOARD.search(line)]
    assert lines == ['noun: "board",']
    for words in ("Label on the ${state.noun}", "The ${state.noun} didn't answer",
                  "the ${state.noun} has nothing to show"):
        assert words in text, words


def test_the_page_says_the_hosts_noun_never_board():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    nouns = re.findall(r"<span data-noun>board</span>", html)
    assert len(nouns) == 4
    assert not BOARD.search(html.replace("<span data-noun>board</span>", "")), "a board not set from begin's noun"
    begin = _between(_js("wizard.js"), "async function begin", "begin();")
    # Only a plain word, and set as text.
    assert "if (NOUN.test(str(data.noun))) state.noun = data.noun;" in begin
    assert 'for (const el of document.querySelectorAll("[data-noun]")) el.textContent = state.noun;' in begin


def test_each_step_is_a_section_with_a_focusable_heading():
    ids = _ids()
    for step in STEPS:
        tag, attrs = ids[f"step-{step}"]
        assert tag == "section" and attrs["aria-labelledby"] == f"{step}-heading" and "hidden" in attrs
        tag, attrs = ids[f"{step}-heading"]
        assert tag == "h2" and attrs.get("tabindex") == "-1"
    assert "$(`${step}-heading`).focus()" in _js("steps.js")


def test_the_steps_are_numbered_for_those_shown():
    # Seven steps, or eight where there are views to choose: the headings and
    # the progress list are numbered for the steps shown.
    ids = _ids()
    numbered = [step for step in STEPS if step != "done"]
    assert [attrs["data-step"] for tag, attrs in _page().elements if tag == "li" and "data-step" in attrs] == numbered
    for step in numbered:
        assert ids[f"{step}-number"][0] == "span"
    text = _js("steps.js")
    number = _between(text, "function numberSteps", "// One action at a time")
    assert 'STEPS.filter((step) => (step !== "views" || state.askViews) && (step !== "show" || state.askShow)' in text
    assert '(step !== "trams" || state.askTrams)' in text
    assert "item.hidden = !counted.includes(item.dataset.step);" in number
    assert "fill($(`${step}-number`), `Step ${i + 1} of ${counted.length}:`)" in number
    # Each Back goes to the step before among those shown: past the views step
    # when it isn't asked (see the behaviour tests below).
    assert "back.dataset.back = i ? counted[i - 1] : LEAVE;" in number
    assert ids["finish-back"][1]["data-back"] == "show"
    begin = _between(_js("wizard.js"), "async function begin", "begin();")
    assert begin.index("numberSteps();") < begin.index('go("home"')


def test_the_views_step_is_a_group_of_labelled_checkboxes_with_its_error_described():
    ids = _ids()
    tag, attrs = ids["views-set"]
    assert tag == "fieldset" and attrs["aria-describedby"].split() == ["views-hint", "views-error"]
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    fieldset = page[page.index('<fieldset id="views-set"'):]
    fieldset = fieldset[:fieldset.index("</fieldset>")]
    assert "<legend>Show the departures on</legend>" in fieldset and 'id="views-list"' in fieldset
    assert ids["views-error"][1]["class"] == "error" and "hidden" in ids["views-error"][1]
    assert ids["views-next"][0] == "button"
    draw = _between(_js("views.js"), "function drawViews", "const firstView")
    # A real checkbox each, with its own label and the view's hint and the error described.
    assert 'type: "checkbox", id, value: view.name' in draw
    assert 'h("label", { for: id }, view.label)' in draw
    assert '"aria-describedby": view.hint ? `${id}-hint views-error` : "views-error"' in draw
    assert 'h("p", { class: "hint", id: `${id}-hint` }, view.hint)' in draw
    # Text from the server goes in as text only.
    assert "view.label" in draw and "innerHTML" not in draw


def test_the_views_step_asks_only_when_there_is_a_choice_and_needs_one_ticked():
    begin = _between(_js("wizard.js"), "async function begin", "begin();")
    assert "state.askViews = state.views.length > 1;" in begin
    # One view offered: sent as chosen, without asking.
    assert "state.chosenViews = state.views.length === 1 ? [state.views[0].name] : [];" in begin
    assert "VIEW.test(str(v.name))" in begin
    keys, views = _js("keys.js"), _js("views.js")
    leave_keys = keys[keys.index("function leaveKeys"):]  # the last in keys.js
    assert leave_keys.count("if (state.askViews) enterViews();") == 1
    leave = views[views.index("function leaveViews"):]  # the last in views.js
    assert 'refuse("views", "Tick at least one view, or the departures show nowhere.", firstView())' in leave
    assert leave.index("if (!chosen.length)") < leave.index("enterFinish();")
    # Those on now ticked; with none on, the first offered (the board, where there is one).
    assert "const ticked = state.viewsOn.length ? state.viewsOn : [state.views[0].name];" in views
    payload = _between(_js("finish.js"), "function payload", "async function save")
    assert "if (state.chosenViews.length) body.views = state.chosenViews;" in payload


def test_the_done_links_come_from_finish():
    text = _js("finish.js")
    done = _between(text, "function finished", "function setUpFinish")
    assert "list(data.links).map(obj).filter((l) => l && str(l.label) && LINK.test(str(l.href)))" in done
    assert 'h("a", { href: l.href }, l.label)' in done


def test_announcements_have_one_polite_region_one_alert_and_the_job_status():
    elements = _page().elements
    live = sorted((attrs["id"], attrs["aria-live"]) for _, attrs in elements if "aria-live" in attrs)
    assert live == [("job-status", "polite"), ("live", "polite")]
    assert [attrs["id"] for _, attrs in elements if attrs.get("role") == "alert"] == ["alert"]
    ids = _ids()
    assert ids["job-progress"][0] == "progress"


def test_every_control_has_a_label_and_its_error_is_described():
    elements = _page().elements
    labelled = {attrs["for"] for tag, attrs in elements if tag == "label"}
    ids = _ids()
    for tag, attrs in elements:
        if tag == "input":
            assert attrs["id"] in labelled, attrs["id"]
            error = f"{attrs['id']}-error"
            if error in ids:
                assert error in attrs.get("aria-describedby", "").split(), attrs["id"]
        if tag == "button":
            assert attrs.get("type") in ("button", "submit"), attrs
    for name in ("station", "stops", "views"):
        assert f"{name}-error" in ids[f"{name}-set"][1]["aria-describedby"]


def test_map_toggles_say_whether_they_are_open():
    ids = _ids()
    for name in ("home", "station", "stops"):
        tag, attrs = ids[f"{name}-map-toggle"]
        assert tag == "button" and attrs["aria-expanded"] == "false" and attrs["aria-controls"] == f"{name}-map-box"
        assert "hidden" in ids[f"{name}-map-box"][1]
        assert ids[f"{name}-map"][1].get("role") == "region"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert html.count("OpenStreetMap contributors") == 3


def _palette(path, name):
    css = path.read_text(encoding="utf-8")
    match = re.search(r"/\* theme: %s \*/[^{]*\{(?:[^{}]*\{)?([^{}]*)\}" % name, css)
    assert match, name
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})\b", match.group(1)))


def _palettes():
    light, dark = (_palette(STATIC / "wizard.css", name) for name in ("light", "dark"))
    return {"light": light, "dark": {**light, **dark}}


def test_the_colours_are_the_dashboards():
    # The same names mean the same colours as on the dashboard's modern look;
    # only the map pins' are the wizard's own.
    dashboard = {theme: _palette(DASHBOARD / "app.css", f"modern-{theme}") for theme in ("light", "dark")}
    for theme, tokens in _palettes().items():
        own = {name: value for name, value in tokens.items() if not name.startswith("pin-")}
        assert own == {name: dashboard[theme][name] for name in own}, theme


TEXT_PAIRS = [
    ("fg", "bg"), ("fg", "surface"), ("muted", "surface"), ("muted", "bg"), ("accent", "surface"),
    ("accent-fg", "accent"), ("bad-fg", "surface"), ("ok-fg", "surface"), ("late-fg", "late-bg"),
    ("late-fg", "surface"),
    # Notes, the chosen place and tags on their quiet tint.
    ("fg", "surface-2"), ("ok-fg", "surface-2"), ("muted", "surface-2"),
    ("pin-fg", "pin-bg"), ("pin-fg", "pin-chosen-bg"), ("pin-fg", "pin-home-bg"),
]
OUTLINE_PAIRS = [("focus", "bg"), ("focus", "surface"), ("edge", "surface"), ("edge", "bg"), ("bad-fg", "surface")]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_theme_contrast(theme):
    assert_contrast(theme, _palettes()[theme], TEXT_PAIRS, OUTLINE_PAIRS)


def test_targets_are_big_enough():
    css = (STATIC / "wizard.css").read_text(encoding="utf-8")
    button = re.search(r"\nbutton \{([^}]*)\}", css).group(1)
    assert "min-height: 2.75rem" in button and "min-width: 2.75rem" in button
    assert re.search(r"\.option \{[^}]*min-height: 2\.75rem", css)
    assert re.search(r"\.option input \{[^}]*width: 1\.5rem; height: 1\.5rem", css)  # 24 px
    assert re.search(r"\.links a \{[^}]*display: inline-block;[^}]*min-height: 1\.5rem", css)


def test_page_headers_allow_only_what_the_page_needs():
    csp = PAGE_HEADERS["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src 'self';" in csp and "style-src 'self';" in csp
    assert "font-src 'self';" in csp
    assert "unsafe" not in csp and "connect-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "img-src 'self' data: https://tile.openstreetmap.org" in csp
    assert PAGE_HEADERS["X-Content-Type-Options"] == "nosniff" and PAGE_HEADERS["Cache-Control"] == "no-store"


# The roads for the bus maps, found after the search: a progress bar and a
# choice to wait for them or carry on.


def test_the_roads_have_a_named_progress_bar_their_count_beside_it_and_two_buttons():
    ids = _ids()
    assert "hidden" in ids["roads-box"][1]
    tag, bar = ids["roads-progress"]
    assert tag == "progress" and "roads-count" in bar.get("aria-describedby", "").split()
    assert ids["roads-intro"][1].get("tabindex") == "-1"  # focus goes there when the choice appears
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<label for="roads-progress" class="vh">Roads for the bus maps</label>' in html  # its name
    assert re.search(r'<button type="button" id="roads-wait"[^>]*>Wait for the roads</button>', html)
    assert re.search(r'<button type="button" id="roads-on"[^>]*>Carry on</button>', html)
    # In the finish step, after the search's box and before Save.
    finish = _between(html, '<section id="step-finish"', '<section id="step-done"')
    assert finish.index('id="job-box"') < finish.index('id="roads-box"') < finish.index('id="finish-actions"')


def test_saving_waits_on_the_roads_and_the_done_step_says_if_they_are_still_being_found():
    text = _js("finish.js")
    save = _between(text, "async function save", "function finished")
    assert save.index("await search()") < save.index("await followRoads(job)") < save.index('call("finish"')
    assert 'roads === "found" ? "Found the roads for the bus maps. Saving…" : "Saving…"' in save
    done = _between(text, "function finished", "function setUpFinish")
    assert 'roads === "carried"' in done and "still being found" in done


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node isn't installed: the page's behaviour tests need it")

# The roads' part of the finish step on a fake page, and an api/job that
# answers each of STATUSES in turn (the last again once they run out).
# Only roads.js and what it imports load, so only what the test calls runs.
ROADS_PAGE = """
import "FAKE_DOM";
const proto = Object.getPrototypeOf(document.createElement("p"));
proto.focus = function () { document.activeElement = this; };
for (const id of ["job-box", "roads-box", "roads-intro", "roads-progress", "roads-count", "roads-wait",
                  "roads-on", "live", "alert"]) {
  const el = document.createElement(id === "roads-progress" ? "progress" : "div");
  el.setAttribute("id", id);
  if (id === "roads-box") el.hidden = true;
  document.body.append(el);
}
const said = [];
Object.defineProperty(document.getElementById("live"), "textContent", {
  set(text) { if (text) said.push(text); }, get() { return ""; } });
const statuses = STATUSES;
let asked = 0;
globalThis.fetch = (url) => {
  if (url !== "api/job") return new Promise(() => {});
  const job = statuses[Math.min(asked++, statuses.length - 1)];
  return Promise.resolve({ ok: true, status: 200, headers: { get: () => "application/json" },
                           json: async () => ({ job }) });
};
const $ = (id) => document.getElementById(id);
const click = (id) => { for (const [type, fn] of $(id).listeners) if (type === "click") fn({ currentTarget: $(id) }); };
const { followRoads, setUpRoads } = await import("./roads.js");
setUpRoads();
"""


def run_roads(statuses, script):
    prelude = ROADS_PAGE.replace("FAKE_DOM", (FIXTURES / "fake_dom.mjs").as_uri())
    prelude = prelude.replace("STATUSES", json.dumps(statuses))
    done = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], cwd=STATIC,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _roads(state, done, total=140):
    return {"state": "done", "step": "", "done": 0, "total": 0, "message": "Found 1",
            "found": {"operators": ["BNML"]}, "roads": {"state": state, "done": done, "total": total}}


@needs_node
def test_waiting_for_the_roads_follows_them_to_the_end_saying_so_now_and_then():
    statuses = [_roads("running", n) for n in (20, 40, 70, 100, 140)] + [_roads("done", 140)]
    found = run_roads(statuses, """
        const pending = followRoads(START, 1);
        const shown = { box: $("roads-box").hidden, jobBox: $("job-box").hidden, focus: document.activeElement.id,
                        count: $("roads-count").textContent, max: $("roads-progress").max,
                        value: $("roads-progress").value };
        click("roads-wait");
        const outcome = await pending;
        await new Promise(resolve => process.once("beforeExit", resolve));  // all announcements delivered
        console.log(JSON.stringify({ outcome, shown, said, asked, wait: $("roads-wait").getAttribute("aria-disabled"),
                                     box: $("roads-box").hidden, count: $("roads-count").textContent,
                                     max: $("roads-progress").max, value: $("roads-progress").value }));
    """.replace("START", json.dumps(_roads("running", 0))))
    assert found["outcome"] == "found" and found["asked"] == 6
    assert found["shown"] == {"box": False, "jobBox": True, "focus": "roads-intro",
                              "count": "Finding the roads for the bus maps: 0 of 140", "max": 140, "value": 0}
    # Said at the start, when waiting, and at each quarter: never every road.
    assert found["said"] == [
        "The timetable is built. Finding the roads for the bus maps: 0 of 140. Wait for them, or carry on.",
        "Waiting for the roads. Setup saves once they are found.",
        "Finding the roads for the bus maps: 40 of 140",
        "Finding the roads for the bus maps: 70 of 140",
    ]
    assert found["wait"] == "true" and found["box"] is True
    assert (found["count"], found["max"], found["value"]) == ("Finding the roads for the bus maps: 140 of 140", 140, 140)


@needs_node
def test_carrying_on_leaves_the_roads_to_finish_on_their_own_at_once():
    found = run_roads([_roads("running", 10)], """
        // Carry on must resolve even when the first poll timer never fires.
        import { mock } from "node:test";
        mock.timers.enable({ apis: ["setTimeout"] });
        const pending = followRoads({ ...statuses[0] }, 500);
        click("roads-on");
        const outcome = await pending;
        console.log(JSON.stringify({ outcome, asked, box: $("roads-box").hidden }));
    """)
    assert found == {"outcome": "carried", "asked": 0, "box": True}


@needs_node
@pytest.mark.parametrize("statuses", [
    [_roads("cancelled", 12)],  # stopped: the next build finds the rest
    [{"state": "failed", "message": "Gone"}],  # lost track of them: they finish anyway
])
def test_roads_that_stop_or_are_lost_are_left_to_finish_on_their_own(statuses):
    found = run_roads(statuses, """
        console.log(JSON.stringify(await followRoads(START, 1)));
    """.replace("START", json.dumps(_roads("running", 0))))
    assert found == "carried"


@needs_node
def test_a_search_with_no_roads_to_find_moves_straight_on():
    found = run_roads([], """
        const outcome = await followRoads({ state: "done", found: {} }, 1);
        const done = await followRoads({ state: "done", roads: { state: "done", done: 3, total: 3 } }, 1);
        console.log(JSON.stringify({ outcome, done, asked, box: $("roads-box").hidden, said }));
    """)
    assert found == {"outcome": "none", "done": "none", "asked": 0, "box": True, "said": []}


# The whole page on a fake DOM built from index.html, with an API that answers
# from ANSWERS, at a URL with SEARCH: how it starts, and the shortcuts
# ("Change station only", "Change stops only") from start to save.

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Tree(HTMLParser):
    """index.html's body as nested [tag, attrs, children], text as strings."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = ["body", {}, []]
        self.open = [self.root]
        self.inside = False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.inside = True
            return
        if not self.inside:
            return
        node = [tag, {name: value or "" for name, value in attrs}, []]
        self.open[-1][2].append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_endtag(self, tag):
        if self.inside and tag != "body" and tag not in VOID and len(self.open) > 1:
            self.open.pop()

    def handle_data(self, data):
        if self.inside and data.strip():
            self.open[-1][2].append(data)


def _body_tree():
    parser = _Tree()
    parser.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    return parser.root[2]


WIZARD_PAGE = """
import "FAKE_DOM";
const build = (node) => {
  if (typeof node === "string") return document.createTextNode(node);
  const [tag, attrs, children] = node;
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name === "hidden") el.hidden = true;
    else el.setAttribute(name, value);
    if (name.startsWith("data-")) el.dataset[name.slice(5).replace(/-(\\w)/g, (_, c) => c.toUpperCase())] = value;
  }
  el.append(...children.map(build));
  return el;
};
document.body.append(...TREE.map(build));
const assigned = [];
// A window that keeps its listeners, and a history of entries with the state each was given, as
// a browser's: pushState drops what is forward of here. A move (back, forward, go) is queued and
// delivered after the handler that asked for it, never inside it; a move out of range does nothing
// and fires nothing, except one to entry -1, which stands for leaving the wizard for the page
// before it. A test sets `hold` to deliver by hand with deliver() or drain(), so a move can be
// overtaken by another action, as in a browser.
const windowListeners = [];
const pages = [null];
let at = 0;
let hold = false;
let delivering = false;
const queue = [];
const deliver = () => {
  const delta = queue.shift();
  const target = at + delta;
  if (delta === 0 || target < -1 || target >= pages.length) return;
  at = target;
  if (at < 0) return; // left the wizard's page: no popstate reaches it
  for (const [type, fn] of [...windowListeners]) if (type === "popstate") fn({ state: pages[at] });
};
const drain = () => {
  if (delivering) return;
  delivering = true;
  try { while (queue.length) deliver(); } finally { delivering = false; }
};
const move = (delta) => { queue.push(delta); if (!hold) drain(); };
const goTo = (index) => move(index - at);
globalThis.window = {
  location: { search: SEARCH, assign: (url) => { assigned.push(url); } },
  addEventListener: (type, fn) => windowListeners.push([type, fn]),
  removeEventListener: (type, fn) => {
    const found = windowListeners.findIndex(([t, f]) => t === type && f === fn);
    if (found >= 0) windowListeners.splice(found, 1);
  },
  history: {
    pushState: (given) => { pages.length = at + 1; pages.push(given); at += 1; },
    replaceState: (given) => { pages[at] = given; },
    back: () => move(-1),
    forward: () => move(1),
    go: (delta) => move(delta),
  },
};
const guarded = () => windowListeners.some(([type]) => type === "beforeunload");
const answers = ANSWERS;
const sent = [];
const reply = async (url, init) => {
  const name = url.replace(/^api\\//, "");
  if (init && init.body) sent.push([name, JSON.parse(init.body)]);
  const body = name === "session" ? { csrf: "token" } : answers[name];
  const json = async () => (body === undefined ? { error: "No such setup step" } : body);
  return { ok: body !== undefined, status: body === undefined ? 404 : 200,
           headers: { get: () => "application/json" }, json };
};
const $ = (id) => document.getElementById(id);
const click = (id) => { for (const [type, fn] of $(id).listeners) if (type === "click") fn({ currentTarget: $(id) }); };
// Wait for the fake API and the promise callbacks that may ask it another question.
// A test can still hold a request outside this stub, or leave a poll timer running.
const pending = new Set();
globalThis.fetch = (url, init) => {
  const request = reply(url, init);
  pending.add(request);
  return request.finally(() => pending.delete(request));
};
const settle = async () => {
  do {
    await Promise.all(pending);
    await new Promise(setImmediate);
  } while (pending.size);
};
const shown = () => [...document.querySelectorAll("section")].filter((s) => !s.hidden).map((s) => s.id);
const progress = () => $("progress").children.filter((li) => !li.hidden).map((li) => li.dataset.step);
const back = (step) => {
  const button = $(`step-${step}`).querySelector("[data-back]");
  return { to: button.dataset.back, text: button.textContent, hidden: button.hidden === true };
};
const ticked = () => [...$("stops-list").querySelectorAll('input[type="checkbox"]')]
  .filter((box) => box.checked).map((box) => box.value);
const asked = (name) => sent.filter(([n]) => n === name).map(([, body]) => body);
const { state } = await import("./state.js");
await import("./wizard.js");
await settle();
"""

KEYS_SET = [{"name": "RDM_API_KEY", "label": "Train key", "hint": "", "set": True, "doc": ""},
            {"name": "BODS_API_KEY", "label": "Bus key", "hint": "", "set": True, "doc": ""}]
BEGIN = {"title": "Set up your departures", "noun": "board", "keys": KEYS_SET,
         "views": {"offered": [{"name": "board", "label": "The board"}, {"name": "dashboard", "label": "The dashboard"}],
                   "on": ["board"]},
         "links": [], "back": "/settings", "job": {"state": "idle"}}
SAVED_NOW = {
    "home": {"lat": 53.46, "lon": -1.97},
    "station": {"crs": "GLO", "name": "Glossop", "walk": 6},
    "filter": {"crs": "MAN", "name": "Manchester Piccadilly"},
    "stops": [{"label": "A", "atco": "1800SB12341", "name": "Station Road", "indicator": "Stop A", "walk": 3},
              {"label": "Z", "atco": "1800SB99999", "name": "", "indicator": "", "walk": None}],
}
NEAR_STOPS = [
    {"atco": "1800SB12341", "name": "Station Road", "indicator": "Stop A", "bearing": "N", "lat": 53.4615,
     "lon": -1.9662, "distance_m": 64, "label": "A"},
    {"atco": "1800SB12342", "name": "Station Road", "indicator": "Stop B", "bearing": "S", "lat": 53.4614,
     "lon": -1.9665, "distance_m": 85, "label": "B"},
]
NEAR_STATIONS = [{"crs": "HDF", "name": "Hadfield", "lat": 53.46, "lon": -1.96, "distance_m": 600},
                 {"crs": "GLO", "name": "Glossop", "lat": 53.44, "lon": -1.95, "distance_m": 2000}]


def run_wizard(script, search="", **answers):
    """The page at ?SEARCH, its API answering from BEGIN, SAVED_NOW and `answers`."""
    answers = {"begin": BEGIN, "saved": SAVED_NOW, "stops": {"stops": NEAR_STOPS},
               "stations": {"stations": NEAR_STATIONS}, "trams": {"trams": []}, "walk": {"walk": {}},
               "finish": {"saved": True, "message": "Saved.", "links": []}, **answers}
    prelude = WIZARD_PAGE.replace("FAKE_DOM", (FIXTURES / "fake_dom.mjs").as_uri())
    prelude = prelude.replace("TREE", json.dumps(_body_tree())).replace("SEARCH", json.dumps(search))
    prelude = prelude.replace("ANSWERS", json.dumps({k: v for k, v in answers.items() if v is not None}))
    done = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], cwd=STATIC,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


START = """
console.log(JSON.stringify({ shown: shown(), focus: document.activeElement && document.activeElement.id,
                             title: $("title").textContent, page: document.title, progress: progress(),
                             only: state.only, asked: sent.map(([name]) => name) }));
"""


@needs_node
@pytest.mark.parametrize("search", ["", "?step=home", "?step=keys", "?step=finish", "?step=STOPS", "?step=__proto__",
                                    "?step=constructor", "?step=stops%00", "?other=stops"])
def test_only_the_two_shortcuts_start_part_way_anything_else_starts_at_home(search):
    found = run_wizard(START, search)
    assert found["shown"] == ["step-home"] and found["focus"] is None  # as ever: focus isn't moved on load
    assert found["only"] == "" and found["title"] == "Set up your departures"
    assert found["progress"] == ["home", "station", "stops", "trams", "walk", "keys", "views", "finish"]
    assert found["asked"] == ["begin", "saved"]


@needs_node
@pytest.mark.parametrize("search, step, title, progress", [
    ("?step=stops", "stops", "Change your bus stops", ["stops", "walk", "finish"]),
    ("?step=station", "station", "Change your station", ["station", "walk", "finish"]),
])
def test_a_shortcut_starts_at_its_step_with_focus_on_its_heading(search, step, title, progress):
    found = run_wizard(START, search)
    assert found["shown"] == [f"step-{step}"] and found["focus"] == f"{step}-heading"
    assert found["title"] == title and found["page"].endswith(f": {title}")
    assert found["progress"] == progress


@needs_node
def test_a_shortcut_shows_the_keys_step_only_while_its_key_is_not_set():
    keys = [dict(KEYS_SET[0], set=False), KEYS_SET[1]]
    assert run_wizard(START, "?step=station", begin={**BEGIN, "keys": keys})["progress"] == [
        "station", "walk", "keys", "finish"]
    assert run_wizard(START, "?step=stops", begin={**BEGIN, "keys": keys})["progress"] == ["stops", "walk", "finish"]


@needs_node
def test_back_from_a_shortcuts_first_step_returns_to_the_settings():
    found = run_wizard("""
        const first = back("stops"), walk = back("walk"), finish = back("finish");
        for (const [type, fn] of $("step-stops").querySelector("[data-back]").listeners) if (type === "click") fn();
        console.log(JSON.stringify({ first, walk, finish, assigned, shown: shown() }));
    """, "?step=stops")
    assert found["first"] == {"to": "settings", "text": "Back to settings", "hidden": False}
    assert found["walk"] == {"to": "stops", "text": "Back", "hidden": False}
    assert found["finish"] == {"to": "walk", "text": "Back", "hidden": False}
    assert found["assigned"] == ["/settings"] and found["shown"] == ["step-stops"]


@needs_node
@pytest.mark.parametrize("given", ["", "//evil.example.com/", "https://evil.example.com/", "javascript:alert(1)"])
def test_without_a_plain_path_to_go_back_to_a_shortcuts_first_step_has_no_back(given):
    found = run_wizard("""
        console.log(JSON.stringify({ first: back("station"), back: state.back }));
    """, "?step=station", begin={**BEGIN, "back": given})
    assert found == {"first": {"to": "settings", "text": "Back to settings", "hidden": True}, "back": ""}


@needs_node
def test_the_whole_wizards_back_buttons_go_one_step_back_past_the_views_when_not_asked():
    script = """
        console.log(JSON.stringify(["station", "stops", "walk", "keys", "views", "finish"].map((s) => back(s).to)));
    """
    assert run_wizard(script) == ["home", "station", "trams", "walk", "keys", "views"]
    one_view = {**BEGIN, "views": {"offered": [{"name": "dashboard", "label": "The dashboard"}], "on": []}}
    assert run_wizard(script, begin=one_view)[-1] == "keys"


@needs_node
def test_the_stops_shortcut_ticks_todays_stops_and_saves_only_them():
    found = run_wizard("""
        const start = { ticked: ticked(), near: $("stops-near").hidden, asked: asked("stops"),
                        labels: [...$("stops-list").querySelectorAll('input[type="text"]')].map((i) => i.value),
                        listed: $("stops-list").textContent };
        click("stops-next");
        await settle();
        const walk = { shown: shown(), asked: asked("walk"), values: ["walk-0", "walk-1"].map((id) => $(id).value),
                       hints: $("walk-list").textContent };
        click("walk-next");
        await settle();
        const finish = { shown: shown(), only: $("only-hint").hidden,
                         summary: [...$("summary").querySelectorAll("dt")].map((dt) => dt.textContent),
                         routes: $("routes-box").hidden };
        click("save");
        await settle();
        console.log(JSON.stringify({ start, walk, finish, saved: asked("finish"), started: asked("start"),
                                     done: shown() }));
    """, "?step=stops", walk={"walk": {"1800SB99999": {"minutes": 4, "source": "route"}}})
    start, walk, finish = found["start"], found["walk"], found["finish"]
    # Found near where home roughly is, today's ticked by their labels; one not
    # found nearby is listed all the same, so it can be kept.
    assert start["asked"] == [{"lat": 53.46, "lon": -1.97}] and start["near"] is False
    assert start["ticked"] == ["1800SB12341", "1800SB99999"]
    assert start["labels"] == ["A", "B", "Z"] and "Stop code 1800SB99999" in start["listed"]
    # Today's walk kept; the other worked out, and said to be rough.
    assert walk["shown"] == ["step-walk"] and walk["asked"] == [
        {"home": {"lat": 53.46, "lon": -1.97}, "station_crs": None, "stop_atcos": ["1800SB99999"]}]
    assert walk["values"] == ["3", "4"] and "Saved" in walk["hints"] and "roughly where home is" in walk["hints"]
    assert "Glossop" not in walk["hints"]  # the station isn't this shortcut's
    # Straight to saving: the keys are set. Only the stops, and no search for the same stops.
    assert finish["shown"] == ["step-finish"] and finish["only"] is False and finish["routes"] is True
    assert finish["summary"] == ["Bus stops", "Keys to save"]
    assert found["saved"] == [{"only": "stops", "stops": {"A": "1800SB12341", "Z": "1800SB99999"},
                               "walk": {"1800SB12341": 3, "1800SB99999": 4}}]
    assert found["started"] == [] and found["done"] == ["step-done"]


@needs_node
def test_the_done_step_links_only_where_the_server_would():
    # As setup/api.py's _LINK: a plain path on this site, or http(s) to a plain host.
    given = ["/settings", "/\\evil.example.com/", "//evil.example.com/", "/settings?x=<b>", "javascript:alert(1)",
             "https://board.local:8090/", "https://evil.example.com@board/", "/settings\n", "/"]
    links = [{"label": f"Link {i}", "href": href} for i, href in enumerate(given)]
    found = run_wizard("""
        click("stops-next");
        await settle();
        click("walk-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify([...$("done-links").querySelectorAll("a")].map((a) => a.getAttribute("href"))));
    """, "?step=stops", walk={"walk": {}}, finish={"saved": True, "message": "Saved.", "links": links})
    assert found == ["/settings", "https://board.local:8090/", "/"]


@needs_node
def test_the_station_shortcut_picks_todays_station_and_saves_only_it():
    found = run_wizard("""
        const start = { glo: $("station-GLO").checked, hdf: $("station-HDF").checked, filter: $("filter").value };
        click("station-next");
        await settle();
        const walk = { shown: shown(), values: [$("walk-0").value], extra: $("walk-1"), asked: asked("walk") };
        click("walk-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify({ start, walk, saved: asked("finish"), stops: asked("stops") }));
    """, "?step=station", station={"station": {"crs": "MAN", "name": "Manchester Piccadilly", "lat": 53.47,
                                                 "lon": -2.23, "distance_m": 0}})
    assert found["start"] == {"glo": True, "hdf": False, "filter": "MAN"}
    assert found["walk"] == {"shown": ["step-walk"], "values": ["6"], "extra": None, "asked": []}
    assert found["saved"] == [{"only": "station", "station_crs": "GLO", "filter_crs": "MAN", "walk": {"GLO": 6}}]
    assert found["stops"] == []  # the stops stay as they are


@needs_node
def test_the_station_shortcut_types_todays_code_when_it_isnt_near_home():
    found = run_wizard("""
        console.log(JSON.stringify({ other: $("station-other").checked, code: $("station-code").value,
                                     box: $("station-code-box").hidden }));
    """, "?step=station", stations={"stations": NEAR_STATIONS[:1]})
    assert found == {"other": True, "code": "GLO", "box": False}


@needs_node
def test_the_station_shortcut_wont_leave_nothing_to_show():
    found = run_wizard("""
        $("station-GLO").checked = false;  // one radio of a group at a time, as a browser does
        $("station-none").checked = true;
        $("filter").value = "";
        click("station-next");
        await settle();
        console.log(JSON.stringify({ shown: shown(), error: $("station-error").textContent,
                                     focus: document.activeElement.id }))
    """, "?step=station", saved={**SAVED_NOW, "stops": []})
    assert found["shown"] == ["step-station"] and found["focus"] == "station-none"
    assert "nothing to show" in found["error"]


@needs_node
def test_with_no_home_saved_a_shortcut_lists_only_todays_choices():
    found = run_wizard("""
        console.log(JSON.stringify({ ticked: ticked(), status: $("stops-status").textContent,
                                     near: $("stops-near").hidden, asked: sent.map(([name]) => name) }));
    """, "?step=stops", saved={**SAVED_NOW, "home": None})
    assert found["ticked"] == ["1800SB12341", "1800SB99999"] and found["near"] is True
    assert "Home isn't saved" in found["status"] and found["asked"] == ["begin", "saved"]


@needs_node
def test_the_whole_wizard_starts_from_todays_station_and_stops_where_they_are_near():
    found = run_wizard("""
        state.home = { lat: 53.462, lon: -1.966, label: "SK13 1AH", country: "" };
        click("home-next");
        await settle();
        const station = { glo: $("station-GLO").checked, filter: $("filter").value };
        click("station-next");
        await settle();
        console.log(JSON.stringify({ station, ticked: ticked(), listed: $("stops-list").textContent }));
    """, station={"station": {"crs": "MAN", "name": "Manchester Piccadilly", "lat": 53.47, "lon": -2.23,
                               "distance_m": 0}})
    assert found["station"] == {"glo": True, "filter": "MAN"}
    # Only those found near home: today's stop elsewhere isn't added.
    assert found["ticked"] == ["1800SB12341"] and "1800SB99999" not in found["listed"]


# Errors are said with the control that takes the focus, and taken back with them.

DESCRIBED = """
const described = (el) => (el.getAttribute("aria-describedby") || "").split(" ").map((id) => $(id))
  .filter((p) => p && !p.hidden).map((p) => p.textContent).join(" ");
"""


@needs_node
def test_next_with_no_home_says_why_with_the_postcode_box():
    # WCAG 3.3.1: the postcode box takes the focus; its description says what is wrong.
    found = run_wizard(DESCRIBED + """
        click("home-next");
        await settle();
        console.log(JSON.stringify({ focus: document.activeElement.id, said: described($("postcode")) }));
    """, saved={**SAVED_NOW, "home": None})
    assert found["focus"] == "postcode"
    assert "Find your postcode or address, or pick a point on the map, first." in found["said"]


@needs_node
def test_a_station_refused_is_marked_invalid_until_the_error_goes():
    # WCAG 4.1.2: aria-invalid goes when the error does, not only when the same control is passed.
    found = run_wizard("""
        $("station-GLO").checked = false;
        $("station-none").checked = true;
        $("filter").value = "";
        click("station-next");
        await settle();
        const refused = $("station-none").getAttribute("aria-invalid");
        $("station-none").checked = false;
        $("station-GLO").checked = true;
        click("station-next");
        await settle();
        console.log(JSON.stringify({ refused, after: $("station-none").getAttribute("aria-invalid"),
                                     error: $("station-error").hidden }));
    """, "?step=station", saved={**SAVED_NOW, "stops": []})
    assert found == {"refused": "true", "after": None, "error": True}


@needs_node
def test_stops_refused_are_marked_invalid_until_the_error_goes():
    found = run_wizard("""
        state.home = { lat: 53.462, lon: -1.966, label: "SK13 1AH", country: "" };
        click("home-next");
        await settle();
        $("station-GLO").checked = false;
        $("station-none").checked = true;
        $("filter").value = "";
        click("station-next");
        await settle();
        for (const box of $("stops-list").querySelectorAll('input[type="checkbox"]')) box.checked = false;
        state.labels.clear();
        click("stops-next");
        await settle();  // after the tram stops' lists, unreadable here, so no tram step to pick from
        const first = $("stops-list").querySelector('input[type="checkbox"]');
        const refused = [document.activeElement === first, first.getAttribute("aria-invalid")];
        first.checked = true;
        for (const [type, fn] of first.listeners) if (type === "change") fn({ currentTarget: first });
        console.log(JSON.stringify({ refused, after: first.getAttribute("aria-invalid"),
                                     error: $("stops-error").hidden }));
    """, station={"station": {"crs": "MAN", "name": "Manchester Piccadilly", "lat": 53.47, "lon": -2.23,
                               "distance_m": 0}}, trams=None)
    assert found == {"refused": [True, "true"], "after": None, "error": True}


# What to show: a preset for each view on, after the views.

SAYS = {"times": "Times only.", "usual": "Just the times, and also more.", "everything": "The usual, and also the rest."}
SHOW = {"presets": [{"name": "times", "label": "Just the times"}, {"name": "usual", "label": "The usual"},
                    {"name": "everything", "label": "Everything"}],
        "views": {"board": {"now": "usual", "says": SAYS}, "dashboard": {"now": "usual", "says": SAYS}}}
BEGIN_SHOW = {**BEGIN, "show": SHOW}

# The whole wizard from the keys on, home already found: onto the views,
# both ticked, then what to show.
TO_SHOW = """
state.home = { lat: 53.46, lon: -1.97, label: "SK13 1AH", country: "" };
state.station = { crs: "GLO", name: "Glossop" };
click("keys-next");
await settle();
$("view-dashboard").checked = true;
click("views-next");
await settle();
const radios = (view) => [...$(`show-${view}`).querySelectorAll('input[type="radio"]')]
  .map((r) => [r.value, r.checked, r.getAttribute("name")]);
// One radio of a group at a time, as a browser does, and its change said.
const pick = (view, name) => {
  for (const r of $(`show-${view}`).querySelectorAll('input[type="radio"]')) r.checked = r.value === name;
  for (const [type, fn] of $(`show-${view}-${name}`).listeners) if (type === "change") fn();
};
const goBack = (step) => {
  for (const [type, fn] of $(`step-${step}`).querySelector("[data-back]").listeners) if (type === "click") fn();
};
"""


def test_the_show_step_is_a_group_of_radios_for_each_view_with_what_each_preset_shows():
    draw = _js("presets.js")
    option = _between(draw, "function option", "// Drawn each time")
    # A real radio each, grouped by view, labelled, with what the preset shows described.
    assert 'type: "radio", name: `show-${view.name}`, id, value: name' in option
    assert 'h("label", { for: id }, label)' in option
    assert '"aria-describedby": says ? `${id}-hint` : null' in option
    assert "innerHTML" not in draw
    # One fieldset per view, its legend naming the view.
    assert 'h("fieldset", { id: `show-${view.name}` },' in draw
    assert 'h("legend", {}, `What ${lower(view.label)} shows`)' in draw
    ids = _ids()
    assert ids["show-next"][0] == "button" and ids["show-list"][0] == "div"
    # The line saying where the full checklists are.
    assert "to choose item by item, use What to show on" in (STATIC / "index.html").read_text(encoding="utf-8")


@needs_node
def test_the_show_step_comes_after_the_views_and_starts_where_begin_says():
    found = run_wizard(TO_SHOW + """
        console.log(JSON.stringify({ shown: shown(), focus: document.activeElement.id, progress: progress(),
                                     board: radios("board"), dashboard: radios("dashboard"),
                                     legends: [...$("show-list").querySelectorAll("legend")].map((l) => l.textContent),
                                     pages: $("show-pages").textContent, back: back("show").to,
                                     next: $("views-next").textContent, list: $("show-list").textContent }));
    """, begin=BEGIN_SHOW)
    assert found["progress"] == ["home", "station", "stops", "trams", "walk", "keys", "views", "show", "finish"]
    assert found["shown"] == ["step-show"] and found["focus"] == "show-heading"
    assert found["next"] == "Next: what to show" and found["back"] == "views"
    assert found["legends"] == ["What the board shows", "What the dashboard shows"]
    assert found["board"] == [["times", False, "show-board"], ["usual", True, "show-board"],
                              ["everything", False, "show-board"]]
    assert found["dashboard"] == [[v, v == "usual", "show-dashboard"] for v in ("times", "usual", "everything")]
    assert "Just the times, and also more." in found["list"] and "Keep" not in found["list"]
    assert found["pages"] == "the settings' Board and Dashboard pages"


@needs_node
def test_the_presets_picked_are_summed_up_and_saved():
    found = run_wizard(TO_SHOW + """
        pick("board", "everything");
        pick("dashboard", "times");
        click("show-next");
        await settle();
        const summary = $("summary").textContent;
        click("save");
        await settle();
        console.log(JSON.stringify({ summary, saved: asked("finish") }));
    """, begin=BEGIN_SHOW)
    assert "What to show" in found["summary"]
    assert "The board: Everything" in found["summary"] and "The dashboard: Just the times" in found["summary"]
    [saved] = found["saved"]
    assert saved["views"] == ["board", "dashboard"]
    assert saved["show"] == {"board": "everything", "dashboard": "times"}


@needs_node
def test_a_view_kept_as_it_is_is_left_out_of_what_is_saved():
    show = {**SHOW, "views": {"board": {"now": "keep", "says": SAYS}, "dashboard": {"now": "everything", "says": SAYS}}}
    found = run_wizard(TO_SHOW + """
        const board = radios("board"), keepHint = $("show-board-keep-hint").textContent;
        click("show-next");
        await settle();
        const summary = $("summary").textContent;
        click("save");
        await settle();
        console.log(JSON.stringify({ board, keepHint, summary, saved: asked("finish") }));
    """, begin={**BEGIN_SHOW, "show": show})
    # Keep comes first, and is picked: the board shows what it does now.
    assert found["board"][0] == ["keep", True, "show-board"] and [r[1] for r in found["board"][1:]] == [False] * 3
    assert found["keepHint"] == "Change it item by item on the settings' Board page."
    assert "The board: as it is now" in found["summary"]
    assert found["saved"][0]["show"] == {"dashboard": "everything"}


@needs_node
def test_only_the_views_turned_on_are_asked_about_and_a_pick_stays_picked_going_back():
    found = run_wizard(TO_SHOW + """
        pick("board", "times");
        goBack("show");
        await settle();
        $("view-dashboard").checked = false;
        click("views-next");
        await settle();
        const after = { dashboard: $("show-dashboard"), board: radios("board"), pages: $("show-pages").textContent };
        click("show-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify({ ...after, saved: asked("finish") }));
    """, begin=BEGIN_SHOW)
    assert found["dashboard"] is None and found["pages"] == "the settings' Board page"
    assert [r[1] for r in found["board"]] == [True, False, False]
    assert found["saved"][0]["views"] == ["board"] and found["saved"][0]["show"] == {"board": "times"}


@needs_node
def test_with_one_view_offered_the_show_step_follows_the_keys():
    one = {**BEGIN_SHOW, "views": {"offered": [{"name": "dashboard", "label": "The dashboard"}], "on": []}}
    found = run_wizard("""
        state.home = { lat: 53.46, lon: -1.97, label: "SK13 1AH", country: "" };
        state.station = { crs: "GLO", name: "Glossop" };
        click("keys-next");
        await settle();
        console.log(JSON.stringify({ shown: shown(), progress: progress(), back: back("show").to,
                                     fieldsets: [...$("show-list").querySelectorAll("fieldset")].map((f) => f.id),
                                     next: $("keys-next").textContent }));
    """, begin=one)
    assert found["shown"] == ["step-show"] and found["back"] == "keys" and found["next"] == "Next: what to show"
    assert found["progress"] == ["home", "station", "stops", "trams", "walk", "keys", "show", "finish"]
    assert found["fieldsets"] == ["show-dashboard"]


# Modes of transport: with a station and stops, which each view shows.

MODES = {"offered": [{"name": "train", "label": "Trains"}, {"name": "bus", "label": "Buses"}],
         "views": {"board": {"most": 2, "says": "The Inky pHAT has room for 2.", "now": None},
                   "dashboard": {"most": None, "says": "The dashboard lists them one after another.", "now": None}}}
BEGIN_MODES = {**BEGIN_SHOW, "modes": MODES}
SEARCHED = {"job": {"state": "done", "step": "Search finished", "found": {}}}
WITH_STOPS = """
state.chosen = [{ label: "A", atco: "1800SB12341", name: "Station Road", indicator: "Stop A" }];
"""
MODE_BOXES = """
const boxes = (view) => [...$(`modes-${view}`).querySelectorAll('input[type="checkbox"]')]
  .map((b) => [b.value, b.checked, $(`modes-${view}`).querySelector(`label[for="${b.id}"]`).textContent]);
"""


def test_the_modes_are_a_labelled_group_of_tickboxes_for_each_view_with_their_room_and_error_described():
    draw = _js("presets.js")
    group = _between(draw, "function modesGroup", "const firstBox")
    assert 'type: "checkbox", id, value: mode.name' in group and 'h("label", { for: id }, mode.label)' in group
    assert '"aria-describedby": `${says ? `${name}-hint ` : ""}${name}-error`' in group
    assert 'h("legend", {}, `Modes of transport on ${lower(view.label)}`)' in group


@needs_node
def test_with_a_station_and_stops_each_view_says_which_modes_it_shows_and_saves_them():
    found = run_wizard(WITH_STOPS + TO_SHOW + MODE_BOXES + """
        const before = { board: boxes("board"), dashboard: boxes("dashboard"),
                         legends: [...$("show-list").querySelectorAll("legend")].map((l) => l.textContent),
                         hint: $("modes-board-hint").textContent };
        $("modes-board-bus").checked = false;
        click("show-next");
        await settle();
        const summary = $("summary").textContent;
        click("save");
        await settle();
        console.log(JSON.stringify({ ...before, summary, saved: asked("finish") }));
    """, begin=BEGIN_MODES, start=SEARCHED)
    assert found["legends"] == ["Modes of transport on the board", "What the board shows",
                                "Modes of transport on the dashboard", "What the dashboard shows"]
    assert found["board"] == found["dashboard"] == [["train", True, "Trains"], ["bus", True, "Buses"]]
    assert found["hint"] == "The Inky pHAT has room for 2."
    assert "The board: Trains" in found["summary"] and "The dashboard: Trains and Buses" in found["summary"]
    assert found["saved"][0]["modes"] == {"board": ["train"], "dashboard": ["train", "bus"]}


@needs_node
def test_a_view_needs_a_mode_ticked_and_no_more_than_it_has_room_for():
    modes = {**MODES, "views": {**MODES["views"], "board": {"most": 1, "says": "Room for 1.", "now": ["bus"]}}}
    found = run_wizard(WITH_STOPS + TO_SHOW + MODE_BOXES + """
        const start = boxes("board");
        $("modes-board-train").checked = true;
        click("show-next");
        await settle();
        const many = { shown: shown(), error: $("modes-board-error").textContent, focus: document.activeElement.id };
        $("modes-dashboard-train").checked = false;
        $("modes-dashboard-bus").checked = false;
        $("modes-board-train").checked = false;
        click("show-next");
        await settle();
        const none = { shown: shown(), error: $("modes-dashboard-error").textContent };
        console.log(JSON.stringify({ start, many, none }));
    """, begin={**BEGIN_MODES, "modes": modes})
    # It starts from the list saved, as far as there is room.
    assert found["start"] == [["train", False, "Trains"], ["bus", True, "Buses"]]
    assert found["many"] == {"shown": ["step-show"], "error": "Error: Room for 1. Untick 1.",
                             "focus": "modes-board-train"}
    assert found["none"] == {"shown": ["step-show"],
                             "error": "Error: Tick at least one, or no departures show on the dashboard."}


@needs_node
def test_with_one_mode_picked_there_is_no_choice_of_modes():
    found = run_wizard(TO_SHOW + """
        click("show-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify({ groups: [$("modes-board"), $("modes-dashboard")].filter(Boolean).length,
                                     saved: asked("finish") }));
    """, begin=BEGIN_MODES)
    assert found["groups"] == 0 and "modes" not in found["saved"][0]


@needs_node
def test_a_shortcut_never_asks_or_saves_what_to_show():
    found = run_wizard("""
        click("station-next");
        await settle();
        click("walk-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify({ progress: progress(), saved: asked("finish") }));
    """, "?step=station", begin=BEGIN_SHOW)
    assert found["progress"] == ["station", "walk", "finish"]
    assert "show" not in found["saved"][0]


@needs_node
def test_what_to_show_from_begin_is_checked_as_anything_from_the_server_is():
    show = {"presets": [{"name": "usual", "label": "The usual"}, {"name": "keep", "label": "Sneaky"},
                        {"name": "<b>", "label": "x"}, {"name": "usual", "label": "Again"}, "times", None],
            "views": {"board": {"now": "<b>", "says": {"usual": 5}}, "dashboard": {"now": "constructor"},
                      "__proto__": {"now": "usual"}, "screen": {"now": "usual"}}}
    found = run_wizard("""
        console.log(JSON.stringify({ show: state.show, ask: state.askShow }));
    """, begin={**BEGIN_SHOW, "show": show})
    assert found["ask"] is True
    # Only the presets that fit, each once; only the views offered; anything odd kept as it is.
    assert found["show"] == {"presets": [{"name": "usual", "label": "The usual"}],
                             "views": {"board": {"now": "keep", "says": {"usual": ""}},
                                       "dashboard": {"now": "keep", "says": {"usual": ""}}}}


# Tram stops: a step only where home is near Manchester's Metrolink.

NEAR_TRAMS = [{"code": "9400ZZMAPIC", "name": "Piccadilly", "lat": 53.477, "lon": -2.2307, "distance_m": 300},
              {"code": "9400ZZMAPGD", "name": "Piccadilly Gardens", "lat": 53.4805, "lon": -2.2369, "distance_m": 700}]
# Where trains must call, checked with the station lookup as the page leaves the station step.
FILTER_MAN = {"station": {"crs": "MAN", "name": "Manchester Piccadilly", "lat": 53.47, "lon": -2.23, "distance_m": 0}}
TO_TRAMS = """
state.home = { lat: 53.477, lon: -2.23, label: "M1 2AB", country: "" };
click("home-next");
await settle();
click("station-next");
await settle();
click("stops-next");
await settle();
"""


@needs_node
def test_near_tram_stops_the_wizard_asks_which_with_their_walks():
    found = run_wizard(TO_TRAMS + """
        const step = { shown: shown(), progress: progress(), number: $("trams-number").textContent,
                       listed: $("trams-list").textContent, focus: document.activeElement.id };
        const boxes = [...$("trams-list").querySelectorAll('input[type="checkbox"]')];
        boxes[1].checked = true;
        for (const [type, fn] of boxes[1].listeners) if (type === "change") fn({ currentTarget: boxes[1] });
        click("trams-next");
        await settle();
        const walked = asked("walk").at(-1);
        console.log(JSON.stringify({ step, after: shown(), walked, walks: $("walk-list").textContent,
                                     back: back("walk").to, chosen: state.chosenTrams }));
    """, trams={"trams": NEAR_TRAMS}, station=FILTER_MAN)
    step = found["step"]
    assert step["shown"] == ["step-trams"] and step["focus"] == "trams-heading"
    assert step["progress"] == ["home", "station", "stops", "trams", "walk", "keys", "views", "finish"]
    assert step["number"] == "Step 4 of 8:"
    assert "Piccadilly tram stop" in step["listed"] and "300 m away" in step["listed"]
    assert found["after"] == ["step-walk"] and found["back"] == "trams"
    assert found["chosen"] == [{"label": "T", "code": "9400ZZMAPGD", "name": "Piccadilly Gardens", "kind": "metrolink",
                                "place": "Piccadilly Gardens tram stop"}]
    assert found["walked"]["tram_codes"] == ["9400ZZMAPGD"]
    assert "Minutes to walk to Piccadilly Gardens tram stop" in found["walks"]


@needs_node
def test_far_from_tram_stops_the_step_says_so_and_offers_the_search():
    found = run_wizard(TO_TRAMS + """
        console.log(JSON.stringify({ shown: shown(), progress: progress(), back: back("walk").to,
                                     list: $("trams-set").hidden, legend: $("trams-legend").textContent,
                                     hint: $("trams-hint").textContent, find: $("trams-find").hidden === true }));
    """, station=FILTER_MAN)
    assert found["shown"] == ["step-trams"] and "trams" in found["progress"] and found["back"] == "trams"
    assert found["list"] is True and found["find"] is False
    assert "no tram stops near home" in found["hint"] and "find Manchester Metrolink or London stops" in found["hint"]


FOUND_LONDON = [{"code": "940GZZLUVIC", "name": "Victoria", "kind": "tube", "lat": 51.4965, "lon": -0.1447,
                 "distance_m": 243_000},
                {"code": "940GZZLUVXL", "name": "Vauxhall", "kind": "tube", "lat": 51.4859, "lon": -0.1238,
                 "distance_m": 244_000}]
FIND_TRAMS = """
const find = (query) => {
  $("trams-query").value = query;
  for (const [type, fn] of $("trams-find").listeners) if (type === "submit") fn({ preventDefault() {} });
};
const tick = (i) => {
  const box = $("trams-list").querySelectorAll('input[type="checkbox"]')[i];
  box.checked = true;
  for (const [type, fn] of box.listeners) if (type === "change") fn({ currentTarget: box });
};
"""


@needs_node
def test_far_from_tram_stops_they_are_found_by_name_and_saved():
    found = run_wizard(TO_TRAMS + FIND_TRAMS + """
        answers.trams = { trams: FOUND };
        find("vic");
        await settle();
        const listed = { list: $("trams-set").hidden, text: $("trams-list").textContent,
                         focus: document.activeElement.id, asked: asked("trams").at(-1) };
        tick(0);
        click("trams-next");
        await settle();
        console.log(JSON.stringify({ listed, chosen: state.chosenTrams, walks: $("walk-list").textContent,
                                     walk: $("walk-0").value }));
    """.replace("FOUND", json.dumps(FOUND_LONDON)), station=FILTER_MAN,
        walk={"walk": {"940GZZLUVIC": {"minutes": 3050, "source": "estimate"}}})
    listed = found["listed"]
    assert listed["asked"] == {"lat": 53.477, "lon": -2.23, "query": "vic"}
    assert listed["list"] is False and listed["focus"] == "tram-0"
    assert "Victoria Underground station" in listed["text"] and "243 km away" in listed["text"]
    assert found["chosen"] == [{"label": "T", "code": "940GZZLUVIC", "name": "Victoria", "kind": "tube",
                                "place": "Victoria Underground station"}]
    assert "Minutes to walk to Victoria Underground station" in found["walks"]
    # Over an hour away: no walk, so no time to leave, unless one is typed.
    assert found["walk"] == "" and "Too far to walk" in found["walks"]


@needs_node
def test_a_search_too_short_or_finding_nothing_is_refused_by_the_box():
    found = run_wizard(TO_TRAMS + FIND_TRAMS + """
        find("v");
        await settle();
        const short = { error: $("trams-query-error").textContent, invalid: $("trams-query").getAttribute("aria-invalid"),
                        asked: asked("trams").length };
        find("zz");
        await settle();
        const none = $("trams-query-error").textContent;
        console.log(JSON.stringify({ short, none, focus: document.activeElement.id }));
    """, trams={"trams": []}, station=FILTER_MAN)
    assert "at least 2 letters" in found["short"]["error"] and found["short"]["invalid"] == "true"
    assert found["short"]["asked"] == 1  # only the stops near home
    assert "No Metrolink or London stop" in found["none"] and found["focus"] == "trams-query"


@needs_node
def test_with_nothing_picked_and_no_tram_stops_listed_the_search_box_says_why():
    found = run_wizard("""
        state.home = { lat: 53.462, lon: -1.966, label: "SK13 1AH", country: "" };
        click("home-next");
        await settle();
        $("station-GLO").checked = false;
        $("station-none").checked = true;
        $("filter").value = "";
        click("station-next");
        await settle();
        for (const box of $("stops-list").querySelectorAll('input[type="checkbox"]')) box.checked = false;
        state.labels.clear();
        click("stops-next");
        await settle();
        const step = shown();
        click("trams-next");
        await settle();
        console.log(JSON.stringify({ step, after: shown(), error: $("trams-query-error").textContent,
                                     focus: document.activeElement.id }));
    """)
    assert found["step"] == ["step-trams"] and found["after"] == ["step-trams"]
    assert "Pick at least one" in found["error"] and found["focus"] == "trams-query"


@needs_node
def test_the_tram_stops_picked_are_saved_and_listed_before_saving():
    found = run_wizard(TO_TRAMS + """
        const box = $("trams-list").querySelector('input[type="checkbox"]');
        box.checked = true;
        for (const [type, fn] of box.listeners) if (type === "change") fn({ currentTarget: box });
        click("trams-next");
        await settle();
        click("walk-next");
        await settle();
        click("keys-next");
        await settle();
        click("views-next");
        await settle();
        const summary = $("summary").textContent;
        click("save");
        await settle();
        console.log(JSON.stringify({ summary, finish: asked("finish").at(-1) }));
    """, trams={"trams": NEAR_TRAMS}, station=FILTER_MAN, saved={**SAVED_NOW, "stops": []})  # no bus search
    assert "Tram stopsT: Piccadilly" in found["summary"]
    assert found["finish"]["trams"] == {"T": "9400ZZMAPIC"}


@needs_node
def test_at_most_four_tram_stops_can_be_ticked():
    many = [{**NEAR_TRAMS[0], "code": f"9400ZZMAA{c}A", "name": f"Stop {c}"} for c in "ABCDE"]
    found = run_wizard(TO_TRAMS + """
        const boxes = [...$("trams-list").querySelectorAll('input[type="checkbox"]')];
        for (const box of boxes) {
          box.checked = true;
          for (const [type, fn] of box.listeners) if (type === "change") fn({ currentTarget: box });
        }
        console.log(JSON.stringify({ ticked: boxes.filter((b) => b.checked).length, error: $("trams-error").textContent }));
    """, trams={"trams": many}, station=FILTER_MAN)
    assert found["ticked"] == 4 and "Pick at most 4 tram stops." in found["error"]


NEAR_LONDON = [{"code": "940GZZLUBNK", "name": "Bank", "kind": "tube", "lat": 51.513, "lon": -0.089, "distance_m": 120},
               {"code": "940GZZDLBNK", "name": "Bank", "kind": "dlr", "lat": 51.513, "lon": -0.088, "distance_m": 150},
               {"code": "930GSWK", "name": "Bankside Pier", "kind": "river-bus", "lat": 51.508, "lon": -0.096,
                "distance_m": 900}]


# begin as a host offers it: TfL's key too, not set.
BEGIN_TFL = {**BEGIN, "keys": [*KEYS_SET, {"name": "TFL_APP_KEY", "label": "TfL app key", "hint": "", "set": False,
                                         "doc": ""}]}


@needs_node
def test_near_london_s_stops_the_wizard_names_each_by_its_kind_and_offers_tfl_s_key():
    found = run_wizard(TO_TRAMS + """
        const step = { listed: $("trams-list").textContent, legend: $("trams-legend").textContent,
                       hint: $("trams-hint").textContent };
        const boxes = [...$("trams-list").querySelectorAll('input[type="checkbox"]')];
        boxes[1].checked = true;
        for (const [type, fn] of boxes[1].listeners) if (type === "change") fn({ currentTarget: boxes[1] });
        click("trams-next");
        await settle();
        const walks = $("walk-list").textContent;
        click("walk-next");
        await settle();
        console.log(JSON.stringify({ step, walks, chosen: state.chosenTrams,
                                     tflKey: !$("key-TFL_APP_KEY-field").hidden }));
    """, trams={"trams": NEAR_LONDON}, station=FILTER_MAN, begin=BEGIN_TFL)
    step = found["step"]
    assert "Bank Underground station" in step["listed"] and "Bank DLR station" in step["listed"]
    assert "Bankside Pier" in step["listed"] and "Pier tram stop" not in step["listed"]
    assert step["legend"] == "London stops near home" and "live from TfL" in step["hint"]
    assert found["chosen"] == [{"label": "T", "code": "940GZZDLBNK", "name": "Bank", "kind": "dlr",
                                "place": "Bank DLR station"}]
    assert "Minutes to walk to Bank DLR station" in found["walks"]
    assert found["tflKey"] is True


@needs_node
def test_without_london_s_stops_the_wizard_leaves_tfl_s_key_out():
    found = run_wizard(TO_TRAMS + """
        click("trams-next");
        await settle();
        click("walk-next");
        await settle();
        console.log(JSON.stringify({ shown: shown(), tflKey: !$("key-TFL_APP_KEY-field").hidden }));
    """, trams={"trams": NEAR_TRAMS}, station=FILTER_MAN, begin=BEGIN_TFL)
    assert found == {"shown": ["step-keys"], "tflKey": False}


# History: one entry for each step, so Back moves one step; and a warning before
# a reload or leaving throws the choices away.

TO_STATION = """
state.home = { lat: 53.462, lon: -1.966, label: "SK13 1AH", country: "" };
click("home-next");
await settle();
"""


@needs_node
def test_each_step_gets_one_history_entry_with_only_its_name_and_back_goes_one_step_back():
    found = run_wizard(TO_STATION + """
        $("station-none").checked = true;
        $("station-GLO").checked = false;
        $("filter").value = "";
        click("station-next");
        await settle();
        const forward = { pages: structuredClone(pages), at, shown: shown() };
        window.history.back();
        const station = { shown: shown(), focus: document.activeElement.id, title: document.title, step: state.step,
                          none: $("station-none").checked };
        window.history.back();
        const home = { shown: shown(), focus: document.activeElement.id, step: state.step };
        console.log(JSON.stringify({ forward, station, home }));
    """, trams=None)
    # The first entry is the page as loaded, given the first step's name; one more for each step moved on to.
    assert found["forward"]["pages"] == [
        {"step": "home", "n": 0}, {"step": "station", "n": 1}, {"step": "stops", "n": 2}]
    assert found["forward"]["at"] == 2 and found["forward"]["shown"] == ["step-stops"]
    # Back moves one step back, the heading taking focus as the Back button's does, the choices kept.
    assert found["station"]["shown"] == ["step-station"] and found["station"]["focus"] == "station-heading"
    assert found["station"]["step"] == "station" and found["station"]["title"].startswith("Station:")
    assert found["station"]["none"] is True
    assert found["home"]["shown"] == ["step-home"] and found["home"]["focus"] == "home-heading"
    assert found["home"]["step"] == "home"


@needs_node
def test_browser_forward_after_back_shows_the_step_back_left_with_its_heading_focused():
    found = run_wizard(TO_STATION + """
        window.history.back();
        const home = { shown: shown(), at };
        window.history.forward();
        console.log(JSON.stringify({ home, shown: shown(), step: state.step, at, focus: document.activeElement.id }));
    """)
    assert found["home"] == {"shown": ["step-home"], "at": 0}
    assert found["shown"] == ["step-station"] and found["step"] == "station" and found["at"] == 1
    assert found["focus"] == "station-heading"


@needs_node
def test_back_forward_then_next_adds_no_duplicate_entry_and_one_in_page_back_goes_one_step():
    found = run_wizard(TO_STATION + """
        $("station-none").checked = true;
        $("station-GLO").checked = false;
        $("filter").value = "";
        window.history.back();
        window.history.forward();
        click("station-next");
        await settle();
        const onStops = { shown: shown(), at, pages: structuredClone(pages) };
        for (const [type, fn] of $("step-stops").querySelector("[data-back]").listeners) if (type === "click") fn();
        console.log(JSON.stringify({ onStops, shown: shown(), at }));
    """, trams=None)
    assert found["onStops"]["pages"] == [
        {"step": "home", "n": 0}, {"step": "station", "n": 1}, {"step": "stops", "n": 2}]
    assert found["onStops"]["at"] == 2
    assert found["shown"] == ["step-station"] and found["at"] == 1


TO_STOPS = TO_STATION + """
    $("station-none").checked = true;
    $("station-GLO").checked = false;
    $("filter").value = "";
    click("station-next");
    await settle();
"""


@needs_node
def test_browser_forward_after_back_with_nothing_edited_moves_on():
    found = run_wizard(TO_STOPS + """
        window.history.back();
        window.history.forward();
        console.log(JSON.stringify({ shown: shown(), at }));
    """, trams=None)
    assert found == {"shown": ["step-stops"], "at": 2}


@needs_node
def test_browser_forward_after_an_edit_on_the_step_is_ignored_and_the_entries_forward_stop_matching():
    found = run_wizard(TO_STOPS + """
        window.history.back();                     // to station
        $("station-none").checked = false;         // an input edited
        $("station-GLO").checked = true;
        document.activeElement = document.body;
        window.history.forward();
        const forward = { shown: shown(), step: state.step, at, focus: document.activeElement === document.body };
        window.history.back();                     // home
        const home = { shown: shown(), at };
        window.history.forward();                  // station: fine, it is behind the edit
        const station = { shown: shown(), at };
        window.history.forward();                  // stops again: the edit made it stale
        console.log(JSON.stringify({ forward, home, station, shown: shown(), at }));
    """, trams=None)
    # A refused Forward puts the browser back on the entry of the step still shown, without a re-focus.
    assert found["forward"] == {"shown": ["step-station"], "step": "station", "at": 1, "focus": True}
    assert found["home"] == {"shown": ["step-home"], "at": 0}
    assert found["station"] == {"shown": ["step-station"], "at": 1}
    assert found["shown"] == ["step-station"] and found["at"] == 1


@needs_node
def test_after_a_refused_forward_one_in_page_back_press_goes_one_step_and_next_adds_no_duplicate():
    found = run_wizard(TO_STOPS + """
        window.history.back();
        $("station-none").checked = false;
        $("station-GLO").checked = true;
        window.history.forward();                  // refused
        const button = $("step-station").querySelector("[data-back]");
        for (const [type, fn] of button.listeners) if (type === "click") fn();
        const afterBack = { shown: shown(), at };
        console.log(JSON.stringify({ afterBack }));
    """, trams=None)
    assert found["afterBack"] == {"shown": ["step-home"], "at": 0}
    found = run_wizard(TO_STOPS + """
        window.history.back();
        $("station-none").checked = false;
        $("station-GLO").checked = true;
        window.history.forward();                  // refused
        click("station-next");
        await settle();
        console.log(JSON.stringify({ pages, at }));
    """, trams=None)
    assert found["pages"] == [{"step": "home", "n": 0}, {"step": "station", "n": 1}, {"step": "stops", "n": 2}]
    assert found["at"] == 2


@needs_node
def test_browser_forward_after_a_choice_that_is_not_an_input_is_ignored():
    # A map pick or a button changes the wizard's state without an input event.
    found = run_wizard(TO_STATION + """
        window.history.back();
        state.home = { lat: 53.5, lon: -2.0, label: "the point you picked on the map", country: "" };
        window.history.forward();
        const afterHome = { shown: shown(), step: state.step };
        click("home-next");
        await settle();
        $("station-none").checked = true;
        $("station-GLO").checked = false;
        $("filter").value = "";
        click("station-next");
        await settle();
        window.history.back();
        state.station = { crs: "MAN", name: "Manchester Piccadilly" };
        window.history.forward();
        console.log(JSON.stringify({ afterHome, shown: shown() }));
    """, trams=None)
    assert found["afterHome"] == {"shown": ["step-home"], "step": "home"}
    assert found["shown"] == ["step-station"]


@needs_node
def test_next_after_browser_back_replaces_the_entries_forward_of_it():
    found = run_wizard(TO_STATION + """
        window.history.back();
        click("home-next");
        await settle();
        console.log(JSON.stringify({ pages, at, shown: shown() }));
    """)
    assert found["pages"] == [{"step": "home", "n": 0}, {"step": "station", "n": 1}]
    assert found["at"] == 1 and found["shown"] == ["step-station"]


@needs_node
def test_a_forged_or_out_of_range_history_state_is_ignored():
    found = run_wizard(TO_STATION + """
        const forged = [
          { step: "keys", n: 1 }, { step: "station", n: 7 }, { step: "station", n: -1 }, { step: "station", n: 0.5 },
          { step: "home", n: 1 }, { step: "constructor", n: 0 }, { step: "__proto__", n: 0 }, { n: 1 },
          { step: ["station"], n: 1 }, { step: "station", n: "1" }, "station", 1, null, undefined,
          { step: "done", n: 1 },
        ];
        const seen = [];
        const moved = [];
        const start = at;
        for (const entry of forged) {
          pages[at + 1] = entry;
          goTo(at + 1);
          seen.push([shown(), state.step]);
          moved.push(at);
          at -= 1; // the browser is put back on the station entry
        }
        console.log(JSON.stringify({ seen, moved, start }));
    """)
    assert found["seen"] == [[["step-station"], "station"]] * 15
    # An entry that is not the wizard's own is ignored without a history move of the wizard's.
    assert found["moved"] == [found["start"] + 1] * 15


@needs_node
def test_after_done_one_browser_back_leaves_the_wizard_instead_of_being_swallowed():
    found = run_wizard("""
        click("stops-next");
        await settle();
        click("walk-next");
        await settle();
        click("save");
        await settle();
        const done = { shown: shown(), at, pages: structuredClone(pages) };
        window.history.back();
        console.log(JSON.stringify({ done, shown: shown(), at }));
    """, "?step=stops", walk={"walk": {}})
    assert found["done"]["shown"] == ["step-done"] and found["done"]["at"] == 3
    assert found["done"]["pages"][-1] == {"step": "done", "n": 3}
    # Back from Done goes on past the wizard's own entries (the first is entry 0) in one move.
    assert found["shown"] == ["step-done"] and found["at"] == -1


@needs_node
def test_a_step_this_page_never_showed_is_ignored_on_back():
    # After a reload the browser still has the earlier entries, but the choices are gone.
    found = run_wizard("""
        pages.unshift({ step: "walk" });
        pages.unshift({ step: "constructor" });
        at = 2;
        goTo(1);
        goTo(0);
        console.log(JSON.stringify({ shown: shown(), step: state.step }));
    """)
    assert found == {"shown": ["step-home"], "step": "home"}


@needs_node
def test_the_in_page_back_button_goes_back_without_adding_an_entry():
    found = run_wizard(TO_STATION + """
        for (const [type, fn] of $("step-station").querySelector("[data-back]").listeners) if (type === "click") fn();
        console.log(JSON.stringify({ shown: shown(), pages, at }));
    """)
    assert found["shown"] == ["step-home"] and found["at"] == 0
    assert found["pages"][0] == {"step": "home", "n": 0}


@needs_node
def test_leaving_is_asked_about_from_the_first_step_past_home_until_saved():
    found = run_wizard("""
        const atHome = guarded();
        state.home = { lat: 53.462, lon: -1.966, label: "SK13 1AH", country: "" };
        click("home-next");
        await settle();
        const station = guarded();
        window.history.back();
        const backHome = guarded();
        click("home-next");
        await settle();
        const asks = windowListeners.filter(([type]) => type === "beforeunload").length;
        console.log(JSON.stringify({ atHome, station, backHome, asks }));
    """)
    assert found == {"atHome": False, "station": True, "backHome": False, "asks": 1}


@needs_node
def test_the_warning_asks_the_way_the_settings_pages_do_and_goes_when_saved():
    found = run_wizard("""
        click("stops-next");
        await settle();
        const first = guarded();
        const event = { prevented: false, preventDefault() { this.prevented = true; } };
        windowListeners.find(([type]) => type === "beforeunload")[1](event);
        click("walk-next");
        await settle();
        click("save");
        await settle();
        console.log(JSON.stringify({ first, prevented: event.prevented, returnValue: event.returnValue,
                                     done: shown(), after: guarded() }));
    """, "?step=stops", walk={"walk": {}})
    assert found == {"first": True, "prevented": True, "returnValue": True, "done": ["step-done"], "after": False}


@needs_node
def test_a_shortcuts_first_step_is_not_guarded_and_the_done_step_ignores_back():
    found = run_wizard("""
        const first = guarded();
        click("stops-next");
        await settle();
        const second = guarded();
        click("walk-next");
        await settle();
        click("save");
        await settle();
        window.history.back();
        console.log(JSON.stringify({ first, second, shown: shown(), after: guarded() }));
    """, "?step=stops", walk={"walk": {}})
    assert found == {"first": False, "second": True, "shown": ["step-done"], "after": False}


@needs_node
def test_browser_back_during_a_running_save_keeps_the_wizard_on_finish_and_in_step_with_the_history():
    found = run_wizard("""
        for (const box of $("stops-list").querySelectorAll('input[type="checkbox"]')) box.checked = box.value === "1800SB12341";
        state.labels.delete("1800SB99999");
        click("stops-next");
        await settle();
        click("walk-next");
        await settle();
        const before = { at, pages: structuredClone(pages) };
        click("save");                       // the search starts and keeps running
        await settle();
        window.history.back();               // the browser's Back, mid-save
        const afterBack = { at, pages: structuredClone(pages) };
        goTo(at - 2);                        // a long press: two entries at once
        console.log(JSON.stringify({ saving: state.saving, shown: shown(), step: state.step, before, afterBack,
                                     at, pages, cancelHidden: $("job-cancel").hidden }));
        process.exit(0);
    """, "?step=stops", walk={"walk": {}}, start={"job": {"state": "running"}}, job={"job": {"state": "running"}})
    assert found["saving"] is True
    assert found["shown"] == ["step-finish"] and found["step"] == "finish"
    assert found["cancelHidden"] is False
    # The entry Back left is put back, so the browser's entries still match the steps shown.
    assert found["at"] == found["before"]["at"]
    assert found["pages"][found["at"]] == {"step": "finish", "n": 2}
    assert found["pages"] == found["before"]["pages"]
    # A move of several entries at once is put right too, so the browser is on the entry of the step shown.
    assert found["afterBack"] == {"at": found["before"]["at"], "pages": found["before"]["pages"]}


@needs_node
def test_a_save_that_finishes_before_the_undo_of_a_back_lands_leaves_the_next_back_working():
    found = run_wizard("""
        const realFetch = globalThis.fetch;
        let release;
        const gate = new Promise((resolve) => { release = resolve; });
        globalThis.fetch = async (url, init) => {
          if (url.endsWith("finish") && init && init.body) await gate;
          return realFetch(url, init);
        };
        click("stops-next"); await settle();
        click("walk-next"); await settle();
        click("save"); await settle();
        hold = true;
        window.history.back();
        deliver();                          // Back mid-save: the page queues its undo, go(+1)
        release(); await settle();          // the save finishes first and pushes Done
        const done = { at, pages: structuredClone(pages), shown: shown() };
        drain();                            // the undo: nothing forward of here now, so nothing happens
        hold = false;
        window.history.back();              // the first Back from Done
        console.log(JSON.stringify({ done, at, shown: shown() }));
    """, "?step=stops", walk={"walk": {}})
    # Done's entry sits where the browser really was, with its true position.
    assert found["done"]["pages"] == [{"step": "stops", "n": 0}, {"step": "walk", "n": 1}, {"step": "done", "n": 2}]
    assert found["done"]["at"] == 2 and found["done"]["shown"] == ["step-done"]
    # One Back from Done leaves the wizard; it is not swallowed by the undo that never landed.
    assert found["at"] == -1


REFUSED_FORWARD = TO_STOPS + """
    // The browser and the fallback timer are both under the test's control.
    import { mock } from "node:test";
    mock.timers.enable({ apis: ["setTimeout"] });
    window.history.back();
    $("station-none").checked = false;
    $("station-GLO").checked = true;
    hold = true;
    window.history.forward();
    deliver();                              // refused: the page queues go(-1), not yet landed
"""


@needs_node
def test_next_pressed_before_a_refused_forwards_undo_lands_waits_for_it_and_adds_no_duplicate():
    found = run_wizard(REFUSED_FORWARD + """
        click("station-next");              // Next before the undo lands
        await settle();
        const held = { shown: shown(), at };
        drain();                            // the undo lands, then Next's step is shown
        hold = false;
        const next = { shown: shown(), at, pages: structuredClone(pages), focus: document.activeElement.id };
        window.history.back();
        const afterBack = { shown: shown(), at, focus: document.activeElement.id };
        console.log(JSON.stringify({ held, next, afterBack }));
    """, trams=None)
    # Next waits while the browser is still on the refused entry.
    assert found["held"] == {"shown": ["step-station"], "at": 2}
    # Then Stops replaces the refused entry: one entry for each step, none twice.
    assert found["next"]["pages"] == [{"step": "home", "n": 0}, {"step": "station", "n": 1}, {"step": "stops", "n": 2}]
    assert found["next"]["at"] == 2 and found["next"]["shown"] == ["step-stops"]
    assert found["next"]["focus"] == "stops-heading"
    # So one Back goes one step back.
    assert found["afterBack"] == {"shown": ["step-station"], "at": 1, "focus": "station-heading"}


@needs_node
def test_next_pressed_twice_before_a_refused_forwards_undo_lands_adds_one_entry():
    found = run_wizard(REFUSED_FORWARD + """
        click("station-next");
        await settle();
        click("station-next");
        await settle();
        drain();
        console.log(JSON.stringify({ shown: shown(), at, pages }));
    """, trams=None)
    assert found["pages"] == [{"step": "home", "n": 0}, {"step": "station", "n": 1}, {"step": "stops", "n": 2}]
    assert found["at"] == 2 and found["shown"] == ["step-stops"]


@needs_node
def test_back_pressed_before_a_refused_forwards_undo_lands_goes_one_step_back():
    found = run_wizard(REFUSED_FORWARD + """
        window.history.back();              // the browser's Back, queued behind the undo
        drain();
        hold = false;
        const browser = { shown: shown(), at, focus: document.activeElement.id };
        console.log(JSON.stringify({ browser, pages }));
    """, trams=None)
    assert found["browser"] == {"shown": ["step-home"], "at": 0, "focus": "home-heading"}
    found = run_wizard(REFUSED_FORWARD + """
        for (const [type, fn] of $("step-station").querySelector("[data-back]").listeners) if (type === "click") fn();
        drain();
        hold = false;
        console.log(JSON.stringify({ shown: shown(), at, focus: document.activeElement.id }));
    """, trams=None)
    assert found == {"shown": ["step-home"], "at": 0, "focus": "home-heading"}


@needs_node
def test_next_pressed_while_an_undo_the_browser_drops_is_on_its_way_still_moves_on():
    found = run_wizard(REFUSED_FORWARD + """
        queue.length = 0;                   // the browser never delivers the undo
        hold = false;
        click("station-next");
        await settle();
        const held = shown();
        mock.timers.tick(1000);
        await settle();
        console.log(JSON.stringify({ held, shown: shown(), entry: pages[at], focus: document.activeElement.id }));
    """, trams=None)
    # Next waits a moment for the undo, then moves on without it, to the entry the browser is given.
    assert found["held"] == ["step-station"]
    assert found["shown"] == ["step-stops"] and found["entry"]["step"] == "stops"
    assert found["focus"] == "stops-heading"


# An entry of a step no longer shown: Back and Forward carry on past it, the
# same way, to the nearest step that is. A shortcut shows the keys only while
# its key isn't set; the key is set by hand here, as once the step is passed.

NO_BUS_KEY = {**BEGIN, "keys": [KEYS_SET[0], dict(KEYS_SET[1], set=False)]}
TO_SHORTCUT_FINISH = """
click("stops-next");
await settle();
click("walk-next");
await settle();
$("key-BODS_API_KEY").value = "abc123";
click("keys-next");
await settle();
const onFinish = { shown: shown(), pages: structuredClone(pages), at };
state.keys.find((key) => key.name === "BODS_API_KEY").set = true;
const where = () => ({ shown: shown(), at, step: state.step, focus: document.activeElement.id,
                       page: document.title.split(":")[0] });
"""


@needs_node
def test_browser_back_from_finish_carries_on_past_a_keys_step_no_longer_shown():
    found = run_wizard(TO_SHORTCUT_FINISH + """
        window.history.back();
        const walk = where();
        window.history.back();
        console.log(JSON.stringify({ onFinish, walk, stops: where(), pages }));
    """, "?step=stops", begin=NO_BUS_KEY)
    assert found["onFinish"]["shown"] == ["step-finish"] and found["onFinish"]["at"] == 3
    assert [p["step"] for p in found["onFinish"]["pages"]] == ["stops", "walk", "keys", "finish"]
    # One Back goes past the keys to the walk times: its heading focused, its title, its entry.
    assert found["walk"] == {"shown": ["step-walk"], "at": 1, "step": "walk", "focus": "walk-heading",
                             "page": "Walk times"}
    # And the next one step further, as ever.
    assert found["stops"] == {"shown": ["step-stops"], "at": 0, "step": "stops", "focus": "stops-heading",
                              "page": "Bus stops"}
    assert found["pages"] == found["onFinish"]["pages"]


@needs_node
def test_browser_forward_carries_on_past_a_keys_step_no_longer_shown():
    found = run_wizard(TO_SHORTCUT_FINISH + """
        window.history.back();
        window.history.forward();
        const finish = where();
        window.history.back();
        console.log(JSON.stringify({ finish, walk: where() }));
    """, "?step=stops", begin=NO_BUS_KEY)
    assert found["finish"] == {"shown": ["step-finish"], "at": 3, "step": "finish", "focus": "finish-heading",
                               "page": "Check and save"}
    assert found["walk"]["shown"] == ["step-walk"] and found["walk"]["at"] == 1


@needs_node
def test_browser_forward_onto_a_last_entry_no_longer_shown_stays_put():
    found = run_wizard("""
        click("stops-next");
        await settle();
        click("walk-next");
        await settle();
        window.history.back();
        state.keys.find((key) => key.name === "BODS_API_KEY").set = true;
        document.activeElement = document.body;
        window.history.forward();             // the keys, and nothing shown after them
        console.log(JSON.stringify({ shown: shown(), at, focus: document.activeElement === document.body }));
    """, "?step=stops", begin=NO_BUS_KEY)
    # Nowhere to carry on to: the browser is put back, as for any Forward refused.
    assert found == {"shown": ["step-walk"], "at": 1, "focus": True}


@needs_node
def test_the_in_page_back_from_finish_also_passes_a_keys_step_no_longer_shown():
    found = run_wizard(TO_SHORTCUT_FINISH + """
        for (const [type, fn] of $("step-finish").querySelector("[data-back]").listeners) if (type === "click") fn();
        console.log(JSON.stringify(where()));
    """, "?step=stops", begin=NO_BUS_KEY)
    assert found == {"shown": ["step-walk"], "at": 1, "step": "walk", "focus": "walk-heading", "page": "Walk times"}


@needs_node
def test_next_pressed_before_a_pass_back_lands_waits_for_it_and_adds_no_duplicate():
    found = run_wizard(TO_SHORTCUT_FINISH + """
        hold = true;
        window.history.back();
        deliver();                              // onto the keys: the walk times shown, the browser sent on
        const passing = { shown: shown(), at };
        click("walk-next");                     // Next before the browser gets there
        await settle();
        const held = shown();
        drain();
        hold = false;
        console.log(JSON.stringify({ passing, held, after: where(), pages }));
    """, "?step=stops", begin=NO_BUS_KEY)
    assert found["passing"] == {"shown": ["step-walk"], "at": 2}
    assert found["held"] == ["step-walk"]
    assert found["after"] == {"shown": ["step-finish"], "at": 2, "step": "finish", "focus": "finish-heading",
                              "page": "Check and save"}
    assert found["pages"] == [{"step": "stops", "n": 0}, {"step": "walk", "n": 1}, {"step": "finish", "n": 2}]


@needs_node
def test_browser_back_and_forward_carry_on_past_two_steps_in_a_row_no_longer_shown():
    found = run_wizard(TO_SHOW + """
        click("show-next");
        await settle();
        const before = { shown: shown(), pages: structuredClone(pages) };
        state.askViews = false;                 // both left out, as if never asked
        state.askShow = false;
        window.history.back();
        const home = { shown: shown(), at, focus: document.activeElement.id };
        window.history.forward();
        console.log(JSON.stringify({ before, home, finish: { shown: shown(), at, focus: document.activeElement.id } }));
    """, begin=BEGIN_SHOW)
    assert [p["step"] for p in found["before"]["pages"]] == ["home", "views", "show", "finish"]
    assert found["home"] == {"shown": ["step-home"], "at": 0, "focus": "home-heading"}
    assert found["finish"] == {"shown": ["step-finish"], "at": 3, "focus": "finish-heading"}


@needs_node
def test_browser_back_with_no_step_shown_before_leaves_the_wizard():
    found = run_wizard("""
        click("stops-next");
        await settle();
        state.only = "station";                 // stands in for a first step no longer shown
        window.history.back();
        console.log(JSON.stringify({ at, shown: shown() }));
    """, "?step=stops")
    # On out past the wizard's own entries, as Back from its first step goes.
    assert found == {"at": -1, "shown": ["step-walk"]}


def test_only_the_steps_name_goes_in_the_history_state():
    text = _js("steps.js")
    # Only the step's name and its position: no answers, keys or labels. Only a step moved on to makes an entry.
    assert re.findall(r"pushState\(([^;]*), \"\"\)", text) == ["{ step, n: position }"]
    assert re.findall(r"replaceState\(([^;]*), \"\"\)", text) == ["{ step, n: 0 }"]
    assert "location.hash" not in _all_js()


# Walk times typed stay when the stops are changed (WCAG 3.3.7); each stop's label names its stop.


@needs_node
def test_walk_times_typed_are_kept_when_the_stops_are_changed_and_asked_for_only_new_places():
    found = run_wizard("""
        const fire = (el, kind) => { for (const [type, fn] of el.listeners) if (type === kind) fn({ currentTarget: el }); };
        click("stops-next");
        await settle();
        $("walk-0").value = "9";  // stop A's walk, corrected from 3
        fire($("walk-0"), "input");
        for (const [type, fn] of $("step-walk").querySelector("[data-back]").listeners) if (type === "click") fn();
        const box = $("stops-list").querySelectorAll('input[type="checkbox"]')[1];
        box.checked = true;
        fire(box, "change");
        click("stops-next");
        await settle();
        const rows = [...$("walk-list").querySelectorAll("input")].map((input) => [input.id, input.value]);
        const hints = [...$("walk-list").querySelectorAll(".hint")].map((p) => p.textContent);
        console.log(JSON.stringify({ rows, hints, asked: asked("walk") }));
    """, "?step=stops", walk={"walk": {"1800SB12342": {"minutes": 5, "source": "route"}}})
    assert found["rows"] == [["walk-0", "9"], ["walk-1", "5"], ["walk-2", ""]]
    assert "Yours" in found["hints"][0]
    # Only places not answered for are worked out; the one typed is left alone.
    assert [ask["stop_atcos"] for ask in found["asked"]] == [["1800SB99999"], ["1800SB12342", "1800SB99999"]]


@needs_node
def test_a_walk_time_typed_then_emptied_stays_empty_when_the_stops_change():
    found = run_wizard("""
        const fire = (el, kind) => { for (const [type, fn] of el.listeners) if (type === kind) fn({ currentTarget: el }); };
        click("stops-next");
        await settle();
        $("walk-0").value = "";
        fire($("walk-0"), "input");
        for (const [type, fn] of $("step-walk").querySelector("[data-back]").listeners) if (type === "click") fn();
        const box = $("stops-list").querySelectorAll('input[type="checkbox"]')[1];
        box.checked = true;
        fire(box, "change");
        click("stops-next");
        await settle();
        console.log(JSON.stringify($("walk-0").value));
    """, "?step=stops", walk={"walk": {}})
    assert found == ""


@needs_node
def test_each_stops_label_box_is_named_for_its_stop():
    found = run_wizard("""
        const names = [...$("stops-list").querySelectorAll("label")]
          .filter((label) => label.getAttribute("for").endsWith("-label"))
          .map((label) => label.textContent);
        console.log(JSON.stringify(names));
    """, "?step=stops")
    assert found == ["Label on the board for Station Road, Stop A", "Label on the board for Station Road, Stop B",
                     "Label on the board for Stop code 1800SB99999"]


# A stop not listed, added by its code: as the tram search, a form, so Enter in the box sends it.

FAR_STOP = {"atco": "1800NE43431", "name": "Piccadilly Gardens", "indicator": "Stop D", "bearing": "W", "lat": 53.4808,
            "lon": -2.2374, "distance_m": 18_400, "label": "D"}
NO_SUCH_STOP = "No bus stop was found with that code. Check it, or use the stop's ATCO code"
BY_CODE = """
const said = { live: [], alert: [] };
for (const id of ["live", "alert"]) {
  const region = $(id);
  Object.defineProperty(region, "textContent", { set(text) { if (text) said[id].push(text); }, get() { return ""; } });
}
const addCode = async (code) => {
  $("stops-code").value = code;
  for (const [type, fn] of $("stops-find").listeners) if (type === "submit") await fn({ preventDefault() {} });
  // Let the live region timers finish, including when there was nothing to announce.
  await new Promise(resolve => process.once("beforeExit", () => setImmediate(resolve)));
};
const rows = () => [...$("stops-list").querySelectorAll('input[type="checkbox"]')].map((box) => [box.value, box.checked]);
"""


def test_the_stop_code_box_is_labelled_and_described_with_no_placeholder():
    ids = _ids()
    tag, attrs = ids["stops-code"]
    assert tag == "input" and attrs["type"] == "text" and "placeholder" not in attrs
    assert attrs["aria-describedby"].split() == ["stops-code-hint", "stops-code-error"]
    assert ids["stops-find"][0] == "form" and "novalidate" in ids["stops-find"][1]
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    form = page[page.index('<form id="stops-find"'):]
    form = form[:form.index("</form>")]
    assert '<label for="stops-code">Add a stop by its code</label>' in form
    assert '<button type="submit">Add stop</button>' in form
    hint = _between(form, 'id="stops-code-hint">', "</p>")
    assert "sign" in hint and "ATCO code" in hint and "bustimes.org" in hint


@needs_node
def test_a_stop_added_by_its_code_is_listed_ticked_and_focused_and_saved():
    found = run_wizard(BY_CODE + """
        const before = rows();
        await addCode(" manatdaw ");
        const added = { rows: rows(), focus: document.activeElement.id, asked: asked("stop"),
                        label: $("stop-3-label").value, labelShown: $("stop-3-label-box").hidden !== true,
                        about: $("stop-3-about").textContent, box: $("stops-code").value, said: said.live.at(-1) };
        click("stops-next");
        await settle();
        console.log(JSON.stringify({ before, added, chosen: state.chosen, walked: asked("walk").at(-1) }));
    """, "?step=stops", stop={"stop": FAR_STOP})
    assert found["before"] == [["1800SB12341", True], ["1800SB12342", False], ["1800SB99999", True]]
    added = found["added"]
    assert added["asked"] == [{"code": "manatdaw", "lat": 53.46, "lon": -1.97}]
    assert added["rows"] == [*found["before"], ["1800NE43431", True]]
    assert added["focus"] == "stop-3" and added["label"] == "D" and added["labelShown"]
    assert added["about"] == "18 km away, buses head west." and added["box"] == ""
    assert added["said"] == "Piccadilly Gardens, Stop D added as number 4, 18 km away, and ticked."
    assert {"label": "D", "atco": "1800NE43431", "name": "Piccadilly Gardens", "indicator": "Stop D"} in found["chosen"]
    assert "1800NE43431" in found["walked"]["stop_atcos"]


@needs_node
def test_a_stop_added_by_code_takes_a_label_no_listed_stop_has():
    found = run_wizard(BY_CODE + """
        await addCode("1800NE43431");
        console.log(JSON.stringify($("stop-3-label").value));
    """, "?step=stops", stop={"stop": {**FAR_STOP, "label": "B"}})
    assert found == "C"  # A, B and Z are listed


@needs_node
def test_a_stop_already_listed_is_ticked_and_focused_not_listed_twice():
    found = run_wizard(BY_CODE + """
        await addCode("1800SB12342");
        console.log(JSON.stringify({ rows: rows(), focus: document.activeElement.id, said: said.live.at(-1) }))
    """, "?step=stops", stop={"stop": dict(NEAR_STOPS[1])})
    assert found["rows"] == [["1800SB12341", True], ["1800SB12342", True], ["1800SB99999", True]]
    assert found["focus"] == "stop-1"
    assert found["said"] == "Station Road, Stop B is listed already, as number 2, and ticked."


@needs_node
def test_one_of_todays_stops_found_by_code_gets_its_place():
    found = run_wizard(BY_CODE + """
        await addCode("1800SB99999");
        console.log(JSON.stringify({ rows: rows().length, focus: document.activeElement.id,
                                     about: $("stop-2-about").textContent, label: $("stop-2-label").value }));
    """, "?step=stops", stop={"stop": {**FAR_STOP, "atco": "1800SB99999", "label": "D"}})
    assert found == {"rows": 3, "focus": "stop-2", "about": "18 km away, buses head west.", "label": "Z"}


@needs_node
def test_a_stop_code_refused_is_said_and_marked_by_the_box_and_nothing_is_listed():
    found = run_wizard(BY_CODE + """
        const realFetch = globalThis.fetch;
        globalThis.fetch = async (url, init) => {
          if (url !== "api/stop") return realFetch(url, init);
          sent.push(["stop", JSON.parse(init.body)]);
          return { ok: false, status: 400, headers: { get: () => "application/json" },
                   json: async () => ({ error: "NO_SUCH_STOP", field: "code" }) };
        };
        const before = rows();
        await addCode("1800ZZ99999");
        const refused = { rows: rows(), focus: document.activeElement.id, error: $("stops-code-error").textContent,
                          shown: $("stops-code-error").hidden !== true, invalid: $("stops-code").getAttribute("aria-invalid"),
                          alert: said.alert.at(-1), box: $("stops-code").value };
        await addCode("  ");
        const empty = { error: $("stops-code-error").textContent, asked: asked("stop").length, alert: said.alert.at(-1) };
        console.log(JSON.stringify({ before, refused, empty }));
    """.replace("NO_SUCH_STOP", NO_SUCH_STOP), "?step=stops")
    refused = found["refused"]
    assert refused["rows"] == found["before"] and refused["focus"] == "stops-code"
    assert refused["error"] == f"Error: {NO_SUCH_STOP}" and refused["shown"] and refused["invalid"] == "true"
    assert refused["alert"] == NO_SUCH_STOP and refused["box"] == "1800ZZ99999"  # kept, to correct
    assert found["empty"] == {"error": "Error: Type the stop's code first.", "asked": 1,
                              "alert": "Type the stop's code first."}


@needs_node
def test_a_stop_added_by_code_with_ten_ticked_is_listed_but_not_ticked():
    ten = [{"label": chr(65 + i), "atco": f"1800SB1000{i}", "name": f"Stop {i}", "indicator": "", "walk": None}
           for i in range(10)]
    found = run_wizard(BY_CODE + """
        await addCode("manatdaw");
        console.log(JSON.stringify({ last: rows().at(-1), count: rows().length, focus: document.activeElement.id,
                                     error: $("stops-error").textContent, alert: said.alert.at(-1),
                                     label: $("stop-12-label").value }));
    """, "?step=stops", saved={**SAVED_NOW, "stops": ten}, stop={"stop": FAR_STOP})
    assert found["count"] == 13 and found["last"] == ["1800NE43431", False] and found["focus"] == "stop-12"
    assert found["error"] == "Error: Pick at most 10 stops: untick one to tick this one."
    assert found["alert"].endswith("Pick at most 10 stops: untick one to tick this one.")
    assert found["label"] == "K"


@needs_node
def test_a_hostile_stop_name_is_shown_as_text():
    found = run_wizard(BY_CODE + """
        await addCode("manatdaw");
        console.log(JSON.stringify({ imgs: $("stops-list").querySelectorAll("img").length,
                                     text: $("stops-list").textContent.includes("<img src=x onerror=alert(1)>") }));
    """, "?step=stops", stop={"stop": {**FAR_STOP, "name": "<img src=x onerror=alert(1)>"}})
    assert found == {"imgs": 0, "text": True}


HELD = """
const realFetch = globalThis.fetch;
const gates = {};
const holdBack = (name) => { gates[name] = {}; gates[name].wait = new Promise((resolve) => { gates[name].release = resolve; }); };
globalThis.fetch = async (url, init) => {
  const name = url.replace(/^api\\//, "");
  if (gates[name] && init && init.body) await gates[name].wait;
  return realFetch(url, init);
};
"""


@needs_node
def test_the_stop_code_box_waits_for_the_list_of_stops_near_home():
    # The list, when it lands, is drawn afresh: a stop added before it would be lost without a word.
    found = run_wizard(BY_CODE + HELD + """
        const { enterStops } = await import("./stops.js");
        holdBack("stops");
        state.stopsFor = "";
        const entering = enterStops();
        await settle();
        const waiting = { box: $("stops-find").hidden === true };
        await addCode("manatdaw");          // sent all the same, as a script or a held Enter might
        waiting.asked = asked("stop");
        gates.stops.release(); await entering; await settle();
        const listed = { box: $("stops-find").hidden === true, rows: rows() };
        await addCode("manatdaw");
        console.log(JSON.stringify({ waiting, listed, after: rows(), focus: document.activeElement.id }));
    """, "?step=stops", stop={"stop": FAR_STOP})
    assert found["waiting"] == {"box": True, "asked": []}
    near = [["1800SB12341", True], ["1800SB12342", False], ["1800SB99999", True]]
    assert found["listed"] == {"box": False, "rows": near}
    assert found["after"] == [*near, ["1800NE43431", True]] and found["focus"] == "stop-3"


@needs_node
def test_a_stop_found_by_code_after_home_changed_is_not_listed():
    # Its distance was measured from the old home, and the list it would join is the old one.
    found = run_wizard(BY_CODE + HELD + """
        holdBack("stop");
        const adding = addCode("manatdaw");
        await settle();
        state.home = { ...state.home, lat: state.home.lat + 0.5 };
        gates.stop.release(); await adding; await settle();
        console.log(JSON.stringify({ rows: rows(), added: said.live.filter((text) => text.includes("added")) }));
    """, "?step=stops", stop={"stop": FAR_STOP})
    assert found == {"rows": [["1800SB12341", True], ["1800SB12342", False], ["1800SB99999", True]], "added": []}


@needs_node
def test_without_home_there_is_no_stop_code_box():
    found = run_wizard("""
        console.log(JSON.stringify({ find: $("stops-find").hidden === true }));
    """, "?step=stops", saved={**SAVED_NOW, "home": None})
    assert found == {"find": True}


# The rail key may be left until later, by its own button and never by default.

NO_RAIL_KEY = {**BEGIN, "keys": [dict(KEYS_SET[0], set=False), KEYS_SET[1]],
               "views": {"offered": [{"name": "dashboard", "label": "The dashboard"}], "on": []}}
TO_KEYS = """
state.home = { lat: 53.46, lon: -1.97, label: "SK13 1AH", country: "" };
state.station = { crs: "GLO", name: "Glossop" };
state.walkMinutes = {};
const { enterKeys } = await import("./keys.js");
enterKeys();
const later = () => $("key-RDM_API_KEY-later-box");
const typeKey = (id, value) => {
  $(id).value = value;
  for (const [type, fn] of $(id).listeners) if (type === "input") fn({ currentTarget: $(id) });
};
"""


@needs_node
def test_next_without_the_rail_key_still_refuses_and_points_at_the_choice():
    found = run_wizard(TO_KEYS + """
        click("keys-next");
        console.log(JSON.stringify({ shown: shown(), error: $("key-RDM_API_KEY-error").textContent,
                                     focus: document.activeElement.id, button: later().hidden === true,
                                     chosen: state.railLater }));
    """, begin=NO_RAIL_KEY)
    assert found["shown"] == ["step-keys"] and found["focus"] == "key-RDM_API_KEY" and found["button"] is False
    assert "Carry on without the rail key" in found["error"] and found["chosen"] is False


@needs_node
def test_carrying_on_without_the_rail_key_is_its_own_button_and_is_sent_as_a_choice():
    found = run_wizard(TO_KEYS + """
        const box = { hint: $("key-RDM_API_KEY-later-hint").textContent, text: $("key-RDM_API_KEY-later").textContent,
                      type: $("key-RDM_API_KEY-later").getAttribute("type"),
                      describedby: $("key-RDM_API_KEY-later").getAttribute("aria-describedby") };
        click("key-RDM_API_KEY-later");
        const after = { shown: shown(), summary: $("summary").textContent };
        click("save");
        await settle();
        console.log(JSON.stringify({ box, after, saved: asked("finish"), done: $("done-found").textContent }));
    """, begin=NO_RAIL_KEY)
    assert found["box"]["text"] == "Carry on without the rail key" and found["box"]["type"] == "button"
    assert "Settings > Keys" in found["box"]["hint"]
    assert found["box"]["describedby"] == "key-RDM_API_KEY-later-hint"
    assert found["after"]["shown"] == ["step-finish"] and "Settings > Keys" in found["after"]["summary"]
    [saved] = found["saved"]
    assert saved["without_keys"] == ["RDM_API_KEY"] and "keys" not in saved
    assert "rail key in Settings > Keys" in found["done"]


@needs_node
def test_a_rail_key_pasted_after_choosing_to_wait_is_sent_instead():
    found = run_wizard(TO_KEYS + """
        click("key-RDM_API_KEY-later");
        for (const [type, fn] of $("step-finish").querySelector("[data-back]").listeners) if (type === "click") fn();
        const kept = { shown: shown(), hidden: $("key-RDM_API_KEY-later-chosen").hidden };
        typeKey("key-RDM_API_KEY", "pasted-rail-key-1");
        const dropped = { hidden: $("key-RDM_API_KEY-later-chosen").hidden, chosen: state.railLater };
        click("keys-next");
        click("save");
        await settle();
        console.log(JSON.stringify({ kept, dropped, saved: asked("finish") }));
    """, begin=NO_RAIL_KEY)
    assert found["kept"] == {"shown": ["step-keys"], "hidden": False}  # still said, so it is seen going back
    assert found["dropped"] == {"hidden": True, "chosen": False}
    [saved] = found["saved"]
    assert saved["keys"] == {"RDM_API_KEY": "pasted-rail-key-1"} and "without_keys" not in saved


@needs_node
def test_carrying_on_with_a_key_in_the_box_is_refused_and_a_malformed_one_still_is():
    found = run_wizard(TO_KEYS + """
        typeKey("key-RDM_API_KEY", "has spaces 12345");
        click("key-RDM_API_KEY-later");
        const first = { shown: shown(), error: $("key-RDM_API_KEY-error").textContent, chosen: state.railLater };
        click("keys-next");
        console.log(JSON.stringify({ first, shown: shown(), error: $("key-RDM_API_KEY-error").textContent }));
    """, begin=NO_RAIL_KEY)
    assert found["first"]["shown"] == ["step-keys"] and found["first"]["chosen"] is False
    assert "pasted a key" in found["first"]["error"]
    assert found["shown"] == ["step-keys"] and "exactly" in found["error"]


@needs_node
def test_the_choice_is_offered_only_for_the_rail_key_while_trains_are_chosen_and_it_is_not_set():
    found = run_wizard(TO_KEYS + """
        const first = later().hidden === true;
        state.station = null;
        enterKeys();
        const noTrains = later().hidden === true;
        state.station = { crs: "GLO", name: "Glossop" };
        state.keys.find((key) => key.name === "RDM_API_KEY").set = true;
        enterKeys();
        console.log(JSON.stringify({ first, noTrains, set: later().hidden === true,
                                     bus: $("key-BODS_API_KEY-later-box"), all: document.querySelectorAll("button").filter((b) => b.id.endsWith("-later")).length }));
    """, begin=NO_RAIL_KEY)
    assert found == {"first": False, "noTrains": True, "set": True, "bus": None, "all": 1}


@needs_node
def test_the_bus_key_is_still_needed_whatever_is_chosen_for_the_rail_key():
    found = run_wizard(TO_KEYS + """
        state.chosen = [{ label: "A", atco: "1800SB12341", name: "Station Road", indicator: "" }];
        state.keys.find((key) => key.name === "BODS_API_KEY").set = false;
        enterKeys();
        click("key-RDM_API_KEY-later");
        console.log(JSON.stringify({ shown: shown(), rail: $("key-RDM_API_KEY-error").textContent,
                                     bus: $("key-BODS_API_KEY-error").textContent, focus: document.activeElement.id }));
    """, begin=NO_RAIL_KEY)
    assert found["shown"] == ["step-keys"] and found["focus"] == "key-BODS_API_KEY"
    assert "go back and change" in found["bus"] and found["rail"] == ""


@needs_node
def test_the_station_shortcut_sends_the_choice_and_the_stops_shortcut_never_does():
    keys_off = {**BEGIN, "keys": [dict(KEYS_SET[0], set=False), KEYS_SET[1]]}
    station = run_wizard("""
        click("station-next");
        await settle();
        click("walk-next");
        await settle();
        click("key-RDM_API_KEY-later");
        click("save");
        await settle();
        console.log(JSON.stringify(asked("finish")));
    """, "?step=station", begin=keys_off, station={"station": {"crs": "GLO", "name": "Glossop", "lat": 53.44,
                                                                "lon": -1.95, "distance_m": 2000}})
    [saved] = station
    assert saved["only"] == "station" and saved["station_crs"] == "GLO" and saved["without_keys"] == ["RDM_API_KEY"]
    stops = run_wizard("""
        const { laterKeys } = await import("./finish.js");
        state.railLater = true;
        console.log(JSON.stringify(laterKeys()));
    """, "?step=stops", begin=keys_off)
    assert stops == []


@needs_node
def test_next_waits_for_the_walk_inputs():
    found = run_wizard(TO_TRAMS + """
        click("trams-next");
        click("walk-next");
        const before = shown();
        await settle();
        click("walk-next");
        console.log(JSON.stringify([before, shown(), state.walkMinutes]));
    """, station=FILTER_MAN, walk={"walk": {"GLO": {"minutes": 6, "source": "route"}}})
    assert found == [["step-walk"], ["step-keys"], {"GLO": 6}]


@needs_node
@pytest.mark.parametrize("part", ["station", "stops"])
def test_shortcuts_can_leave_just_the_saved_tram(part):
    saved = {**SAVED_NOW, "stops": [], "filter": None, "station": SAVED_NOW["station"] if part == "station" else None,
             "trams": [{"label": "T", "code": "9400ZZMAPIC", "name": "Piccadilly", "kind": "metrolink", "walk": 4}]}
    found = run_wizard("""
        if (state.only === "station") {
          $("station-GLO").checked = false;
          $("station-none").checked = true;
        }
        click(state.only + "-next");
        await settle();
        console.log(JSON.stringify(shown()));
    """, "?step=" + part, saved=saved)
    assert found == ["step-walk"]


SAVED_TRAM = {**SAVED_NOW, "stops": [], "trams": [
    {"label": "V", "code": "9400ZZMAPIC", "name": "Piccadilly", "kind": "metrolink", "walk": 4},
]}


@needs_node
def test_failed_tram_lookup_keeps_the_saved_stop_label_and_walk_on_review_and_save():
    found = run_wizard(TO_TRAMS + """
        const step = shown();
        if (state.step === "trams") click("trams-next");
        await settle();
        click("walk-next");
        click("keys-next");
        click("views-next");
        const summary = $("summary").textContent;
        click("save");
        await settle();
        console.log(JSON.stringify({step, summary, sent: asked("finish")[0]}));
    """, saved=SAVED_TRAM, station=FILTER_MAN, trams=None)
    assert found["sent"]["trams"] == {"V": "9400ZZMAPIC"}
    assert found["sent"]["walk"]["9400ZZMAPIC"] == 4
    assert "V: Piccadilly, 4 min walk" in found["summary"]
    assert found["step"] == ["step-trams"]


@needs_node
def test_failed_tram_lookup_can_be_retried():
    found = run_wizard(TO_TRAMS + """
        answers.trams = {trams: []};
        click("trams-retry");
        await settle();
        console.log(JSON.stringify([asked("trams").length, $("trams-retry").hidden,
                                    $("trams-list").querySelector("input").checked]));
    """, saved=SAVED_TRAM, station=FILTER_MAN, trams=None)
    assert found == [2, True, True]


@needs_node
def test_losing_the_saved_response_does_not_start_a_blank_wizard():
    found = run_wizard("""
        console.log(JSON.stringify({ step: state.step, message: $("loading").textContent }));
    """, saved=None)
    assert not found["step"] and "Reload" in found["message"]


@needs_node
def test_back_during_a_tram_retry_stays_on_the_previous_step():
    found = run_wizard(TO_TRAMS + """
        answers.trams = {trams: []};
        click("trams-retry");
        window.history.back();
        await settle();
        console.log(JSON.stringify(shown()));
    """, saved=SAVED_TRAM, station=FILTER_MAN, trams=None)
    assert found == ["step-stops"]


@needs_node
def test_check_and_save_flags_removed_and_relabelled_stops_and_replaced_walks():
    found = run_wizard("""
        const { enterFinish } = await import("./finish.js");
        state.home = {label: "Home"};
        state.station = state.saved.station;
        state.chosen = [{...state.saved.stops[0], label: "B"}];
        state.walkMinutes = {GLO: 0, "1800SB12341": 9};
        state.chosenViews = ["dashboard"];
        enterFinish();
        const changed = $("changes-list").textContent;
        state.chosen = state.saved.stops;
        state.chosenViews = ["board"];
        state.filter = state.saved.filter;
        state.walkMinutes = {GLO: 6, "1800SB12341": 3};
        enterFinish();
        console.log(JSON.stringify({changed, hidden: $("changes").hidden, cleared: $("changes-list").textContent}));
    """)
    assert "Remove bus stop Z (1800SB99999)" in found["changed"]
    assert "Relabel bus stop A (Station Road) as B" in found["changed"]
    assert "from 6 min to 0 min" in found["changed"] and "from 3 min to 9 min" in found["changed"]
    assert "Manchester Piccadilly" in found["changed"] and "Switch off the board" in found["changed"]
    assert found["hidden"] and not found["cleared"]


@needs_node
def test_station_shortcut_reports_only_what_it_can_switch_off():
    found = run_wizard("""
        const { enterFinish } = await import("./finish.js");
        state.station = null;
        state.filter = null;
        enterFinish();
        console.log(JSON.stringify($("changes-list").textContent));
    """, "?step=station", saved={**SAVED_NOW, "trams": SAVED_TRAM["trams"]})
    assert found == "Switch off trains from Glossop."


@needs_node
def test_superseded_tram_retry_cannot_replace_choices_at_the_new_home():
    found = run_wizard(TO_TRAMS + """
        let release;
        const original = globalThis.fetch;
        answers.trams = {trams: [{code: "9400ZZMAALT", name: "Old home"}]};
        globalThis.fetch = async (...args) => {
          const response = await original(...args);
          return new Promise(resolve => { release = () => resolve(response); });
        };
        click("trams-retry");
        await settle();
        window.history.back();
        globalThis.fetch = original;
        state.home.lat += 0.1;
        answers.trams = {trams: [{code: "9400ZZMABRY", name: "New home"}]};
        click("stops-next");
        await settle();
        release();
        await settle();
        console.log(JSON.stringify([shown(), state.trams[0].name, $("trams-list").textContent]));
    """, saved=SAVED_TRAM, station=FILTER_MAN, trams=None)
    assert found[0] == ["step-trams"]
    assert found[1] == "New home" and "New home" in found[2]
