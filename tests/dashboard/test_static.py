
"""Static checks on the dashboard's browser files and its contract fixtures.

The page runs under `script-src 'self'; style-src 'self'`, sets feed text only
as text, and ships a vendored Leaflet pinned by hash. These tests keep it that
way without a browser.
"""

import hashlib
import json
import re
import shutil
import subprocess
from datetime import date, timedelta
from html.parser import HTMLParser

import pytest
from PIL import Image

from tests.contrast import assert_contrast, contrast, luminance
from tests.paths import FIXTURES, ROOT

STATIC = ROOT / "src" / "twobells" / "dashboard_static"
VENDOR = STATIC / "vendor"

OWN_FILES = [p for p in STATIC.rglob("*") if p.is_file() and VENDOR not in p.parents]
OWN_JS = [p for p in OWN_FILES if p.suffix == ".js"]

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node isn't installed: the page's behaviour tests need it")


def run_js(script):
    """Runs script as an ES module under node, in the static folder, with
    tests/fixtures/fake_dom.mjs giving it a document; returns what it prints
    with console.log, read as JSON."""
    prelude = f'import {{ spoken, elements, byClass }} from "{(FIXTURES / "fake_dom.mjs").as_uri()}";\n'
    done = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], cwd=STATIC,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# --- index.html ---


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


PAGES = ["index.html", "performance.html", "journeys.html"]


def _page(name="index.html"):
    parser = _Page()
    parser.feed((STATIC / name).read_text(encoding="utf-8"))
    return parser


@pytest.mark.parametrize("name", PAGES)
def test_pages_have_no_inline_script_style_or_handlers(name):
    page = _page(name)
    assert not page.inline_script
    tags = [tag for tag, _ in page.elements]
    assert "style" not in tags
    for tag, attrs in page.elements:
        assert "style" not in attrs, f"<{tag}> has a style attribute"
        handlers = [name for name in attrs if name.startswith("on")]
        assert not handlers, f"<{tag}> has {handlers}"
        if tag == "script":
            assert attrs.get("src"), "every script must be an external file"


@pytest.mark.parametrize("name", PAGES)
def test_pages_are_british_english(name):
    html = [attrs for tag, attrs in _page(name).elements if tag == "html"]
    assert html == [{"lang": "en-GB", "data-theme": "modern"}]


def test_index_has_one_polite_live_region():
    regions = [attrs for _, attrs in _page().elements if "aria-live" in attrs]
    assert [r["aria-live"] for r in regions] == ["polite"]


# --- References resolve to shipped files ---


def _served(url):
    """The file the server answers a same-origin URL with, per the contract."""
    pages = {"/journeys": "journeys.html", "/": "index.html",
              "/performance": "performance.html", "/manifest.webmanifest": "manifest.webmanifest"}
    if url in pages:
        return STATIC / pages[url]
    assert url.startswith("/static/"), f"unexpected path {url}"
    return STATIC / url.removeprefix("/static/")


@pytest.mark.parametrize("name", PAGES)
def test_page_references_resolve(name):
    refs = []
    for _tag, attrs in _page(name).elements:
        for attr in ("href", "src"):
            value = attrs.get(attr)
            # /settings is the server's own settings area, not a file.
            if value and not value.startswith(("#", "https://")) and value != "/settings":
                refs.append(value)
    assert {"journeys.html": "/static/journeys.js", "index.html": "/static/main.js",
            "performance.html": "/static/performance.js"}[name] in refs
    for ref in refs:
        assert _served(ref).is_file(), ref


def _part(name, tag):
    """The elements of a page's <header>, or <footer>, as (tag, attrs)."""
    page = _page(name)
    start = next(i for i, (t, _) in enumerate(page.elements) if t == tag)
    # The header ends where <main> starts; the footer where the live region does, or with the page.
    ends = {"header": lambda t, attrs: t == "main", "footer": lambda t, attrs: attrs.get("id") == "live"}[tag]
    end = next((i for i in range(start + 1, len(page.elements)) if ends(*page.elements[i])), len(page.elements))
    return page.elements[start:end]


def _footer_links(name):
    return [attrs for tag, attrs in _part(name, "footer") if tag == "a" and "foot-link" in attrs.get("class", "")]


@pytest.mark.parametrize("name", PAGES)
def test_the_header_holds_only_the_place_the_time_and_the_connection(name):
    # Look, Performance and Settings are in the footer: the header is for a glance.
    tags = {tag for tag, _ in _part(name, "header")}
    assert not tags & {"a", "select", "button", "nav"}


# The settings are on a port of their own: the server writes it into the link as
# it starts (web/server.py, SETTINGS_PORT_SLOT), and settingslink.js points the
# link there. Without it, /settings here is a page saying where they are.
SETTINGS_LINK = {"class": "foot-link", "id": "settings-link", "href": "/settings", "data-port": "<!-- settings port -->"}


def test_the_footer_links_to_the_performance_page_and_the_settings():
    # The Performance link has an id: the page hides it when the settings leave Performance out.
    assert _footer_links("index.html") == [{"class": "foot-link", "href": "/journeys"},
                                           {"class": "foot-link", "id": "performance-link", "href": "/performance"},
                                           SETTINGS_LINK]
    assert ("nav", {"class": "foot-nav", "aria-label": "Other pages"}) in _part("index.html", "footer")


def test_the_performance_page_footer_links_back_to_the_departures_and_the_settings():
    assert _footer_links("performance.html") == [{"class": "foot-link", "href": "/"}, SETTINGS_LINK]
    assert ("nav", {"class": "foot-nav", "aria-label": "Other pages"}) in _part("performance.html", "footer")
    # The same Look picker as the dashboard's, its look set before the first paint.
    assert _look_options("performance.html") == _look_options("index.html")
    assert ("script", {"src": "/static/theme.js"}) in _page("performance.html").elements


# --- The Look picker ---


def _look_options(name="index.html"):
    """A page's Look picker's options, as (value, words)."""
    html = (STATIC / name).read_text(encoding="utf-8")
    picker = re.search(r'<label for="look">Look</label>\s*<select id="look">(.*?)</select>', html, re.S)
    assert picker, "a <select id=look> with its own visible label"
    return re.findall(r'<option value="([\w-]+)">([^<]+)</option>', picker.group(1))


def _looks():
    return [value for value, _ in _look_options()]


@pytest.mark.parametrize("name", PAGES)
def test_the_look_picker_is_a_labelled_list_of_every_look_in_the_footer(name):
    assert _look_options(name) == [("modern", "Standard"), ("board", "Dot matrix"), ("tft", "TFT"),
                                   ("flap", "Split-flap")]
    assert ("select", {"id": "look"}) in _part(name, "footer")
    # Nothing left of the old toggle button.
    assert 'id="theme-toggle"' not in (STATIC / name).read_text(encoding="utf-8")


def test_theme_js_knows_every_look_the_picker_offers():
    js = (STATIC / "theme.js").read_text(encoding="utf-8")
    known = re.search(r"const LOOKS = \[([^\]]*)\];", js)
    assert known and re.findall(r'"([\w-]+)"', known.group(1)) == _looks()


def test_every_look_has_a_palette_and_a_dimmed_one():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    for look in _looks():
        if look != "modern":  # the Standard look's is the page's own, light and dark
            assert f'/* theme: {look} */\n:root[data-theme="{look}"] {{' in css, look
        assert f':root[data-kiosk][data-dim][data-theme="{look}"] {{' in css, look
    # The Standard look's dark palette is its own, not every other look's.
    assert '  :root[data-theme="modern"] {' in css and ':not([data-theme=' not in css


def test_the_look_picker_is_easy_to_use_by_keyboard_and_touch_and_kept_per_browser():
    # The browser's own list: Tab reaches it and the arrow keys choose, and
    # the page's focus ring shows on it. It is as big a target as the buttons.
    assert _css_value(".look select", "min-height") == "2.75rem"
    assert _css_value(":focus-visible", "outline") == "2px solid var(--focus)"
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if ".look" in selectors or "select" in selectors:
            assert "outline" not in body, selectors
    for name in ("main.js", "performance.js", "journeys.js"):
        assert "setUpLook();" in (STATIC / name).read_text(encoding="utf-8"), name
    # A wall tablet has nothing to press: the picker is left out.
    assert "display: none" in " ".join(_css_rules(":root[data-kiosk] .look"))


@needs_node
def test_choosing_a_look_shows_it_and_keeps_it_for_this_browser():
    found = run_js("""
        import { setUpLook } from "./look.js";
        const saved = {};
        globalThis.localStorage = { getItem: (k) => saved[k] ?? null, setItem: (k, v) => { saved[k] = v; } };
        const run = (shown, picks) => {
          const root = { dataset: { theme: shown } };
          let change;
          const look = {
            value: "", options: ["modern", "board", "tft"].map((value) => ({ value })),
            addEventListener: (type, fn) => { if (type === "change") change = fn; },
          };
          document.documentElement = root;
          document.getElementById = (id) => (id === "look" ? look : null);
          setUpLook();
          const seen = [[root.dataset.theme, look.value]];
          for (const pick of picks) {
            look.value = pick;
            change();
            seen.push([root.dataset.theme, look.value, saved["dashboard.theme"] ?? null]);
          }
          return seen;
        };
        console.log(JSON.stringify([run("board", ["tft", "modern"]), run("neon", [])]));
    """)
    assert found == [
        [["board", "board"], ["tft", "tft", "tft"], ["modern", "modern", "modern"]],
        [["modern", "modern"]],  # not a look: the Standard one
    ]


@needs_node
def test_the_settings_link_goes_to_their_own_port_at_the_name_this_page_was_opened_at():
    found = run_js("""
        import { pointSettingsLink } from "./settingslink.js";
        const point = (hostname, port) => {
          globalThis.location = { protocol: "https:", hostname };  // the server is plain HTTP, whatever it says
          const link = { href: "/settings", dataset: { port } };
          document.getElementById = (id) => (id === "settings-link" ? link : null);
          pointSettingsLink();
          return link.href;
        };
        const seen = [point("glossop.local", "8091"), point("192.168.1.20", "8093"), point("[fd00::1]", "8091")];
        // Not filled in, or not a port: the link stays as it is.
        for (const port of ["<!-- settings port -->", "", "0", "65536", "80 91", "8091/x", "1e4", undefined]) {
          seen.push(point("glossop.local", port));
        }
        document.getElementById = () => null;
        pointSettingsLink();  // no link: nothing to do
        console.log(JSON.stringify(seen));
    """)
    assert found == ["http://glossop.local:8091/settings", "http://192.168.1.20:8093/settings",
                     "http://[fd00::1]:8091/settings", *["/settings"] * 8]


def test_both_pages_point_their_settings_link():
    for name in ("main.js", "performance.js", "journeys.js"):
        js = (STATIC / name).read_text(encoding="utf-8")
        assert 'import { pointSettingsLink } from "./settingslink.js";' in js and "pointSettingsLink();" in js, name


IMPORT = re.compile(
    r"""(?:\bimport\s*\(\s*|\bimport\s+(?:[\w*{}\s,$]+\s+from\s+)?|\bexport\s+[\w*{}\s,$]+\s+from\s+)["']([^"']+)["']"""
)


def test_js_imports_resolve():
    seen = 0
    for path in OWN_JS:
        for spec in IMPORT.findall(path.read_text(encoding="utf-8")):
            assert spec.startswith("./"), f"{path.name}: bare or absolute import {spec!r}"
            target = (path.parent / spec).resolve()
            assert target.is_file(), f"{path.name}: {spec} does not exist"
            seen += 1
    assert seen > 10  # the pattern really is finding imports


def test_leaflet_loads_only_by_dynamic_import():
    for path in OWN_JS:
        text = path.read_text(encoding="utf-8")
        static = re.findall(r"""^\s*import\s+(?:[^"'();]*?\s+from\s+)?["']([^"']+)["']""", text, re.M)
        if path.name == "map.js":
            assert "./dom.js" in static  # the pattern really is finding imports
        assert not [spec for spec in static if "leaflet" in spec], f"{path.name} imports Leaflet up front"
    assert 'import("./vendor/leaflet-1.9.4/leaflet-src.esm.js")' in (STATIC / "basemap.js").read_text()
    assert [p.name for p in OWN_JS if "leaflet-src" in p.read_text(encoding="utf-8")] == ["basemap.js"]


def test_every_map_is_made_in_one_place():
    # The dashboard's maps and the wizard's: OSM's tiles, our own credit, no motion when asked for less.
    makers = [p.name for p in OWN_JS if re.search(r"\bL\.(?:map|tileLayer)\(", p.read_text(encoding="utf-8"))]
    assert makers == ["basemap.js"]
    basemap = (STATIC / "basemap.js").read_text(encoding="utf-8")
    assert "attributionControl: false" in basemap and "zoomAnimation: animate" in basemap
    assert 'referrerPolicy: "strict-origin-when-cross-origin"' in basemap
    assert re.findall(r'^import .* from "([^"]+)";$', basemap, re.M) == ["./dom.js"]  # all the wizard is served
    asks = [p.name for p in OWN_JS if "matchMedia" in p.read_text(encoding="utf-8")]
    assert asks == ["dom.js"]


# --- No HTML injection sinks in our code ---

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
    # Leaflet parses a string it is given as content as HTML: popups, tooltips and icons get nodes.
    (re.compile(r"""\.(?:bindPopup|bindTooltip|setContent)\(\s*["'`]"""), "Leaflet content given a string"),
    (re.compile(r"""\bhtml:\s*["'`]"""), "divIcon html given a string"),
]


@pytest.mark.parametrize("sink", [
    '.bindPopup("<b>bus</b>")', ".bindTooltip(`${name}`)", ".setContent('x')", 'L.divIcon({ html: "<span>" })',
    "L.divIcon({ html: `<span>${line}</span>` })",
])
def test_the_sink_ban_catches_leaflet_content_given_as_a_string(sink):
    assert [name for pattern, name in BANNED if pattern.search(sink)]
    assert not [name for pattern, name in BANNED if pattern.search('.bindPopup(h("span", {}, name))')]


@pytest.mark.parametrize("path", [p for p in OWN_FILES if p.suffix in {".js", ".html", ".css"}], ids=lambda p: p.name)
def test_no_html_sinks_outside_vendor(path):
    text = path.read_text(encoding="utf-8")
    found = [name for pattern, name in BANNED if pattern.search(text)]
    assert not found, f"{path.name} uses {found}"


def test_no_dev_files_shipped():
    assert not (STATIC / "dev").exists()
    assert not list(STATIC.rglob("*.map"))


# --- Manifest and icons ---


def test_manifest_is_valid_and_its_icons_exist():
    manifest = json.loads((STATIC / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["start_url"] == "/"
    sizes = {}
    for icon in manifest["icons"]:
        path = _served(icon["src"])
        assert path.is_file(), icon["src"]
        if icon["type"] == "image/png":
            with Image.open(path) as image:
                assert image.format == "PNG"
                assert f"{image.width}x{image.height}" == icon["sizes"]
                sizes[icon["sizes"]] = path
    assert set(sizes) == {"192x192", "512x512"}


def test_apple_touch_icon_is_180():
    with Image.open(STATIC / "icons" / "apple-touch-icon.png") as image:
        assert (image.format, image.size) == ("PNG", (180, 180))
        assert image.mode == "RGB"  # iOS shows transparency as black


# --- Vendored Leaflet ---


def test_vendor_hashes_match():
    leaflet = VENDOR / "leaflet-1.9.4"
    listed = {}
    for line in (leaflet / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        listed[name.lstrip("*")] = digest
    assert set(listed) == {"LICENSE", "leaflet-src.esm.js", "leaflet.css"}
    for name, digest in listed.items():
        assert hashlib.sha256((leaflet / name).read_bytes()).hexdigest() == digest, name
    shipped = {p.name for p in leaflet.iterdir()}
    assert shipped == set(listed) | {"SHA256SUMS"}, "a vendored file is not pinned"


def test_vendored_inter_is_pinned_and_licensed():
    inter = VENDOR / "inter-4.1"
    listed = {}
    for line in (inter / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        listed[name] = digest
    assert set(listed) == {"InterVariable.woff2", "LICENSE"}
    for name, digest in listed.items():
        assert hashlib.sha256((inter / name).read_bytes()).hexdigest() == digest, name
    assert {p.name for p in inter.iterdir()} == set(listed) | {"SHA256SUMS"}, "a vendored file is not pinned"
    assert "SIL Open Font License, Version 1.1" in (inter / "LICENSE").read_text()


def test_the_page_uses_the_vendored_inter_with_tabular_times():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    face = re.search(r"@font-face\s*\{([^}]*)\}", css)
    assert face, "no @font-face"
    assert 'font-family: "Inter"' in face.group(1) and "font-display: swap" in face.group(1)
    assert 'url("/static/vendor/inter-4.1/InterVariable.woff2") format("woff2")' in face.group(1)
    assert _served("/static/vendor/inter-4.1/InterVariable.woff2").is_file()
    assert re.search(r'--font:\s*"Inter"', css)
    assert re.search(r"--tnum:\s*tabular-nums", css) or "font-variant-numeric: tabular-nums" in css


# The type scale's sizes of 20px and up: --t-lg is 1.25rem, the others larger.
# --t-clock is at least --t-xl: 2.25rem and up, and --t-xl itself on a wall tablet.
LARGE_SIZES = {"var(--t-lg)", "var(--t-xl)", "var(--t-hero)", "var(--t-clock)"}


def test_the_board_look_uses_the_dot_face_only_at_20px_and_up():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    faces = re.findall(r"@font-face\s*\{([^}]*)\}", css)
    dots = [face for face in faces if 'font-family: "Departureboard Dots"' in face]
    assert len(dots) == 1 and "font-display: swap" in dots[0]
    assert 'url("/static/fonts/DepartureboardDots.woff2") format("woff2")' in dots[0]
    assert _served("/static/fonts/DepartureboardDots.woff2").is_file()
    assert re.search(r'--dots:\s*"Departureboard Dots", "Inter"', css)
    bare = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*var\(--dots\)[^{}]*)\}", bare)
    assert len(rules) >= 3
    for selectors, body in rules:
        assert all(s.strip().startswith(':root[data-theme="board"]') for s in selectors.split(",")), selectors
        size = re.search(r"font-size:\s*([^;]+);", body)
        assert size and size.group(1).strip() in LARGE_SIZES, selectors
    assert re.search(r"--font:\s*\"Inter\"", css) and "monospace" not in css


def test_the_board_look_keeps_a_long_destination_to_one_line():
    # The dot face stays at 20px (above); a destination too long for its
    # column is cut short on one line instead of wrapping the row taller.
    dest = ':root[data-theme="board"] table.board .dest'
    assert _css_value(dest, "display") == "-webkit-box"
    assert _css_value(dest, "-webkit-box-orient") == "vertical"
    assert _css_value(dest, "-webkit-line-clamp") == "1" and _css_value(dest, "line-clamp") == "1"
    assert _css_value(dest, "overflow") == "hidden"
    # Only in the Board look: in the modern one a long name wraps.
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if "line-clamp" in body and ".dest" in selectors:
            assert all(s.strip().startswith(':root[data-theme="board"]') for s in selectors.split(",")), selectors


def test_the_board_look_has_no_fake_led_effects():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    board = "".join(re.findall(r':root\[data-theme="board"\][^{]*\{[^}]*\}', css))
    assert board
    for effect in ("radial-gradient", "letter-spacing: 0", "text-shadow", "animation", "repeating-linear-gradient"):
        assert effect not in board, effect


# --- Icons ---


@needs_node
def test_icons_are_hidden_svg_drawn_in_the_text_colour():
    found = run_js("""
        import { icon, ICONS } from "./icons.js";
        import { weatherIcon } from "./weather.js";
        const drawn = ICONS.map((name) => {
          const el = icon(name);
          return [el.nodeName, el.getAttribute("aria-hidden"), el.getAttribute("stroke"), el.childNodes.length];
        });
        const weather = [];
        for (let code = 0; code < 100; code++) for (const day of [true, false]) weather.push(weatherIcon(code, day));
        console.log(JSON.stringify({ names: ICONS, drawn, weather, missing: icon("no-such-icon") }));
    """)
    assert len(found["names"]) >= 20 and found["missing"] is None
    assert all(d[:3] == ["svg", "true", "currentColor"] and d[3] > 0 for d in found["drawn"])
    assert {w for w in found["weather"] if w is not None} <= set(found["names"])
    assert "sun" in found["weather"] and "moon" in found["weather"] and "cloud-rain" in found["weather"]


@needs_node
def test_a_status_shown_short_is_said_in_full():
    found = run_js("""
        import { statusBadge } from "./board.js";
        const shown = (node) => byClass(node, "badge-text").map((el) => el.childNodes.map((c) => c.nodeValue).join(""));
        const badges = [statusBadge("late", "Exp 07:19", "Expected 07:19"), statusBadge("on_time", "On time", "On time"),
                        statusBadge("late", "Delayed")];
        console.log(JSON.stringify(badges.map((b) => [shown(b), spoken(b)])));
    """)
    assert found == [
        [["Exp 07:19"], "Expected 07:19"],
        [["On time"], "On time"],
        [["Delayed"], "Delayed"],
    ]


def test_every_icon_the_page_asks_for_is_in_the_set():
    names = set(re.findall(r'^  "([a-z-]+)": \[', (STATIC / "icons.js").read_text(encoding="utf-8"), re.M))
    asked = set()
    for path in OWN_JS:
        text = path.read_text(encoding="utf-8")
        for call in re.findall(r"\bicon\(([^()]*)\)", text):
            asked.update(re.findall(r'"([a-z-]+)"', call))
    # The status, connection and severity tables name their icons too.
    js = {path.name: path.read_text(encoding="utf-8") for path in OWN_JS}
    tables = [
        ("board.js", "ICON", r': "([a-z-]+)"'),  # status -> icon
        ("header.js", "CONNECTION", r'\["([a-z-]+)", "'),  # [icon, words]
        ("disruptions.js", "SEVERITY", r', "([a-z-]+)"\],'),  # [words, class, icon]
    ]
    for name, table, entry in tables:
        body = re.search(r"const %s = \{(.*?)\};" % table, js[name], re.S).group(1)
        found = re.findall(entry, body)
        assert found, table
        asked.update(found)
    assert asked and asked <= names, asked - names


PICTOGRAPHS = re.compile("[←-⇿⌀-⏿①-⓿■-➿⬀-⯿︎️]")


def test_no_text_glyphs_stand_in_for_icons():
    # They fall back to whatever font has them, so they come out at odd sizes.
    for path in [*OWN_JS, STATIC / "index.html"]:
        found = PICTOGRAPHS.findall(path.read_text(encoding="utf-8"))
        assert not found, f"{path.name}: {found}"


# --- Colour contrast in every theme ---


# The looks, and a wall tablet's dimmed ones for its quiet windows.
THEMES = ["modern-light", "modern-dark", "board", "tft", "flap", "kiosk-dim", "kiosk-dim-board", "kiosk-dim-tft",
          "kiosk-dim-flap"]
# A dark look's dimmed palette, which overrides that look on a wall tablet.
DIMMED = {"kiosk-dim-board": "board", "kiosk-dim-tft": "tft", "kiosk-dim-flap": "flap"}


def _palettes():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    palettes = {}
    for name in THEMES:
        match = re.search(r"/\* theme: %s \*/[^{]*\{(?:[^{}]*\{)?([^{}]*)\}" % name, css)
        assert match, name
        palettes[name] = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})\b", match.group(1)))
    # The dark looks override the light one; a wall tablet's dimmed Dot
    # matrix or TFT look overrides that look.
    base = {dim: {**palettes["modern-light"], **palettes[look]} for dim, look in DIMMED.items()}
    return {name: {**base.get(name, palettes["modern-light"]), **tokens} for name, tokens in palettes.items()}


TEXT_PAIRS = [
    ("fg", "bg"), ("fg", "surface"), ("muted", "surface"), ("muted", "bg"), ("accent", "surface"),
    ("accent", "bg"), ("accent-fg", "accent"), ("ok-fg", "ok-bg"), ("late-fg", "late-bg"), ("bad-fg", "bad-bg"),
    ("unk-fg", "unk-bg"), ("leave-fg", "leave-bg"), ("badge-fg", "badge-bg"), ("bad-fg", "surface"),
    ("muted", "unk-bg"),
    # The boards: late words and the live mark straight on the surface, and
    # a row's text on its hover tint.
    ("late-fg", "surface"), ("ok-fg", "surface"), ("fg", "surface-2"), ("muted", "surface-2"),
    # The hero: its quiet lines, confidence words and a pressed Remind me.
    ("muted", "leave-bg"), ("ok-fg", "leave-bg"), ("late-fg", "leave-bg"), ("accent", "leave-bg"),
    # Sections sit straight on the page, not on cards: the same on its background.
    ("late-fg", "bg"), ("ok-fg", "bg"), ("bad-fg", "bg"),
]
OUTLINE_PAIRS = [("focus", "bg"), ("focus", "surface"), ("edge", "surface"), ("edge", "bg")]


@pytest.mark.parametrize("theme", THEMES)
def test_theme_contrast(theme):
    assert_contrast(theme, _palettes()[theme], TEXT_PAIRS, OUTLINE_PAIRS)


# The TFT look's own: its yellow times on the boards and the clock, and the
# words in its status pills.
TFT_PAIRS = [("time", "bg"), ("time", "surface"), ("time", "surface-2"), ("pill-ink", "pill-ok"),
             ("pill-ink", "pill-late"), ("pill-bad-ink", "pill-bad")]


@pytest.mark.parametrize("theme", ["tft", "kiosk-dim-tft"])
def test_the_tft_looks_times_and_pills_are_readable(theme):
    assert_contrast(theme, _palettes()[theme], TFT_PAIRS, [])


def test_the_tft_look_puts_times_in_yellow_and_each_status_in_its_own_pill():
    for selector in (":root[data-theme=\"tft\"] table.board .time", ":root[data-theme=\"tft\"] table.board .due",
                     ":root[data-theme=\"tft\"] .clock"):
        assert _css_value(selector, "color") == "var(--time)", selector
    for status, fill, ink in (("on_time", "ok", "pill-ink"), ("late", "late", "pill-ink"),
                              ("cancelled", "bad", "pill-bad-ink")):
        selector = f':root[data-theme="tft"] .badge.st-{status}'
        assert _css_value(selector, "background") == f"var(--pill-{fill})"
        assert _css_value(selector, "color") == f"var(--{ink})"
        assert _css_value(selector, "border-radius") == "999px"
    # The status words are still in each badge: the pill only backs them up.
    assert "badge-text" in (STATIC / "board.js").read_text(encoding="utf-8")


# The Split-flap look's own: the letters on its tiles, a late status's amber
# ones, and a cancelled one's black on amber tiles.
FLAP_PAIRS = [("tile-fg", "tile"), ("late-fg", "tile"), ("tile-bad-fg", "tile-bad")]


@pytest.mark.parametrize("theme", ["flap", "kiosk-dim-flap"])
def test_the_split_flap_looks_tiles_are_readable(theme):
    assert_contrast(theme, _palettes()[theme], FLAP_PAIRS, [])


def test_the_split_flap_look_draws_each_tile_split_across_the_middle():
    assert _css_value(':root[data-theme="flap"] .flap-tile', "background") == "var(--tile)"
    assert _css_value(':root[data-theme="flap"] .flap-tile', "color") == "var(--tile-fg)"
    assert _css_value(':root[data-theme="flap"] .flap-tile::after', "top") == "50%"
    assert _css_value(':root[data-theme="flap"] .flap-word', "white-space") == "nowrap"
    assert _css_value(':root[data-theme="flap"] .badge.st-cancelled .flap-tile', "background") == "var(--tile-bad)"
    # It flips by script, a frame at a time, which reduced motion turns off: no CSS animation to stop.
    for body in _css_rules(".flap-"):
        assert "animation" not in body and "transition" not in body


@needs_node
def test_the_split_flap_letters_flip_as_the_hdmi_boards_do():
    from twobells.board.flaps import DRUM, FLAP_STEPS, flap_frames

    pairs = [("07:12", "07:42"), ("Exp 07:49", "Cancelled"), ("On time", "Exp 07:49"), ("Hyde", "Manchester"),
             ("Manchester Piccadilly", "Hyde"), ("12 min", "11 min"), ("Glossop", "Glössop"), ("A", "a"), ("", "61")]
    found = run_js("""
        import { DRUM, FLAP_STEPS, FLAP_MS, flapFrames } from "./flap.js";
        console.log(JSON.stringify({ drum: DRUM, steps: FLAP_STEPS, ms: FLAP_MS,
          frames: %s.map(([a, b]) => flapFrames(a, b)), same: flapFrames("07:12", "07:12") }));
    """ % json.dumps(pairs))
    assert (found["drum"], found["steps"]) == (DRUM, FLAP_STEPS)
    assert found["frames"] == [flap_frames(a, b) for a, b in pairs]
    assert found["same"] == []
    assert found["steps"] * found["ms"] < 1000  # a change is over in under a second


# A board drawn in the Split-flap look on the fake page, its first train's
# status then changed and drawn again, with the page's timers run by hand:
# `frames` is what its tiles show at each step, `said` what a screen reader
# hears then, `delays` how long each step waited.
FLIP = """
const timers = [];
globalThis.setTimeout = (fn, ms) => { timers.push([fn, ms]); return timers.length; };
const statusCell = () => cell(bodyRows("trains-board")[0], "c-status");
const tiles = () => byClass(statusCell(), "flap-tile").map((el) => el.textContent).join("");
const flip = () => {
  snapshot.trains.rows[0] = { ...snapshot.trains.rows[0], status_text: "Exp 07:25", status_spoken: "Expected 07:25" };
  renderTrains(snapshot, alerts);
  const frames = [tiles()], said = [spoken(statusCell()).trim()], delays = [];
  while (timers.length) {
    const [fn, ms] = timers.shift();
    delays.push(ms);
    fn();
    frames.push(tiles());
    said.push(spoken(statusCell()).trim());
  }
  return { frames, said, delays };
};
"""


def _flap_boards(reduce=False):
    look = 'document.documentElement = { dataset: { theme: "flap" } };\n'
    if reduce:
        look += "globalThis.matchMedia = (query) => ({ matches: query === '(prefers-reduced-motion: reduce)' });\n"
    script = _boards().replace("observeSnapshot(snapshot.generated_at);", look + "observeSnapshot(snapshot.generated_at);")
    assert script != _boards()
    return script + FLIP


@needs_node
def test_the_split_flap_look_puts_each_field_on_tiles_and_says_the_same_words():
    rows = """
        const words = () => ["trains-board", "buses-board"].flatMap((id) => bodyRows(id).map(said));
        const first = bodyRows("trains-board")[0];
        const hidden = byClass(first, "flap-tiles").map((el) => el.getAttribute("aria-hidden"));
        const onTiles = ["time", "open", "c-status"].map((cls) => shown(cell(first, cls)).trim());
    """
    flap = run_js(_flap_boards() + rows + "console.log(JSON.stringify({ words: words(), hidden, onTiles }));")
    plain = run_js(_boards() + rows + "console.log(JSON.stringify({ words: words(), hidden, onTiles }));")
    # A screen reader hears every row just as in the other looks: the tiles are hidden beside the words.
    assert flap["words"] == plain["words"] and flap["words"]
    assert flap["hidden"] == ["true"] * 3 and plain["hidden"] == []
    assert flap["onTiles"] == ["07:12", "Manchester Piccadilly", "Exp 07:19"]


@needs_node
def test_a_changed_status_flips_to_its_new_letters_in_under_a_second():
    found = run_js(_flap_boards() + "console.log(JSON.stringify(flip()));")
    frames, delays = found["frames"], found["delays"]
    assert frames[0] != "Exp 07:25" and frames[-1] == "Exp 07:25"
    assert 2 <= len(frames) <= 8 and len(set(frames)) == len(frames)  # a new frame each step
    assert all(frame.startswith("Exp 07:") for frame in frames)  # only the changed letters turn
    assert set(delays) == {60} and sum(delays) < 1000
    # Screen readers hear the new words at once, never the letters on their way.
    assert set(found["said"]) == {"Expected 07:25"}


@needs_node
def test_with_reduced_motion_the_new_letters_show_at_once():
    found = run_js(_flap_boards(reduce=True) + "console.log(JSON.stringify(flip()));")
    assert found == {"frames": ["Exp 07:25"], "said": ["Expected 07:25"], "delays": []}


@needs_node
def test_choosing_another_look_takes_the_fields_off_their_tiles():
    found = run_js(_flap_boards() + """
        import { applyFlaps, flapText } from "./flap.js";
        const before = byClass(board("trains-board"), "flap-tile").length;
        document.documentElement.dataset.theme = "tft";
        applyFlaps();
        const time = byClass(bodyRows("trains-board")[0], "time")[0];
        const after = [byClass(board("trains-board"), "flap-tile").length, time.childNodes.length, time.textContent];
        // A countdown set between drawings: plain text in another look, tiles in this one.
        const due = byClass(board("buses-board"), "due")[0];
        flapText(due, "3 min");
        const plain = [due.textContent, byClass(due, "flap-tile").length];
        document.documentElement.dataset.theme = "flap";
        flapText(due, "2 min");
        console.log(JSON.stringify({ before, after, plain, tiled: [said(due), byClass(due, "flap-tile").length] }));
    """)
    assert found["before"] > 0
    assert found["after"] == [0, 1, "07:12"]
    assert found["plain"] == ["3 min", 0]
    assert found["tiled"] == ["2 min", 5]


# --- The contract fixtures (docs/dashboard-api.md), for both sides to share ---


class Opt:
    """A value that may also be null."""

    def __init__(self, spec):
        self.spec = spec


class MapOf:
    """An object with free-form keys, each value matching spec."""

    def __init__(self, spec):
        self.spec = spec


ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?[+-]\d\d:\d\d$")
HHMM = re.compile(r"^\d\d:\d\d$")
ID = re.compile(r"^[0-9a-f]{16}$")
DAY = re.compile(r"^\d{4}-\d\d-\d\d$")


def at(value):
    return isinstance(value, str) and bool(ISO.match(value))


def hhmm(value):
    return isinstance(value, str) and bool(HHMM.match(value))


def row_id(value):
    return isinstance(value, str) and bool(ID.match(value))


def fleet_number(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9]{1,6}", value))


def registration(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Z0-9]{1,4} [A-Z0-9]{1,4}", value))


def one_of(*choices):
    return lambda value: value in choices


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check(value, spec, path="$"):
    """Asserts value matches spec: a dict of keys, a one-item list, Opt, MapOf,
    a type, or a predicate."""
    if isinstance(spec, Opt):
        if value is not None:
            check(value, spec.spec, path)
    elif isinstance(spec, MapOf):
        assert isinstance(value, dict), f"{path} is not an object"
        for key, item in value.items():
            check(item, spec.spec, f"{path}.{key}")
    elif isinstance(spec, dict):
        assert isinstance(value, dict), f"{path} is not an object"
        assert set(value) == set(spec), f"{path} keys differ: {sorted(set(value) ^ set(spec))}"
        for key, item_spec in spec.items():
            check(value[key], item_spec, f"{path}.{key}")
    elif isinstance(spec, list):
        assert isinstance(value, list), f"{path} is not a list"
        for i, item in enumerate(value):
            check(item, spec[0], f"{path}[{i}]")
    elif isinstance(spec, type):
        assert isinstance(value, spec) and not (spec is int and isinstance(value, bool)), f"{path} is not {spec.__name__}"
    else:
        assert spec(value), f"{path} = {value!r} is not valid"


def conforms(value, spec):
    """Whether value matches spec, as check asserts."""
    try:
        check(value, spec)
    except AssertionError:
        return False
    return True


STATUS = {"last_success": Opt(at), "stale": bool, "error": Opt(str), "note": Opt(str)}
ROW_STATUS = one_of("on_time", "late", "cancelled", "unknown")
HISTORY = {"phrase": Opt(str)}
BUS_HISTORY = {"phrase": Opt(str), "no_show_phrase": Opt(str)}
# Row extras (dashboard/enrich.py): when it gets there, and the bus coming to work a departure.
ARRIVES = {"name": str, "at": hhmm, "at_iso": at, "minutes": integer}
INBOUND = {"from": Opt(str), "due": hhmm, "late_min": integer, "where": str, "text": str, "followed": bool}

CALLING_POINT = {
    "name": str, "crs": Opt(str), "scheduled": Opt(hhmm), "expected": Opt(hhmm),
    "actual": Opt(hhmm), "cancelled": bool,
}
COACH = {
    "number": Opt(str), "class": Opt(one_of("first", "standard", "mixed")),
    "toilet": Opt(one_of("standard", "accessible")), "toilet_out_of_order": bool,
    "loading": Opt(lambda v: integer(v) and 0 <= v <= 100), "busy": Opt(one_of("Quiet", "Busy", "Very busy")),
}
FORMATION = {"coaches": [COACH], "loading_text": Opt(str), "detach_text": Opt(str), "reverse": bool}
ANNOUNCEMENT = {"kind": one_of("platform", "cancelled", "delayed", "next", "departs"), "text": str}
TRAIN_ROW = {
    "id": row_id, "service": str, "destination": str, "origin": Opt(str),
    "scheduled": hhmm, "scheduled_at": at, "expected": Opt(hhmm), "expected_at": Opt(at),
    "status": ROW_STATUS, "status_text": str, "status_spoken": str, "minutes_late": Opt(integer),
    "platform": Opt(str), "platform_changed": bool, "usual_platform": Opt(str), "via": Opt(str),
    "replacement_bus": bool, "ferry": bool, "length": Opt(integer), "formation": Opt(FORMATION),
    "cancel_reason": Opt(str), "delay_reason": Opt(str), "walk_min": Opt(integer), "leave_at": Opt(at),
    "calling_at": Opt(str),
    "announce": [ANNOUNCEMENT],
    "calling_points": [CALLING_POINT],
    "previous_points": [CALLING_POINT],
    "position": Opt({"where": str, "strip": {"stops": [str], "yours": integer, "train_at": Opt(number)}}),
    "history": HISTORY,
    "arrives": Opt(ARRIVES),
}
# One of your stops, by label: what tells it from another of the same name, and its walk.
BUS_STOP = {"name": Opt(str), "letter": Opt(str), "towards": Opt(str), "walk_min": Opt(integer)}
BUS_ROW = {
    "id": row_id, "trip": row_id, "line": str, "destination": str, "stop": str, "stop_name": str,
    "scheduled": hhmm, "scheduled_at": at, "expected": Opt(hhmm), "expected_at": Opt(at),
    "status": ROW_STATUS, "status_text": str, "status_spoken": str, "minutes_late": Opt(integer),
    "live": bool, "walk_min": Opt(integer), "leave_at": Opt(at),
    "vehicle": Opt({"age_s": integer, "recorded_at": at, "bearing": Opt(number),
                    "fleet_number": Opt(fleet_number), "registration": Opt(registration)}),
    "strip": Opt({"stops": [str], "yours": integer, "bus_at": Opt(number), "where": str}),
    "history": BUS_HISTORY,
    "arrives": Opt(ARRIVES),
    "inbound": Opt(INBOUND),
    "ghost": bool,
}
# One of your tram stops, by label, and a tram (or a replacement bus) from the timetable alone.
TRAM_STOP = {"name": Opt(str), "code": str, "walk_min": Opt(integer)}
TRAM_ROW = {
    "id": row_id, "line": str, "destination": str, "stop": str, "stop_name": Opt(str),
    "scheduled": hhmm, "scheduled_at": at, "expected": Opt(hhmm), "expected_at": Opt(at),
    "status": ROW_STATUS, "status_text": str, "status_spoken": str, "live": bool, "replacement_bus": bool,
    "walk_min": Opt(integer), "leave_at": Opt(at),
}
# London's metro, live from TfL (snapshot.tfl_part): every row live, with no booked time.
LONDON_ROW = {
    "id": row_id, "line": str, "line_id": str, "anonymous_prediction": bool,
    "kind": one_of("tube", "dlr", "tram", "cable-car", "river-bus"), "destination": str, "via": Opt(str),
    "stop": str, "stop_name": Opt(str), "platform": Opt(str), "bound": Opt(str), "where": Opt(str),
    "scheduled": hhmm, "scheduled_at": at, "expected": hhmm, "expected_at": at, "status": one_of("on_time"),
    "status_text": str, "status_spoken": str, "live": one_of(True), "replacement_bus": one_of(False),
    "walk_min": Opt(integer), "leave_at": Opt(at),
}
# A line and destination's last bus today (sources/lastbus.py).
LAST_BUS = {
    "line": str, "destination": str, "stop": str, "scheduled": hhmm, "scheduled_at": at, "remaining": integer,
    "show": bool,
}
WEATHER = {
    "status": STATUS,
    "rain": Opt(str),
    "now": Opt({
        "temperature": number, "feels_like": Opt(number), "code": Opt(integer), "text": str,
        "wind": Opt(number), "gust": Opt(number), "direction": Opt(number), "is_day": bool,
    }),
    "hours": [{
        "start": at, "temperature": number, "probability": Opt(number), "precipitation": Opt(number),
        "code": Opt(integer), "text": str, "wind": Opt(number), "is_day": bool,
    }],
    "sun": Opt({"sunrise": at, "sunset": at}),
}
PERIOD = {"from_at": at, "to_at": Opt(at)}
MESSAGE = {
    "text": str,
    "category": Opt(one_of("train", "station", "connections", "system", "misc", "prior_trains", "prior_other")),
    "severity": Opt(one_of("normal", "minor", "major", "severe")),
    "kind": one_of("station", "service"),
}
DISRUPTION = {
    "id": row_id, "mode": one_of("bus", "train"), "title": str, "summary": str, "reason": Opt(str),
    "from_at": at, "to_at": Opt(at), "periods": [PERIOD], "planned": bool,
    "lines": [str], "stops": [str], "places": [str],
    "severity": one_of("slight", "normal", "severe", "unknown"),
    "relevance": one_of("your_stop", "nearby", "line"),
    "link": Opt(lambda v: isinstance(v, str) and v.startswith("https://")),
}
DISRUPTIONS = {"status": {"bus": Opt(STATUS), "train": Opt(STATUS)}, "items": [DISRUPTION]}
# What the page can leave out ([dashboard] show), as docs/dashboard-api.md lists them.
SHOWABLE = ("next_to_catch", "where", "disruptions", "weather", "last_buses", "area_map", "remind", "calling_at",
            "coaches", "punctuality", "performance", "fleet_numbers", "announce")
# The metro: Metrolink's trams from TfGM's timetable, or London's live from TfL.
TRAMS_PART = {
    "label": str,
    "status": STATUS,
    "timetable": {"state": one_of("ready", "building", "missing"), "built": Opt(at)},
    "stops": MapOf(TRAM_STOP),
    "rows": [TRAM_ROW],
}
LONDON_METRO = {
    "label": one_of("Underground", "DLR", "Trams", "Cable car", "River buses", "Metro"),
    "live": one_of(True),
    "status": STATUS,
    "timetable": lambda value: value is None,
    "stops": MapOf(TRAM_STOP),
    "messages": [MESSAGE],
    "rows": [LONDON_ROW],
}
SNAPSHOT = {
    "version": integer,
    "generated_at": at,
    "title": str,
    "walk": {"train": Opt(integer), "bus": MapOf(integer), "metro": MapOf(integer)},
    "quiet": bool,
    "row_strips": bool,
    "scrolling": bool,
    "show": [one_of(*SHOWABLE)],
    "leave_modes": [one_of("train", "bus", "metro")],
    "trains": Opt({
        "station": str, "filter": Opt(str), "status": STATUS, "positions": Opt(STATUS), "messages": [MESSAGE],
        "rows": [TRAIN_ROW],
    }),
    "buses": Opt({
        "status": STATUS,
        "positions": Opt(STATUS),
        "timetable": {
            "state": one_of("ready", "building", "missing"), "built": Opt(at),
            "valid_until": Opt(lambda v: isinstance(v, str) and bool(DAY.match(v))), "journeys": Opt(integer),
        },
        "stops": MapOf(BUS_STOP),
        "rows": [BUS_ROW],
        "last_buses": [LAST_BUS],
    }),
    "metro": Opt(lambda value: conforms(value, TRAMS_PART) or conforms(value, LONDON_METRO)),
    "weather": Opt(WEATHER),
    "disruptions": Opt(DISRUPTIONS),
    "timetable_changes": Opt([{"line": str, "operator": str, "from": lambda v: isinstance(v, str) and bool(DAY.match(v))}]),
}
def lat_lon(value):
    return isinstance(value, list) and len(value) == 2 and all(number(x) for x in value)


BUS_DETAIL = {
    "id": row_id, "line": str, "destination": str, "stop": str, "stop_name": str,
    "stops": [{"name": str, "lat": number, "lon": number, "time": Opt(hhmm), "yours": bool}],
    "path": [lat_lon],
    "vehicle": Opt({"lat": number, "lon": number, "bearing": Opt(number), "recorded_at": at, "age_s": integer,
                    "fleet_number": Opt(fleet_number), "registration": Opt(registration)}),
    "where": Opt(str),
}
AREA = {
    "fetched_at": at,
    "box": Opt(lambda v: isinstance(v, list) and len(v) == 4 and all(number(x) for x in v)),
    "vehicles": [{
        "line": str, "destination": str, "lat": number, "lon": number, "bearing": Opt(number),
        "recorded_at": Opt(at), "age_s": Opt(integer), "next_stop": Opt(str),
    }],
    "stops": [{"label": str, "name": str, "lat": number, "lon": number}],
    "routes": [{"line": str, "destination": str, "path": [lat_lon]}],
}
def day(value):
    return isinstance(value, str) and bool(DAY.match(value))


FIGURES = {
    "span": integer, "since": day, "enough": bool, "days": integer, "counted": integer, "right_time": integer,
    "within_3": integer, "within_15": integer, "on_time": integer, "cancelled": integer, "unknown": integer,
}
ROUTE_FIGURES = {"label": str, "stop": Opt(str), "late_minutes": integer, "periods": [FIGURES]}
HISTORY_DETAIL = {
    "id": row_id, "mode": one_of("train", "bus"), "label": str,
    "day_type": one_of("weekday", "saturday", "sunday"), "phrase": Opt(str),
    "days": [{
        "day": day, "status": ROW_STATUS,
        "delay_min": Opt(integer), "live": bool, "reason": Opt(str),
    }],
    "route": Opt(ROUTE_FIGURES),
}
PERFORMANCE_PART = {
    "late_minutes": integer,
    "all": {"periods": [FIGURES]},
    "routes": [{"label": str, "stop": Opt(str), "periods": [FIGURES]}],
}
DELAY_REPAY = {
    "station": Opt(lambda v: isinstance(v, str) and bool(re.fullmatch(r"[A-Z]{3}", v))),
    "station_name": Opt(str), "since": day, "least_minutes": one_of(15), "off": Opt(one_of("no_filter", "no_trains", "no_details_key")),
    "trains": [{
        "day": day, "scheduled": hhmm, "destination": str, "operator": str, "booked": hhmm, "arrived": hhmm,
        "minutes_late": integer, "band": one_of(15, 30, 60, 120), "reported": bool,
    }],
}
PERFORMANCE = {"generated_at": at, "trains": PERFORMANCE_PART, "buses": PERFORMANCE_PART, "delay_repay": DELAY_REPAY}


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_london_s_metro_part_follows_the_contract(tmp_path):
    from tests.dashboard.test_collector import _london_collector

    collector, hub, _ = _london_collector(tmp_path)
    collector.poll_live_trams()
    collector.poll_tfl_status()
    snapshot = json.loads(hub.current()[1])
    check(snapshot, SNAPSHOT)
    check(snapshot["metro"], LONDON_METRO)
    assert snapshot["metro"]["rows"] and snapshot["metro"]["messages"]


def test_the_picture_tool_s_made_up_metro_follows_the_contract():
    import importlib.util

    from tests.paths import ROOT

    spec = importlib.util.spec_from_file_location("serve_doc_dashboard", ROOT / "tools" / "serve_doc_dashboard.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    generated_at = _fixture("dashboard_snapshot.json")["generated_at"]
    check(tool.sample_london(generated_at), LONDON_METRO)
    check(tool.sample_trams(generated_at), TRAMS_PART)


def test_the_picture_tool_s_busy_places_follow_the_contract():
    import importlib.util

    from tests.paths import ROOT

    spec = importlib.util.spec_from_file_location("serve_doc_dashboard", ROOT / "tools" / "serve_doc_dashboard.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    snapshots = {name: tool.scene_snapshot(scene) for name, scene in tool.SCENES.items()}
    assert set(snapshots) == {"piccadilly", "bank", "greenwich"}
    for snapshot in snapshots.values():
        check(snapshot, SNAPSHOT)
        assert "area_map" not in snapshot["show"]  # the sample's map is Glossop's
    # Manchester Piccadilly: a busy main-line board, with trams and buses too.
    piccadilly = snapshots["piccadilly"]
    trains = piccadilly["trains"]["rows"]
    assert piccadilly["leave_modes"] == ["train", "bus", "metro"] and piccadilly["metro"]["label"] == "Trams"
    assert {r["service"] for r in trains} == {"Avanti West Coast", "TransPennine Express", "Northern", "CrossCountry"}
    assert any(r["status"] == "cancelled" and r["cancel_reason"] for r in trains)
    assert any(r["platform_changed"] for r in trains)
    assert any(r["via"] for r in trains) and all(r["length"] for r in trains)
    assert {r["platform"] for r in trains} >= {"13", "14"}
    # Bank: the Underground and the DLR, a line's status and a lift out of service, and buses.
    bank = snapshots["bank"]
    assert bank["trains"] is None and bank["buses"]["rows"]
    assert {r["line_id"] for r in bank["metro"]["rows"]} >= {"central", "northern", "waterloo-city", "dlr"}
    assert {m["kind"] for m in bank["metro"]["messages"]} == {"service", "station"}
    # Greenwich: trains, the DLR, river buses, the cable car's status, and buses.
    greenwich = snapshots["greenwich"]
    assert greenwich["trains"]["rows"] and greenwich["buses"]["rows"]
    assert {r["kind"] for r in greenwich["metro"]["rows"]} == {"dlr", "river-bus"}
    assert any(m["text"].startswith("IFS Cloud Cable Car") for m in greenwich["metro"]["messages"])


def test_snapshot_fixture_follows_the_contract():
    snapshot = _fixture("dashboard_snapshot.json")
    check(snapshot, SNAPSHOT)
    trains, buses = snapshot["trains"]["rows"], snapshot["buses"]["rows"]
    assert len(trains) == 10 and len(buses) == 10
    # The cases the page has to draw are all here.
    assert any(r["status"] == "cancelled" and r["cancel_reason"] and r["leave_at"] is None for r in trains)
    assert any(r["status"] == "late" and r["delay_reason"] for r in trains)
    # A train with its coaches, one with Darwin's words alone, and most with neither.
    assert any(r["formation"] and len(r["formation"]["coaches"]) == r["length"] for r in trains)
    assert any(r["formation"] and not r["formation"]["coaches"] and r["formation"]["detach_text"] for r in trains)
    assert any(r["formation"] is None for r in trains)
    # A disruption message and a station notice, which the page shows differently.
    assert {m["kind"] for m in snapshot["trains"]["messages"]} == {"service", "station"}
    assert any(r["live"] and r["strip"] and r["strip"]["bus_at"] is not None for r in buses)
    assert any(not r["live"] and r["vehicle"] is None and r["status_text"] == "Timetable only" for r in buses)
    assert len({r["id"] for r in trains + buses}) == 20
    for row in trains + buses:
        if row["minutes_late"] is not None:
            assert row["status"] == "late"
    for row in buses:
        if row["strip"]:
            assert 0 <= row["strip"]["yours"] < len(row["strip"]["stops"])
    # Row extras: arrivals, an inbound bus, and a ghost with its history.
    assert any(r["arrives"] is None for r in trains) and any(r["arrives"] for r in trains)
    for row in trains:
        if row["status"] == "cancelled":
            assert row["arrives"] is None
    for row in trains + buses:
        if row["arrives"]:
            assert row["arrives"]["minutes"] > 0
            assert row["arrives"]["at_iso"][11:16] == row["arrives"]["at"]
    assert any(r["inbound"] for r in buses)
    assert any(r["ghost"] and r["history"]["no_show_phrase"] for r in buses)
    for row in buses:
        if row["ghost"]:
            assert not row["live"] and row["status_text"] == "Timetable only"
    # Every row has its walk; the two Henry Street stops are told apart.
    stops = snapshot["buses"]["stops"]
    assert all(r["walk_min"] == snapshot["walk"]["train"] for r in trains)
    assert all(r["walk_min"] == stops[r["stop"]]["walk_min"] for r in buses)
    assert stops["A"]["name"] == stops["B"]["name"] and stops["A"]["letter"] != stops["B"]["letter"]
    # Each line and destination's last bus, none shown under the buses on a morning.
    last = snapshot["buses"]["last_buses"]
    assert {(b["line"], b["destination"]) for b in last} == {(r["line"], r["destination"]) for r in buses}
    assert not any(b["show"] for b in last)
    assert [b["scheduled_at"] for b in last] == sorted(b["scheduled_at"] for b in last)
    # Trains: the first few have a position; the rest don't.
    assert [bool(r["position"]) for r in trains[:3]] == [True, False, True]  # the second is cancelled
    assert any(r["position"]["strip"]["train_at"] is not None for r in trains if r["position"])
    assert any(r["previous_points"] for r in trains) and not any(r["previous_points"] for r in trains[3:])
    for row in trains:
        if row["position"]:
            strip = row["position"]["strip"]
            assert 0 <= strip["yours"] < len(strip["stops"])
            if strip["train_at"] is not None:
                assert 0 <= strip["train_at"] <= len(strip["stops"]) - 1


def test_disruptions_in_the_fixture_cover_what_the_page_draws():
    snapshot = _fixture("dashboard_snapshot.json")
    items = snapshot["disruptions"]["items"]
    assert {i["mode"] for i in items} == {"bus", "train"}
    for item in items:
        assert item["periods"][0] == {"from_at": item["from_at"], "to_at": item["to_at"]}
    generated = snapshot["generated_at"]
    assert any(i["from_at"] <= generated for i in items) and any(i["from_at"] > generated for i in items)
    # A bus row the page marks: its line and stop are named by one in force at its time.
    rows = snapshot["buses"]["rows"]
    assert any(r["line"] in i["lines"] and r["stop"] in i["stops"] for i in items for r in rows)
    assert len({i["id"] for i in items}) == len(items)
    assert {i["relevance"] for i in items} >= {"your_stop", "line"}


def test_bus_fixture_follows_the_contract():
    bus = _fixture("dashboard_bus.json")
    check(bus, BUS_DETAIL)
    assert sum(stop["yours"] for stop in bus["stops"]) == 1
    # The road runs from the first stop to the last, through each in turn.
    stops = [[stop["lat"], stop["lon"]] for stop in bus["stops"]]
    assert bus["path"][0] == stops[0] and bus["path"][-1] == stops[-1]
    assert [point for point in bus["path"] if point in stops] == stops
    assert len(bus["path"]) > len(stops)  # and bends between them
    assert bus["id"] in {r["id"] for r in _fixture("dashboard_snapshot.json")["buses"]["rows"]}


def test_area_fixture_follows_the_contract():
    area = _fixture("dashboard_area.json")
    check(area, AREA)
    vehicles = area["vehicles"]
    assert any(v["next_stop"] for v in vehicles) and any(v["next_stop"] is None for v in vehicles)
    assert any(v["bearing"] is None for v in vehicles)
    assert {s["label"] for s in area["stops"]} == set(_fixture("dashboard_snapshot.json")["buses"]["stops"])
    ours = [[s["lat"], s["lon"]] for s in area["stops"]]
    for route in area["routes"]:  # at least two points, through one of our stops
        assert len(route["path"]) >= 2 and any(point in ours for point in route["path"])
    assert len({len(r["path"]) for r in area["routes"]}) > 1  # one follows the roads, one is straight


def test_history_fixture_follows_the_contract():
    history = _fixture("dashboard_history.json")
    check(history, HISTORY_DETAIL)
    days = [d["day"] for d in history["days"]]
    assert days == sorted(days, reverse=True) and len(days) <= 90
    assert [p["span"] for p in history["route"]["periods"]] == [7, 28]


def test_performance_fixture_follows_the_contract():
    report = _fixture("dashboard_performance.json")
    check(report, PERFORMANCE)
    for part in ("trains", "buses"):
        rows = [report[part]["all"], *report[part]["routes"]]
        for row in rows:
            assert [p["span"] for p in row["periods"]] == [7, 28]
            for p in row["periods"]:
                assert p["enough"] == (p["days"] >= 3)
                assert max(p["right_time"], p["within_3"], p["within_15"], p["on_time"], p["cancelled"]) <= p["counted"]
                assert p["right_time"] <= p["within_3"] <= p["within_15"]
    # The cases the page has to draw: a route with too few days, in one span or both, and a bus stop.
    trains, buses = report["trains"]["routes"], report["buses"]["routes"]
    assert any(not any(p["enough"] for p in r["periods"]) for r in trains)
    assert any(not r["periods"][0]["enough"] and r["periods"][1]["enough"] for r in buses)
    assert all(r["stop"] for r in buses) and not any(r["stop"] for r in trains)
    # Delay Repay: both bands, an estimated arrival, and one there after midnight; newest first.
    repay = report["delay_repay"]["trains"]
    assert {t["band"] for t in repay} == {15, 30} and not all(t["reported"] for t in repay)
    assert any(t["arrived"] < t["booked"] for t in repay)
    assert [t["day"] for t in repay] == sorted((t["day"] for t in repay), reverse=True)
    for train in repay:
        assert train["band"] == (30 if train["minutes_late"] >= 30 else 15) and train["minutes_late"] >= 15


def test_shape_checker_rejects_wrong_shapes():
    snapshot = _fixture("dashboard_snapshot.json")
    snapshot["trains"]["rows"][0]["id"] = "../../etc"
    with pytest.raises(AssertionError, match="id"):
        check(snapshot, SNAPSHOT)
    snapshot = _fixture("dashboard_snapshot.json")
    snapshot["buses"]["rows"][0]["extra"] = 1
    with pytest.raises(AssertionError, match="keys differ"):
        check(snapshot, SNAPSHOT)
    snapshot = _fixture("dashboard_snapshot.json")
    snapshot["version"] = True
    with pytest.raises(AssertionError, match="version"):
        check(snapshot, SNAPSHOT)
    for point in ([53.4, "-1.9"], [53.4, -1.9, 0], [53.4], {"lat": 53.4, "lon": -1.9}):
        bus = _fixture("dashboard_bus.json")
        bus["path"][1] = point
        with pytest.raises(AssertionError, match=r"path\[1\]"):
            check(bus, BUS_DETAIL)


# --- The disruption summary under the hero ---


def test_feed_links_leave_without_a_referrer_or_an_opener():
    text = (STATIC / "disruptions.js").read_text(encoding="utf-8")
    assert 'rel: "noopener noreferrer"' in text
    assert "target:" not in text  # links open in the same tab, as links do
    # Only links the server already vetted are used, and only https ones.
    assert 'link.startsWith("https://")' in text


def _inside(parent_id, child_id):
    """Whether index.html has the element child_id inside parent_id."""
    stack, inside = [], False
    html = (STATIC / "index.html").read_text(encoding="utf-8")

    class Walk(HTMLParser):
        def handle_starttag(self, tag, attrs):
            nonlocal inside
            if tag in {"meta", "link", "br", "img", "input", "path", "circle"}:
                return
            stack.append(dict(attrs).get("id"))
            if dict(attrs).get("id") == child_id and parent_id in stack[:-1]:
                inside = True

        def handle_endtag(self, tag):
            if tag not in {"meta", "link", "br", "img", "input", "path", "circle"} and stack:
                stack.pop()

    Walk().feed(html)
    return inside


def test_the_disruption_summary_is_one_disclosure_under_the_hero():
    elements = _page().elements
    ids = {attrs.get("id"): (tag, attrs) for tag, attrs in elements}
    assert {"disruptions", "disruptions-heading", "disruptions-status", "disruptions-body"} <= set(ids)
    assert ids["disruptions-details"][0] == "details"
    # The line is the <details>' own summary; "Coming up this week" folds inside it.
    assert _inside("disruptions-details", "disruptions-summary")
    assert ids["disruptions-coming"][0] == "details" and _inside("disruptions-details", "disruptions-coming")
    assert _inside("disruptions-details", "disruptions-now")
    # The old panels are gone: rail messages join the summary.
    assert "messages" not in ids and "message-list" not in ids


def test_departures_come_straight_after_the_hero_and_summary():
    ids = [attrs.get("id") for _, attrs in _page().elements]
    order = ["leave", "disruptions", "trains", "buses", "area", "weather"]
    assert [ids.index(i) for i in order] == sorted(ids.index(i) for i in order)


# The summary's markup as index.html has it, on a fake page.
DISRUPTION_PAGE = """
import { h } from "./dom.js";
import { renderDisruptions, markBusRows } from "./disruptions.js";
document.body.append(
  h("section", { id: "disruptions" },
    h("p", { id: "disruptions-none" }, "No disruption on your journeys"),
    h("details", { id: "disruptions-details" },
      h("summary", {}, h("span", { id: "disruptions-glyph" }), " ", h("span", { id: "disruptions-summary" })),
      h("div", { id: "disruptions-body" },
        h("div", { id: "disruptions-now-part" }, h("h3", {}, "In force now"), h("ul", { id: "disruptions-now" })),
        h("details", { id: "disruptions-coming" },
          h("summary", {}, "Coming up this week (", h("span", { id: "disruptions-coming-count" }), ")"),
          h("ul", { id: "disruptions-later" })))),
    h("p", { id: "disruptions-status" })));
const $ = (id) => document.getElementById(id);
const words = (el) => spoken(el).replace(/\\s+/g, " ").trim();
const ids = (el) => elements(el).filter((li) => li.nodeName === "LI").map((li) => li.id || words(li.childNodes[0]));
// What the summary shows, or null when the whole section is hidden.
const summary = () => ($("disruptions").hidden ? null : {
  line: $("disruptions-details").hidden ? words($("disruptions-none")) : words($("disruptions-summary")),
  shown: $("disruptions-details").hidden ? null : $("disruptions-summary").childNodes[0].textContent,
  tone: ["late", "bad", "quiet"].filter((c) => $("disruptions-details").classList.contains(c)),
  now: $("disruptions-now-part").hidden ? [] : ids($("disruptions-now")),
  later: $("disruptions-coming").hidden ? [] : ids($("disruptions-later")),
});
const item = (id, relevance, extra = {}) => ({
  id, mode: "bus", title: `Notice ${id.slice(0, 1)}`, summary: "", reason: "Roadworks", planned: true, lines: [],
  stops: [], places: ["Station Road"], severity: "normal", relevance, link: null,
  periods: [{ from_at: "2026-01-01T00:00:00+00:00", to_at: null }], ...extra,
});
const at = (snapshot) => ({ generated_at: "2026-10-10T07:00:00+01:00", ...snapshot });
"""


@needs_node
def test_disruptions_are_listed_most_relevant_first():
    found = run_js(DISRUPTION_PAGE + """
        const from = (iso) => ({ periods: [{ from_at: iso, to_at: null }] });
        renderDisruptions(at({ disruptions: { status: {}, items: [
          item("aaaaaaaaaaaaaaaa", "line", from("2026-01-01T00:00:00+00:00")),
          item("bbbbbbbbbbbbbbbb", "nearby", from("2026-02-01T00:00:00+00:00")),
          item("cccccccccccccccc", "your_stop", from("2026-03-01T00:00:00+00:00")),
          item("dddddddddddddddd", "line", from("2025-12-01T00:00:00+00:00")),
        ] } }));
        console.log(JSON.stringify(elements(document.body).filter((el) => el.nodeName === "LI").map((el) => el.id)));
    """)
    assert found == ["disruption-cccccccccccccccc", "disruption-bbbbbbbbbbbbbbbb",
                     "disruption-dddddddddddddddd", "disruption-aaaaaaaaaaaaaaaa"]


@needs_node
def test_the_summary_leads_with_what_is_in_force_on_your_journeys():
    found = run_js(DISRUPTION_PAGE + """
        import { readFileSync } from "node:fs";
        import { observeSnapshot } from "./time.js";
        const snapshot = JSON.parse(readFileSync(%r, "utf-8"));
        observeSnapshot(snapshot.generated_at);
        renderDisruptions(snapshot);
        console.log(JSON.stringify(summary()));
    """ % str(FIXTURES / "dashboard_snapshot.json"))
    # The stop closure at Henry Street A, by its cause and our stop's name,
    # then the rail message, the roadworks next week and the engineering works.
    assert found["shown"] == "Maintenance work at Henry Street A (your stop) until 18:00 today · 3 more this week"
    assert found["line"] == "Maintenance work at Henry Street A (your stop) until 18:00 today. 3 more this week."
    assert found["tone"] == ["late"]
    assert found["now"] == [
        "Train: Disruption between Hadfield and Glossop until 10:00. Some trains may be cancelled or delayed.",
        "disruption-372c555cca5388f0",
    ]
    assert found["later"] == ["disruption-424e0a2ce2d843be", "disruption-55ce209470d0eb6b"]


@needs_node
def test_the_summary_is_quiet_with_nothing_on_your_journeys():
    found = run_js(DISRUPTION_PAGE + """
        const shown = [];
        // On your line, in force: listed, but not on your journeys.
        renderDisruptions(at({ disruptions: { status: {}, items: [item("aaaaaaaaaaaaaaaa", "line")] } }));
        shown.push(summary());
        // At your stop, but only next week: coming up, folded away.
        renderDisruptions(at({ disruptions: { status: {}, items: [item("bbbbbbbbbbbbbbbb", "your_stop", {
          periods: [{ from_at: "2099-01-01T00:00:00+00:00", to_at: null }] })] } }));
        shown.push(summary());
        // Nothing at all: one quiet line, nothing to open.
        renderDisruptions(at({ disruptions: { status: {}, items: [] } }));
        shown.push(summary());
        // No disruption data and no rail messages: nothing.
        renderDisruptions(at({ disruptions: null, trains: { messages: [] } }));
        shown.push(summary());
        console.log(JSON.stringify(shown));
    """)
    line, coming, empty, none = found
    assert line["line"] == "No disruption on your journeys. 1 notice this week."
    assert line["tone"] == ["quiet"] and line["now"] == ["disruption-aaaaaaaaaaaaaaaa"]
    assert coming["line"] == "No disruption on your journeys. 1 notice this week."
    assert coming["now"] == [] and coming["later"] == ["disruption-bbbbbbbbbbbbbbbb"]
    assert empty["line"] == "No disruption on your journeys" and empty["shown"] is None
    assert none is None


@needs_node
def test_rail_messages_join_the_summary_and_severe_is_red():
    found = run_js(DISRUPTION_PAGE + """
        const message = (text, severity) => ({ text, category: "train", severity, kind: "service" });
        const shown = [];
        // A rail message alone, with no disruption feed, still shows.
        renderDisruptions(at({ disruptions: null, trains: { messages: [message("Lifts out of use at Dinting.", "minor")] } }));
        shown.push(summary());
        // Severe comes first and turns the line red.
        renderDisruptions(at({
          disruptions: { status: {}, items: [item("aaaaaaaaaaaaaaaa", "nearby")] },
          trains: { messages: [message("No trains between Glossop and Manchester.", "severe")] },
        }));
        shown.push(summary());
        console.log(JSON.stringify(shown));
    """)
    alone, severe = found
    assert alone["line"] == "Lifts out of use at Dinting" and alone["tone"] == ["late"]
    assert severe["shown"] == "No trains between Glossop and Manchester · 1 more this week"
    assert severe["tone"] == ["bad"]


@needs_node
def test_feed_words_never_reach_the_lookup_tables_inherited_keys():
    # "constructor", "toString" and "__proto__" are keys every object inherits:
    # a feed that sends one must get the same as any other unknown word.
    found = run_js(DISRUPTION_PAGE + """
        import { statusKey } from "./board.js";
        const odd = ["constructor", "toString", "__proto__", "hasOwnProperty"];
        renderDisruptions(at({
          trains: { messages: [{ text: "Trains may be delayed.", kind: "service", severity: "constructor" }] },
          disruptions: { status: {}, items: [
            item("aaaaaaaaaaaaaaaa", "constructor", { severity: "toString" }),
            item("bbbbbbbbbbbbbbbb", "your_stop", { mode: "constructor" }),
            item("cccccccccccccccc", "line", { severity: "__proto__" }),
          ] },
        }));
        console.log(JSON.stringify({
          keys: odd.map(statusKey),
          now: summary().now,
          badges: byClass($("disruptions-now"), "badge-text").map((el) => el.textContent),
          modes: byClass($("disruptions-now"), "dis-mode").map((el) => el.textContent),
        }));
    """)
    assert found["keys"] == ["unknown"] * 4
    # The item with a mode the page doesn't know is left out; the others are
    # treated as having no known relevance or severity.
    assert found["now"] == ["Train: Trains may be delayed.", "disruption-aaaaaaaaaaaaaaaa", "disruption-cccccccccccccccc"]
    assert found["badges"] == ["Disruption"] * 3
    assert found["modes"] == ["Train:", "Bus:", "Bus:"]


@needs_node
def test_a_long_summary_shows_two_lines_until_more():
    found = run_js(DISRUPTION_PAGE + """
        const long = "Due to roadworks on Station Road, service 237 will divert via Woolley Bridge in both directions "
          + "until further notice.";
        const snapshot = at({ disruptions: { status: {}, items: [
          item("aaaaaaaaaaaaaaaa", "your_stop", { summary: long }), item("bbbbbbbbbbbbbbbb", "line", { summary: "Short." }),
        ] } });
        renderDisruptions(snapshot);
        const state = () => elements($("disruptions-now")).filter((el) => el.nodeName === "LI").map((li) => [
          byClass(li, "dis-summary")[0].getAttribute("class"),
          byClass(li, "dis-more").map((b) => [b.getAttribute("aria-expanded"), b.textContent]),
        ]);
        const before = state();
        const button = byClass($("disruptions-now"), "dis-more")[0];
        button.listeners.find(([type]) => type === "click")[1]({ currentTarget: button });
        const opened = state();
        renderDisruptions(snapshot); // a new snapshot keeps it open
        console.log(JSON.stringify([before, opened, state()]));
    """)
    before, opened, again = found
    assert before == [["dis-summary clamp", [["false", "More"]]], ["dis-summary", []]]
    assert opened[0] == ["dis-summary", [["true", "Less"]]]
    assert again == opened


@needs_node
def test_a_disruption_link_keeps_the_focus_across_snapshots():
    found = run_js(DISRUPTION_PAGE + """
        import { focusKey, refocus } from "./dom.js";
        globalThis.CSS = { escape: (text) => text };
        const snapshot = at({ disruptions: { status: {}, items: [
          item("aaaaaaaaaaaaaaaa", "your_stop", { link: "https://www.tfgm.com/travel-updates/aaa" }),
        ] } });
        renderDisruptions(snapshot);
        const link = () => elements($("disruptions-now")).find((el) => el.nodeName === "A");
        link().focus();
        const key = focusKey();
        renderDisruptions(snapshot);
        const fresh = link();
        refocus(key);
        console.log(JSON.stringify([key, document.activeElement === fresh]));
    """)
    assert found == ["dis-link:aaaaaaaaaaaaaaaa", True]


def _area_map(area, steps):
    return run_js("""
        import { register } from "node:module";
        // Leaflet itself needs a real browser: a stand-in that keeps what the page asks of it.
        register("data:text/javascript," + encodeURIComponent(`
          export async function resolve(spec, context, next) {
            if (!spec.includes("leaflet-src.esm.js")) return next(spec, context);
            const names = ["map", "tileLayer", "layerGroup", "polyline", "circleMarker", "marker", "divIcon"];
            const body = names.map((n) => "export const " + n + " = (...a) => globalThis.FAKE_L." + n + "(...a);").join("");
            return { url: "data:text/javascript," + encodeURIComponent(body), shortCircuit: true };
          }`));
        const { h } = await import("./dom.js");
        const markers = [];
        const chain = (extra = {}) => { const o = { addTo: () => o, bindTooltip: () => o, ...extra }; return o; };
        globalThis.FAKE_L = {
          map: () => ({ invalidateSize() {}, fitBounds() {}, setView() {}, getZoom: () => 14 }),
          tileLayer: () => chain(), layerGroup: () => chain({ clearLayers() {} }), polyline: () => chain(),
          circleMarker: () => chain(), divIcon: () => ({}),
          marker: (at) => {
            const m = chain({ open: false, bindPopup: () => m, getLatLng: () => at,
                              openPopup() { m.open = true; return m; }, isPopupOpen: () => m.open });
            markers.push(m);
            return m;
          },
        };
        globalThis.CSS = { escape: (text) => text };
        globalThis.matchMedia = () => ({ matches: true });
        let response = (AREA);
        globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => response,
          headers: { get: (name) => (name === "Content-Type" ? "application/json" : null) } });
        document.head = document.createElement("head");
        document.head.append = (link) => { for (const [type, fn] of link.listeners) if (type === "load") fn(); };
        const dialog = h("dialog", { id: "area-dialog" },
          h("h2", { "data-dialog-title": "" }), h("button", { "data-close": "" }), h("p", { id: "area-status" }),
          h("div", { id: "area-map" }), h("p", { id: "area-dialog-summary" }), h("ul", { id: "area-vehicles" }),
          h("ul", { id: "area-stops" }));
        dialog.showModal = () => { dialog.open = true; };
        const scrolled = [];
        dialog.childNodes.find((el) => el.id === "area-map").scrollIntoView = (options) => scrolled.push(options);
        document.body.append(dialog, h("p", { id: "osm-credit" }), h("button", { id: "area-zoom-in" }),
          h("button", { id: "area-zoom-out" }), h("button", { id: "area-fit" }),
          h("section", { id: "area" }, h("div", { id: "line-part" }), h("p", { id: "line-summary" }),
            h("ul", { id: "line-diagram" }), h("div", { id: "line-track" }),
            h("div", { id: "line-rail" }), h("ul", { id: "line-train-list" }), h("ul", { id: "timetable-changes" }),
            h("div", { id: "area-buses" }, h("p", { id: "area-summary" }),
              h("button", { id: "area-open", "data-focus-key": "area-open" }))));
        const { setUpArea, renderArea, tickArea } = await import("./area.js");
        setUpArea();
        const opener = document.getElementById("area-open");
        await opener.listeners.find(([type]) => type === "click")[1]({ currentTarget: opener });
        const buttons = () => document.getElementById("area-vehicles").querySelectorAll("button");
    """.replace("(AREA)", f"({area})") + steps)


@needs_node
def test_train_only_map_moves_an_open_marker_and_drops_old_reports():
    found = _area_map("""{ trains: [
        { headcode: "2G43", station: "Glossop", destination: "Manchester Piccadilly",
          lat: 53.44, lon: -1.95, timestamp: Date.now() / 1000 - 5 },
        { headcode: "1A10", lat: 53, lon: -2, timestamp: Date.now() / 1000 - 305 },
    ] }""", """
        const snapshot = { trains: { rows: [], station: "Glossop" }, train_map: true };
        await renderArea(snapshot);
        const list = document.getElementById("area-vehicles");
        const first = spoken(list);
        const count = buttons().length;
        buttons()[0].listeners.find(([type]) => type === "click")[1]({});
        response.trains[0].station = "Dinting";
        response.trains[0].lon = -1.97;
        const start = Date.now();
        Date.now = () => start + 11000;
        await tickArea();
        const moved = markers.at(-1);
        const second = spoken(list);
        Date.now = () => start + 301000;
        await tickArea();
        console.log(JSON.stringify({ count, first, second, open: moved.open, position: moved.getLatLng(),
          hidden: document.getElementById("area-buses").hidden, left: buttons().length }));
    """)
    assert found["count"] == 1 and not found["hidden"]
    assert "2G43" in found["first"] and "Glossop" in found["first"] and "1A10" not in found["first"]
    assert found["open"] and found["position"] == [53.44, -1.97]
    assert "Dinting" in found["second"] and found["left"] == 0


@needs_node
def test_the_area_map_keeps_the_focus_and_the_open_popup_across_snapshots():
    # WCAG 2.4.3: each snapshot redraws the open area map's list and markers;
    # the focused "Show on map" button and the bus's open popup must survive it.
    area = json.dumps(_fixture("dashboard_area.json"))
    found = _area_map(area, """
        const second = buttons()[1];
        second.focus();
        second.listeners.find(([type]) => type === "click")[1]({});
        const jumped = scrolled.splice(0);
        globalThis.matchMedia = () => ({ matches: false });
        second.listeners.find(([type]) => type === "click")[1]({});
        const before = markers.length;
        await renderArea({ generated_at: "2026-10-09T10:15:00+01:00", buses: { rows: [] } });
        const fresh = buttons()[1];
        console.log(JSON.stringify({
          count: buttons().length, redrawn: fresh !== second, focused: document.activeElement === fresh,
          popups: markers.slice(before).map((m) => m.open), jumped, glided: scrolled,
        }));
    """)
    assert found["count"] > 1 and found["redrawn"] is True
    assert found["focused"] is True
    assert found["popups"] == [i == 1 for i in range(found["count"])]
    # On a phone the list is below the map: "Show on map" scrolls it into view
    # first (WCAG 2.4.3 gives no other sign), smoothly unless less motion is asked for.
    assert found["jumped"] == [{"block": "nearest", "behavior": "auto"}]
    assert found["glided"] == [{"block": "nearest", "behavior": "smooth"}]


# A bus's sheet on the fake page, with a stand-in for Leaflet that counts the
# maps made and fitted, and a server that is busy while `busy` is true. `steps`
# opens buses and sends snapshots; returns what it prints.
def _bus_map(steps):
    bus = json.dumps(_fixture("dashboard_bus.json"))
    return run_js("""
        import { register } from "node:module";
        register("data:text/javascript," + encodeURIComponent(`
          export async function resolve(spec, context, next) {
            if (!spec.includes("leaflet-src.esm.js")) return next(spec, context);
            const names = ["map", "tileLayer", "layerGroup", "polyline", "circleMarker", "marker", "divIcon"];
            const body = names.map((n) => "export const " + n + " = (...a) => globalThis.FAKE_L." + n + "(...a);").join("");
            return { url: "data:text/javascript," + encodeURIComponent(body), shortCircuit: true };
          }`));
        const { h } = await import("./dom.js");
        let maps = 0;
        let fits = 0;
        const chain = (extra = {}) => { const o = { addTo: () => o, bindTooltip: () => o, bindPopup: () => o, ...extra }; return o; };
        globalThis.FAKE_L = {
          map: () => { maps++; return { invalidateSize() {}, fitBounds() { fits++; }, setView() {}, getZoom: () => 14 }; },
          tileLayer: () => chain(), layerGroup: () => chain({ clearLayers() {} }), polyline: () => chain(),
          circleMarker: () => chain(), marker: () => chain(), divIcon: () => ({}),
        };
        globalThis.matchMedia = () => ({ matches: true });
        let busy = false;
        globalThis.fetch = async () => (busy
          ? { ok: false, status: 503, json: async () => ({}), headers: { get: () => null } }
          : { ok: true, status: 200, json: async () => (BUS),
              headers: { get: (name) => (name === "Content-Type" ? "application/json" : null) } });
        document.head = document.createElement("head");
        document.head.append = (link) => { for (const [type, fn] of link.listeners) if (type === "load") fn(); };
        document.body.append(h("p", { id: "map-status" }), h("p", { id: "map-where" }), h("ol", { id: "map-stops" }),
          h("button", { id: "map-centre" }), h("p", { id: "osm-credit" }), h("div", { id: "map" }));
        const { showBus, refreshMap, closeMap } = await import("./map.js");
        const { loadLeaflet } = await import("./basemap.js");
        const seen = () => ({ maps, fits, status: document.getElementById("map-status").textContent,
                              stops: document.getElementById("map-stops").childNodes.length });
    """.replace("(BUS)", f"({bus})") + steps)


@needs_node
def test_a_bus_map_that_failed_to_load_is_drawn_and_fitted_with_a_later_snapshot():
    # The bus's details failed on opening (the server busy), but Leaflet loaded:
    # the next snapshot draws the map, as it did before basemap.js, and fits it
    # to the bus and its stops (a Leaflet map never fitted has no view and stays
    # grey). The snapshot after that leaves the view alone.
    found = _bus_map("""
        busy = true;
        await showBus("aff4f89451678d07");
        await loadLeaflet();  // Join the load still running after the bus request failed.
        const failed = seen();
        busy = false;
        await refreshMap();
        const drawn = seen();
        await refreshMap();
        console.log(JSON.stringify({ failed, drawn, again: seen() }));
    """)
    assert found["failed"]["maps"] == 0 and "couldn't be loaded" in found["failed"]["status"]
    drawn = found["drawn"]
    assert drawn["maps"] == 1 and drawn["fits"] == 1 and drawn["status"] == "" and drawn["stops"] > 0
    assert found["again"]["fits"] == 1


@needs_node
def test_a_second_bus_map_that_failed_to_load_is_fitted_to_that_bus():
    # Bus A's map opens and is fitted; its sheet closes; bus B's fails to load.
    # The snapshot that draws B fits the map to B, not leaving A's view.
    found = _bus_map("""
        await showBus("aaaaaaaaaaaaaaaa");
        const first = seen();
        closeMap();
        busy = true;
        await showBus("bbbbbbbbbbbbbbbb");
        busy = false;
        await refreshMap();
        const drawn = seen();
        await refreshMap();
        console.log(JSON.stringify({ first, drawn, again: seen() }));
    """)
    assert found["first"]["maps"] == 1 and found["first"]["fits"] == 1
    assert found["drawn"]["maps"] == 1 and found["drawn"]["fits"] == 2 and found["drawn"]["status"] == ""
    assert found["again"]["fits"] == 2


@needs_node
def test_the_line_across_the_page_marks_each_train_and_lists_it_in_words():
    # Across a wide section the stations' own train lists are hidden: each placed
    # train is a marker on the rail (drawing only) and a line in the list under
    # it, in line order, its arrow pointing along the row the way it is going.
    snapshot = _fixture("dashboard_snapshot.json")
    rows = snapshot["trains"]["rows"]
    back = {**rows[2], "id": "back", "scheduled": "08:30", "destination": "Hadfield",
            "position": {"where": "Left Gorton 08:25, on time",
                         "strip": {"stops": ["Ashburys", "Gorton", "Guide Bridge"], "yours": 1, "train_at": 1.5}}}
    snapshot["trains"]["rows"] = [*rows, back]
    found = run_js("""
        const { h } = await import("./dom.js");
        document.body.append(h("div", { id: "line-part" }), h("p", { id: "line-summary" }),
          h("div", { id: "line-track" }, h("ol", { id: "line-diagram" }), h("div", { id: "line-rail", "aria-hidden": "true" })),
          h("ul", { id: "line-train-list" }));
        const { renderLine } = await import("./area.js");
        renderLine(SNAPSHOT);
        const $ = (id) => document.getElementById(id);
        const stations = byClass($("line-diagram"), "line-station").map(spoken);
        const prop = (el, name) => el.style.getPropertyValue(name);
        const arrows = (el) => byClass(el, "glyph").map((g) => g.childNodes[0]?.getAttribute("class") || "");
        console.log(JSON.stringify({
          stations: stations.length, first: stations[0], last: stations.at(-1),
          track: ["--stations", "--longest", "--last", "--deepest"].map((n) => prop($("line-track"), n)),
          markers: byClass($("line-rail"), "line-marker").map((m) => [spoken(m), prop(m, "--at"), prop(m, "--stack")]),
          list: [...$("line-train-list").childNodes].map(spoken),
          arrows: arrows($("line-train-list")),
          railHidden: $("line-rail").getAttribute("aria-hidden"),
        }));
    """.replace("SNAPSHOT", json.dumps(snapshot)))
    assert found["first"] == "Manchester Piccadilly" and found["last"] == "Hadfield"
    n = found["stations"]
    # The longest label is "Manchester Piccadilly" or Glossop with its "(this station)".
    assert found["track"] == [str(n), str(len("Glossop (this station)")), str(len("Hadfield")), "0"]
    assert found["markers"] == [["08:30", "2.5", "0"], ["08:12", str(n - 1.5), "0"]]
    assert found["list"] == [" 08:30 to Hadfield: Left Gorton 08:25, on time",
                             " 08:12 to Manchester Piccadilly: Left Hadfield 08:04, on time"]
    assert [("right" in a, "left" in a) for a in found["arrows"]] == [(True, False), (False, True)]
    assert found["railHidden"] == "true"


@needs_node
def test_a_row_link_opens_the_summary_at_its_item():
    found = run_js(_boards() + DISRUPTION_PAGE.replace('import { h } from "./dom.js";\n', "") + """
        renderDisruptions(snapshot);
        const rowsById = new Map(snapshot.buses.rows.map((row) => [row.id, { row, mode: "bus" }]));
        markBusRows(snapshot, rowsById);
        const link = byClass(board("buses-board"), "dis-mark")[0];
        let prevented = false;
        link.listeners.find(([type]) => type === "click")[1]({ currentTarget: link, preventDefault: () => { prevented = true; } });
        console.log(JSON.stringify([link.getAttribute("href"), $("disruptions-details").open === true,
                                    document.activeElement.id, prevented]));
    """)
    assert found == ["#disruption-372c555cca5388f0", True, "disruption-372c555cca5388f0", True]


@needs_node
def test_a_row_link_keeps_the_focus_across_a_redraw():
    # WCAG 2.4.3: the boards are drawn again with each snapshot (main.js redrawBoards);
    # a focused "Disruption" link on a bus row must still have the focus after.
    found = run_js(_boards() + DISRUPTION_PAGE.replace('import { h } from "./dom.js";\n', "") + """
        import { focusKey, refocus } from "./dom.js";
        globalThis.CSS = { escape: (text) => text };
        renderDisruptions(snapshot);
        const rowsById = new Map(snapshot.buses.rows.map((row) => [row.id, { row, mode: "bus" }]));
        const link = () => byClass(board("buses-board"), "dis-mark")[0];
        markBusRows(snapshot, rowsById);
        link().focus();
        const key = focusKey();
        renderBuses(snapshot, alerts);
        markBusRows(snapshot, rowsById);
        const fresh = link();
        refocus(key);
        const row = fresh.parentNode.parentNode.dataset.id;
        console.log(JSON.stringify([key === `dis-mark:${row}`, document.activeElement === fresh]));
    """)
    assert found == [True, True]


# Run the announcements due now without sleeping or advancing to later reminders.
ANNOUNCEMENT_TIMERS = """
import { mock } from "node:test";
mock.timers.enable({ apis: ["setTimeout"] });
const runDue = () => mock.timers.tick(0);
"""


@needs_node
def test_new_disruption_on_your_journeys_is_announced_once():
    found = run_js(ANNOUNCEMENT_TIMERS + """
        import { noteSnapshot } from "./live.js";
        const live = document.createElement("div");
        live.setAttribute("id", "live");
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const item = (id, relevance) => ({
          id, mode: "bus", title: id, summary: "", reason: "Roadworks", planned: true, lines: [], stops: [],
          places: [`Road ${id.slice(0, 1)}`], severity: "normal", relevance, link: null,
          periods: [{ from_at: "2026-01-01T00:00:00+00:00", to_at: null }],
        });
        const snapshot = (...items) => ({ generated_at: "2026-10-10T07:00:00+01:00", disruptions: { status: {}, items } });
        // What is in force when the page opens, and on your line only, is never spoken.
        noteSnapshot(snapshot(item("aaaaaaaaaaaaaaaa", "your_stop")), new Map());
        noteSnapshot(snapshot(item("aaaaaaaaaaaaaaaa", "your_stop"), item("bbbbbbbbbbbbbbbb", "line")), new Map());
        runDue();
        const quiet = live.textContent;
        const both = snapshot(item("aaaaaaaaaaaaaaaa", "your_stop"), item("cccccccccccccccc", "nearby"));
        noteSnapshot(both, new Map());
        runDue();
        const spokenOnce = live.textContent;
        // The same again, snapshot after snapshot: nothing more is queued.
        let queued = 0;
        globalThis.setTimeout = () => { queued += 1; return 1; };
        noteSnapshot(both, new Map());
        noteSnapshot(both, new Map());
        console.log(JSON.stringify([quiet, spokenOnce, queued]));
    """)
    assert found == ["", "New disruption: Roadworks at Road c (nearby).", 0]


# --- Station messages: disruption, or station information ---


def test_station_information_has_its_own_quiet_place_in_the_trains_section():
    elements = _page().elements
    ids = [attrs.get("id") for _, attrs in elements]
    assert ids.index("trains") < ids.index("station-info") < ids.index("buses")
    info = next(attrs for _, attrs in elements if attrs.get("id") == "station-info")
    assert "hidden" in info


@needs_node
def test_a_closed_ticket_office_is_station_information_not_disruption():
    found = run_js(DISRUPTION_PAGE + """
        import { renderMessages } from "./board.js";
        document.body.append(h("div", { id: "station-info" }));
        const shown = (trains) => {
          renderMessages(trains);
          renderDisruptions({ trains });
          return {
            disruption: summary() ? summary().now : [],
            info: $("station-info").hidden ? [] : $("station-info").childNodes.map((p) => spoken(p)),
            icons: byClass($("station-info"), "icon-info").length,
          };
        };
        const both = shown({ messages: [
          { text: "Trains may be delayed between Dinting and Guide Bridge.", category: "train", severity: "minor",
            kind: "service" },
          { text: "The ticket office is currently closed at this station.", category: null, severity: null,
            kind: "station" },
        ] });
        const stationOnly = shown({ messages: [{ text: "The ticket office is currently closed at this station.", kind: "station" }] });
        // An older server's plain strings are disruption, as they always were.
        const old = shown({ messages: ["Lifts out of use.", 7, { kind: "station" }] });
        console.log(JSON.stringify([both, stationOnly, old]));
    """)
    both, station_only, old = found
    assert both == {
        "disruption": ["Train: Trains may be delayed between Dinting and Guide Bridge."],
        "info": ["Station information: The ticket office is currently closed at this station."],
        "icons": 1,
    }
    # With only a station notice, there is no disruption to show.
    assert station_only["disruption"] == [] and len(station_only["info"]) == 1
    assert old == {"disruption": ["Train: Lifts out of use."], "info": [], "icons": 0}


@needs_node
def test_station_information_is_never_announced():
    found = run_js(ANNOUNCEMENT_TIMERS + """
        import { noteSnapshot } from "./live.js";
        const live = document.createElement("div");
        live.setAttribute("id", "live");
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const snapshot = (messages) => ({ trains: { messages } });
        noteSnapshot(snapshot([]), new Map());
        noteSnapshot(snapshot([
          { text: "The ticket office is currently closed at this station.", category: null, severity: null,
            kind: "station" },
        ]), new Map());
        runDue();
        const quiet = live.textContent;
        noteSnapshot(snapshot([
          { text: "The ticket office is currently closed at this station.", kind: "station" },
          { text: "Trains may be cancelled between Glossop and Hadfield.", category: "train", severity: "major",
            kind: "service" },
        ]), new Map());
        runDue();
        console.log(JSON.stringify([quiet, live.textContent]));
    """)
    assert found == ["", "New disruption: Trains may be cancelled between Glossop and Hadfield."]


# --- The header and the page's layout ---


@needs_node
def test_the_heading_is_the_place_never_cut():
    cases = [
        ["Glossop > Manchester Picc", "Glossop"],  # the trains' caption says where to
        ["Glossop>Hadfield", "Glossop"],
        ["Departures", "Glossop"],  # the default title gives way to the station
        ["", "Glossop"],
        ["Departures", ""],
        ["Our house", "Glossop"],
        ["Old Glossop, Shepley Street and the long way round to Manchester", "Glossop"],
    ]
    found = run_js(f"""
        import {{ placeName }} from "./header.js";
        console.log(JSON.stringify({json.dumps(cases)}.map(([title, station]) => placeName(title, station))));
    """)
    assert found == ["Glossop", "Glossop", "Glossop", "Glossop", "Departures", "Our house",
                     "Old Glossop, Shepley Street and the long way round to Manchester"]


@needs_node
def test_the_status_pill_follows_the_trains_and_buses_only():
    # The weather and the disruption checks say their problems in their own
    # sections: one optional feed failing all day mustn't make the page look stale.
    found = run_js("""
        import { pill } from "./header.js";
        const ok = (last) => ({ last_success: last, stale: false, error: null, note: null });
        const at = (hm) => `2026-10-10T${hm}:00+01:00`;
        const snapshot = (parts) => ({
          trains: { status: ok(at("07:01")) }, buses: { status: ok(at("07:01")) }, weather: { status: ok(at("06:49")) },
          disruptions: { status: { bus: ok(at("07:00")), train: null } }, ...parts,
        });
        const t = Date.parse(at("07:05"));
        console.log(JSON.stringify([
          pill("live", snapshot({}), t, t),
          // Buses stale since 06:40, trains failing since 06:50: the older one.
          pill("live", snapshot({ buses: { status: { ...ok(at("06:40")), stale: true } },
                                 trains: { status: { ...ok(at("06:50")), error: "timed out" } } }), t, t),
          pill("live", snapshot({ trains: { status: { ...ok(null), error: "no key" } } }), t, t),
          // The weather failing and the disruption checks stale: still live.
          pill("live", snapshot({ weather: { status: { ...ok(null), error: "timed out" } },
                                 disruptions: { status: { bus: { ...ok(at("06:30")), stale: true },
                                                          train: { ...ok(null), error: "no key" } } } }), t, t),
          pill("polling", snapshot({ weather: { status: { ...ok(at("06:00")), stale: true } } }), 0, t),
          // Polling says no age: a failed poll goes offline, so it is never more than 30 s.
          pill("polling", snapshot({}), t - 12000, t),
          // Losing the server comes first, with how long ago it last answered.
          pill("reconnecting", snapshot({ buses: { status: { ...ok(at("06:40")), stale: true } } }), t - 120000, t),
          pill("connecting", null, 0, t),
        ]));
    """)
    assert found == [
        ["live", "circle", "Live"],
        ["stale", "triangle-alert", "Not updated since 06:40"],
        ["stale", "triangle-alert", "Not updated yet"],
        ["live", "circle", "Live"],
        ["polling", "refresh-cw", "Updating every 30 s"],
        ["polling", "refresh-cw", "Updating every 30 s"],
        ["reconnecting", "circle-dashed", "Reconnecting…, last update 2 min ago"],
        ["connecting", "circle-dashed", "Connecting…"],
    ]


@needs_node
def test_the_status_pill_s_changes_are_announced_once_each():
    # WCAG 4.1.3: the pill changes without focus moving, so each new state is
    # said through the live region; its words ticking on ("2 min ago") are not.
    found = run_js("""
        import { noteConnection } from "./header.js";
        const live = document.createElement("div");
        live.setAttribute("id", "live");
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const timers = [];
        globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
        const said = [];
        const step = (state, words) => {
          noteConnection(state, words);
          while (timers.length) timers.shift()();
          said.push(live.textContent);
          live.textContent = "";
        };
        step("connecting", "Connecting…");
        step("live", "Live");
        step("stale", "Not updated since 06:40");
        step("stale", "Not updated since 06:45");
        step("live", "Live");
        step("reconnecting", "Reconnecting…, last update 1 min ago");
        step("reconnecting", "Reconnecting…, last update 2 min ago");
        step("offline", "Offline, last update 3 min ago");
        step("polling", "Updating every 30 s");
        console.log(JSON.stringify(said));
    """)
    assert found == ["", "", "Not updated since 06:40.", "", "Live again.",
                     "Reconnecting, last update 1 min ago.", "", "Offline, last update 3 min ago.",
                     "Updating every 30 s."]


def test_the_page_announces_the_status_pill_s_changes():
    main = (STATIC / "main.js").read_text(encoding="utf-8")
    assert "noteConnection(state, words)" in main


@needs_node
def test_a_section_has_its_own_status_line_only_when_it_is_behind():
    found = run_js(_boards() + """
        import { renderWeather } from "./weather.js";
        document.body.append(h("section", { id: "weather" }, h("p", { id: "weather-status" }), h("div", { id: "weather-now" }),
          h("p", { id: "weather-rain" }), h("div", { id: "weather-hours" })));
        const line = (id) => { const el = document.getElementById(id); return el.hidden ? null : said(el); };
        renderWeather(snapshot);
        const fresh = ["trains-status", "buses-status", "weather-status"].map(line);
        const behind = structuredClone(snapshot);
        behind.buses.status = { ...behind.buses.status, stale: true };
        behind.weather.status = { ...behind.weather.status, error: "timed out" };
        behind.trains.status = { ...behind.trains.status, note: "Showing trains to Manchester only." };
        renderTrains(behind, alerts);
        renderBuses(behind, alerts);
        renderWeather(behind);
        console.log(JSON.stringify([fresh, ["trains-status", "buses-status", "weather-status"].map(line)]));
    """)
    fresh, behind = found
    # All current: the header's pill says so for every section.
    assert fresh == [None, None, None]
    assert behind == ["Showing trains to Manchester only.", "Not updated since 07:01.",
                      "Problem: timed out. Showing the forecast from 06:49."]


@needs_node
def test_the_last_buses_show_under_the_buses_when_the_server_says():
    found = run_js(_boards() + """
        const list = document.getElementById("last-buses");
        const morning = [list.hidden, list.childNodes.length];
        const evening = structuredClone(snapshot);
        const [buxton, hyde] = evening.buses.last_buses;
        buxton.show = true; buxton.remaining = 0;
        hyde.show = true; hyde.remaining = 9;
        renderBuses(evening, alerts);
        console.log(JSON.stringify({
          morning,
          hidden: list.hidden,
          items: list.childNodes.map((li) => [said(li), li.getAttribute("class")]),
          icons: list.childNodes.map((li) => byClass(li, "glyph")[0].getAttribute("aria-hidden")),
        }));
    """)
    assert found["morning"] == [True, 0]
    assert found["hidden"] is False
    # In the order sent (soonest first); the gone one says so in words.
    assert found["items"] == [
        ["Last 61 to Buxton Market Place 18:50, gone", "gone"],
        ["Last 341 to Hyde Bus Station 23:09", None],
    ]
    assert found["icons"] == ["true", "true"]


@needs_node
def test_a_bus_sheet_says_when_the_last_bus_of_its_line_goes():
    found = run_js("""
        import { lastBusFact } from "./sheet.js";
        const buses = [
          { line: "341", destination: "Hyde", stop: "A", scheduled: "23:05", scheduled_at: "2026-10-10T23:05:00+01:00", remaining: 4 },
          { line: "237", destination: "Ashton", stop: "B", scheduled: "23:35", scheduled_at: "2026-10-10T23:35:00+01:00", remaining: 2 },
          { line: "6", destination: "Hadfield", stop: "A", scheduled: "21:00", scheduled_at: "2026-10-10T21:00:00+01:00", remaining: 0 },
        ];
        const stops = { A: "Henry Street A", B: "St Marys Road" };
        const row = (line, destination, stop, at) => ({ line, destination, stop, scheduled_at: at });
        console.log(JSON.stringify([
          lastBusFact(row("341", "Hyde", "A", "2026-10-10T07:09:00+01:00"), buses, stops),
          lastBusFact(row("237", "Ashton", "A", "2026-10-10T07:05:00+01:00"), buses, stops),
          lastBusFact(row("341", "Hyde", "A", "2026-10-10T23:05:00+01:00"), buses, stops),
          lastBusFact(row("6", "Hadfield", "A", "2026-10-10T21:00:00+01:00"), [{ ...buses[2], scheduled_at: "" }], stops),
          lastBusFact(row("341", "Glossop", "A", "2026-10-10T07:09:00+01:00"), buses, stops),
        ]));
    """)
    assert found == [
        "23:05",
        "23:35 from St Marys Road",  # it leaves from your other stop
        "This is the last today",
        "21:00, gone",
        "",  # no last bus for that line and destination: no fact
    ]


@needs_node
def test_a_bus_sheet_says_which_bus_it_is_and_links_only_a_registration():
    found = run_js("""
        import { h } from "./dom.js";
        import { busFact } from "./sheet.js";
        const shown = (vehicle) => {
          const dd = h("dd", {}, busFact({ vehicle }));
          const link = dd.querySelector("a");
          return [spoken(dd), link && link.getAttribute("href"), link && link.getAttribute("rel")];
        };
        console.log(JSON.stringify([
          shown({ fleet_number: "3017", registration: "AB25 CDE" }),
          shown({ fleet_number: null, registration: "AB74 FGH" }),
          shown({ fleet_number: "4021", registration: null }),
          shown({ fleet_number: null, registration: null }),
          shown(null),
          shown({ fleet_number: "40<b>21", registration: "AB25 CDE&q=x" }),
          shown({ fleet_number: 4021, registration: ["AB25 CDE"] }),
        ]));
    """)
    leaves = "Look it up on bustimes.org (leaves this app)"
    assert found == [
        [f"3017 (AB25 CDE) {leaves}", "https://bustimes.org/search?q=AB25CDE", "noopener noreferrer"],
        [f"AB74 FGH {leaves}", "https://bustimes.org/search?q=AB74FGH", "noopener noreferrer"],
        ["4021", None, None],  # a fleet number alone: bustimes.org can't search one operator's
        ["", None, None],
        ["", None, None],
        ["", None, None],  # anything that isn't one is left out, not shown as sent
        ["", None, None],
    ]


def test_the_board_look_keeps_the_hero_soon_and_now_edges():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    # A board-look border for every hero would outrank .leave.soon and .leave.now.
    assert not re.search(r':root\[data-theme="board"\] \.leave\s*\{', css)
    assert _css_value(':root[data-theme="board"] .leave:not(.soon):not(.now)', "border-color") == "var(--fg)"


def test_touch_targets_are_44px_on_coarse_pointers():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    rules = {}
    for start in [m.end() for m in re.finditer(r"@media \(pointer: coarse\)\s*\{", css)]:
        end = css.index("\n}", start)
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css[start:end]):
            for selector in selectors.split(","):
                rules[selector.strip()] = rules.get(selector.strip(), "") + body
    for selector in (".dis-mark", "button.link.dis-more", "button.open", "button.more"):
        assert "min-height: 2.75rem" in rules.get(selector, ""), selector


def test_a_record_sits_on_its_own_line():
    # Inline, it ran on from the destination or the reason before it.
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    record = re.search(r"\n\.record\s*\{([^}]*)\}", css).group(1)
    assert "display: block;" in record and "width: fit-content;" in record


def test_from_75rem_the_weather_sits_beside_the_hero_over_the_boards():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "100rem" not in css
    wide = _css_block("@media (min-width: 75rem)")
    # Not on a wall tablet, which has its own layout.
    main = wide[":root:not([data-kiosk]) main"]
    assert "display: grid" in main
    areas = re.search(r'grid-template-areas:\s*((?:"[^"]*"\s*)+);', main).group(1)
    rows = [row.split() for row in re.findall(r'"([^"]*)"', areas)]
    # The hero's column: Next to catch, the alerts and the disruption line, with the weather beside them all,
    # and an empty row under them taking the weather's extra height, so no band of nothing opens under the hero.
    assert rows[:4] == [["hero", "weather"], ["alert", "weather"], ["dis", "weather"], [".", "weather"]]
    assert rows[4:] == [["boards", "boards"], ["area", "area"]]
    heights = re.search(r"grid-template-rows:\s*([^;]+);", main).group(1).split()
    assert heights == ["auto", "auto", "auto", "1fr", "auto", "auto"]
    # Its column ends on the disruption line's margin, but not on a wall tablet, which fits one screen.
    assert _css_value(".disruptions", "margin") == "0 0 var(--s-5)"
    assert "margin-bottom: var(--s-5)" in wide[":root:not([data-kiosk]) .weather"]
    assert "margin" not in wide[".weather"]
    # The wrappers step aside, so their sections are the grid's own items.
    assert "display: contents" in wide[".sections"] and "display: contents" in wide[".extras"]
    for selector, area in ((".leave", "hero"), (".weather", "weather"), (".disruptions", "dis"),
                           (".boards", "boards"), (".area", "area"), ("#alert-banner", "alert")):
        assert f"grid-area: {area};" in wide[selector], selector
    # Trains and buses side by side.
    # Trains and buses side by side, as wide each; a third board (the trams) wraps under them.
    assert "display: flex" in wide[".boards"] and "flex-wrap: wrap" in wide[".boards"]
    assert "flex: 1 1 32rem" in wide[".boards > *"]
    # The page reads as it did: departures first, the weather, a sidebar here, last.
    ids = [attrs.get("id") for _, attrs in _page().elements]
    assert _inside("main", "trains") and ids.index("buses") < ids.index("area") < ids.index("weather")


def test_sections_are_plain_only_the_hero_and_dialogs_are_raised():
    for body in _css_rules(".panel"):
        assert "border" not in body and "background" not in body
    for body in _css_rules(".disruptions"):
        assert "border" not in body and "background" not in body and "shadow" not in body
    assert any("box-shadow: var(--shadow)" in body for body in _css_rules("dialog.dialog"))


def test_a_dialog_s_sticky_head_never_hides_the_focused_control():
    # WCAG 2.4.11: a control tabbed to under the sticky head scrolls clear of
    # it. The head is at least its padding (1rem above, 0.75rem below) and a
    # 2.75rem button tall.
    head = "".join(_css_rules(".dialog-head"))
    assert "position: sticky" in head and "padding: var(--s-4) 0 var(--s-3)" in head
    padding = [re.search(r"scroll-padding-top:\s*([\d.]+)rem", body) for body in _css_rules("dialog.dialog")]
    found = [float(m.group(1)) for m in padding if m]
    assert found and min(found) >= 1 + 0.75 + 2.75


# --- The train dialog's journey line ---


def _css_rules(selector_part):
    """The declaration blocks of app.css rules whose selector mentions selector_part."""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    return [body for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if selector_part in selectors]


def test_the_train_dialog_draws_the_journey_as_a_route_line():
    js = (STATIC / "train.js").read_text(encoding="utf-8")
    assert 'class: ["calling", "journey"]' in js and _css_rules(".calling.journey")
    for cls in ("cp-rail", "cp-train", "cp-tag"):
        assert f'"{cls}"' in js and _css_rules(f".{cls}"), cls
    # The drawing is hidden from screen readers; the words carry it.
    assert '{ class: "cp-rail", "aria-hidden": "true" }' in js
    assert '{ class: "cp-train", "aria-hidden": "true" }' in js
    assert "Train is between" in js and "vh(" in js  # and at a stop, its tag (see the test below)
    assert 'passed: "passed", next: "next stop"' in js
    # The train's place along a gap goes through the CSSOM, never a style attribute.
    assert 'style.setProperty("--part"' in js
    # It doesn't move by itself.
    for body in _css_rules(".cp-") + _css_rules(".journey"):
        assert "animation" not in body and "transition" not in body


def _token(selector, prop):
    """The colour token an app.css rule gives prop, like "edge" for "1px solid var(--edge)"."""
    found = re.search(r"var\(--([\w-]+)\)", _css_value(selector, prop))
    assert found, f"{selector} {prop} isn't a colour token"
    return found.group(1)


@pytest.mark.parametrize("theme", THEMES)
def test_the_coach_list_is_readable_in_every_look(theme):
    # The coach numbers sit in boxes, First Class's filled: their words at
    # 4.5:1 on their box, and the box and the loading bar's edge at 3:1 on
    # the sheet, in the light and dark looks and the Board look.
    text = [(_token(sel, "color"), _token(sel, "background")) for sel in (".coach-no", ".coach-first .coach-no")]
    edges = [(_token(".coach-no", "border"), "surface"), (_token(".coach-load", "border"), "surface")]
    assert_contrast(theme, _palettes()[theme], [*text, ("fg", "surface"), ("muted", "surface")], edges)
    for body in _css_rules(".coach") + _css_rules(".formation"):
        assert "animation" not in body and "transition" not in body


def _css_block(at_rule):
    """The rules inside an at-rule of app.css, as {selector: declarations}."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    start = css.index("{", css.index(at_rule)) + 1
    depth, end = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(css[end], 0)
        end += 1
    rules = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css[start:end - 1]):
        for selector in selectors.split(","):
            rules[selector.strip()] = rules.get(selector.strip(), "") + body
    return rules


def test_a_wall_tablet_s_board_too_narrow_for_its_columns_folds_its_rows_as_a_narrow_screen_does():
    # Three boards side by side on a landscape wall tablet leave each about 420 px
    # at 1376 px, too narrow for its columns, which ran into the next board's.
    # Each board is a container there, and one narrower than 30rem takes the
    # narrow screen's rows: the same rules, so they can't drift apart.
    narrow = _css_block("@media (max-width: 64rem)")
    assert "table.board.buses tr" in narrow  # the narrow screen's rows, not another 64rem block
    assert _css_block("@container board (max-width: 30rem)") == narrow
    assert "container: board / inline-size" in _css_rules(":root[data-kiosk] .boards > .panel")[0]

def test_a_split_flap_destination_wraps_between_tiles_on_a_narrow_screen():
    # About 60 px is left for it at 320 px: three or four tiles, where "Manchester" needs ten (WCAG 1.4.10).
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    start = css.index('@media (max-width: 64rem) {\n  :root[data-theme="flap"]')
    rule = css[start:css.index("}", start)]
    assert "table.board .dest .flap-word" in rule
    for declaration in ("display: inline-flex", "flex-wrap: wrap", "white-space: normal"):
        assert declaration in rule
    # Only the destination: the time and status tiles stay on one line.
    assert "nowrap" in _css_rules(':root[data-theme="flap"] .flap-word')[0]


def test_the_journey_line_keeps_its_shapes_in_forced_colours():
    # Forced colours (Windows High Contrast) drop backgrounds, which draw the
    # filled dots, the solid rail and the train; system colours draw them then.
    rules = _css_block("@media (forced-colors: active)")
    for selector in (".journey li::before", ".cp-rail", ".cp-train"):
        assert "forced-color-adjust: none" in rules[selector], selector
    hollow = rules[".journey li::before"]
    assert "background: Canvas;" in hollow and "border-color: CanvasText" in hollow
    for filled in (".journey li.cp-passed::before", ".journey li.cp-here::before"):
        assert "background: CanvasText" in rules[filled] and "border-color: CanvasText" in rules[filled]
    assert "background: Highlight" in rules[".journey li.yours::before"]  # this station
    assert "background: CanvasText" in rules[".cp-rail::before"]  # solid, against the dashed rest
    assert "border-left-color: CanvasText" in rules[".cp-rail"]
    assert "background: CanvasText" in rules[".cp-train"]
    assert "background: Highlight" in rules[".line-station.yours::after"]  # the line's own station dot


def test_the_journey_dots_follow_the_line_height():
    # Text spacing (WCAG 1.4.12) can widen the lines: a dot sits half a line
    # down wherever the browser knows the lh unit.
    assert "0.5lh" in _css_block("@supports (top: 1lh)")[".calling.journey"]


def _stop(name, walk, letter=None, towards=None):
    return {"name": name, "letter": letter, "towards": towards, "walk_min": walk}


@needs_node
@pytest.mark.parametrize(
    "stops, names",
    [
        # Two stops on one street, lettered on the sign: the letter tells them apart.
        ({"A": _stop("Henry Street", 5, "A"), "B": _stop("Henry Street", 10, "B")},
         {"A": "Henry Street A", "B": "Henry Street B"}),
        # No letters: the stop buses go on to tells them apart.
        ({"A": _stop("Victoria Street", 5, towards="Howard Arms"), "C": _stop("Victoria Street", 5, towards="Market Hall"),
          "B": _stop("Henry Street", 10, "B")},
         {"A": "Victoria Street towards Howard Arms", "C": "Victoria Street towards Market Hall", "B": "Henry Street B"}),
        # Nothing tells them apart: the board's labels do.
        ({"A": _stop("Victoria Street", 5), "B": _stop("Victoria Street", 6)},
         {"A": "Victoria Street (A)", "B": "Victoria Street (B)"}),
        ({"A": _stop("Victoria Street", 5, towards="Glossop"), "B": _stop("Victoria Street", 6, towards="Glossop")},
         {"A": "Victoria Street (A)", "B": "Victoria Street (B)"}),
        # A name of its own needs nothing more; no stop data says the label.
        ({"A": _stop("Market Hall", 3, towards="Howard Arms"), "B": _stop(None, 4)},
         {"A": "Market Hall", "B": "Stop B"}),
        # A stop without a walk is still named, and still shares the name.
        ({"A": _stop("Henry Street", 5, towards="Howard Arms"), "B": _stop("Henry Street", None, towards="Market Hall")},
         {"A": "Henry Street towards Howard Arms", "B": "Henry Street towards Market Hall"}),
        ({"A": _stop("Henry Street", None)}, {"A": "Henry Street"}),
        ({}, {}),
    ],
)
def test_each_stop_is_named_and_namesakes_told_apart(stops, names):
    # The bus board's Stop column (the walk sentence it replaces said them all in one line).
    found = run_js(f"""
        import {{ stopNames }} from "./board.js";
        console.log(JSON.stringify(stopNames({json.dumps(stops)})));
    """)
    assert found == names


@needs_node
def test_the_fixture_stops_are_named_by_their_letters():
    stops = _fixture("dashboard_snapshot.json")["buses"]["stops"]
    found = run_js(f"""
        import {{ stopNames }} from "./board.js";
        console.log(JSON.stringify(stopNames({json.dumps(stops)})));
    """)
    assert found == {"A": "Henry Street A", "B": "Henry Street B"}


@needs_node
def test_a_stop_letter_never_wraps_away_from_its_name():
    # "Henry Street" then "A" alone on the next line reads as two things.
    found = run_js("""
        import { stopLabel } from "./board.js";
        const parts = (text) => {
          const label = stopLabel(text);
          return (Array.isArray(label) ? label : [label]).map((part) =>
            typeof part === "string" ? ["text", part] : [part.getAttribute("class"), part.textContent]);
        };
        console.log(JSON.stringify([parts("Henry Street A"), parts("Henry Street (B)"), parts("Stand 12"),
          parts("Victoria Street towards Market Hall"), parts("Glossop"), parts("Glossop Brook Road Stop C")]));
    """)
    # A short stop's name stays whole on one line, so a bus row isn't three
    # lines tall for "Henry / Street A"; a long one may wrap, never before
    # its letter.
    assert found == [
        [["text", ""], ["nobreak", "Henry Street A"]],
        [["text", ""], ["nobreak", "Henry Street (B)"]],
        [["text", ""], ["nobreak", "Stand 12"]],
        [["text", "Victoria Street towards Market Hall"]],
        [["text", ""], ["nobreak", "Glossop"]],
        [["text", "Glossop Brook Road "], ["nobreak", "Stop C"]],
    ]
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert re.search(r"\.nobreak\s*\{\s*white-space:\s*nowrap;", css)


# --- The boards ---

# Both boards on a fake page, drawn from the contract fixture at its own time
# (07:01:30). `bodyRows(id)` are a board's departure rows, `said(el)` what a
# screen reader says for an element, `cell(tr, cls)` one cell of a row.
BOARDS = """
import { readFileSync } from "node:fs";
import { h } from "./dom.js";
import { observeSnapshot } from "./time.js";
import { renderBuses, renderTrains, toggleMore } from "./board.js";
const status = (id) => h("span", { id });
document.body.append(
  h("section", { id: "trains" }, h("span", { id: "trains-walk" }), status("trains-status"), h("div", { id: "station-info" }),
    h("div", { id: "trains-board" })),
  h("section", { id: "buses" }, status("buses-status"), h("div", { id: "buses-board" }),
    h("ul", { id: "last-buses", hidden: true })));
const snapshot = JSON.parse(readFileSync(%r, "utf-8"));
observeSnapshot(snapshot.generated_at);
const alerts = { isOn: () => false };
renderTrains(snapshot, alerts);
renderBuses(snapshot, alerts);
const board = (id) => document.getElementById(id);
const bodyRows = (id) => elements(board(id)).filter((el) => el.nodeName === "TR" && el.parentNode.nodeName === "TBODY");
const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
// What shows on screen: the text, skipping what only screen readers get.
const shown = (el) => (el.nodeType === 3 ? el.nodeValue
  : (el.getAttribute("class") || "").split(" ").includes("vh") ? "" : el.childNodes.map(shown).join(""));
const cell = (tr, cls) => byClass(tr, cls)[0];
"""


def _boards():
    return BOARDS % str(FIXTURES / "dashboard_snapshot.json")


@needs_node
def test_the_train_board_reads_like_a_station_screen():
    found = run_js(_boards() + """
        const rows = bodyRows("trains-board");
        const head = elements(board("trains-board")).filter((el) => el.nodeName === "TH" && el.getAttribute("scope") === "col");
        console.log(JSON.stringify({
          head: head.map(said),
          first: {
            time: said(rows[0].childNodes[0]),
            calling: byClass(rows[0], "calling-at").map(said),
            where: byClass(rows[0], "where").map(said),
            status: [said(cell(rows[0], "c-status")), cell(rows[0], "badge-text").textContent],
            record: byClass(rows[0], "record").map((el) => el.childNodes[0].textContent),
          },
          calling: rows.slice(1).map((tr) => byClass(tr, "calling-at").length),
          where: rows.slice(1).map((tr) => byClass(tr, "where").map(said).join("")),
          cancelled: [rows[1].getAttribute("class"), byClass(rows[1], "reason").map(said), said(cell(rows[1], "c-status")),
                      said(cell(rows[1], "c-leave"))],
          onTime: [said(cell(rows[2], "c-status")), byClass(rows[2], "glyph").length],
          platform: [said(cell(rows[2], "c-plat")), said(cell(rows[3], "c-plat")), shown(cell(rows[3], "c-plat"))],
          walk: said(board("trains-walk")),
          caption: said(elements(board("trains-board")).find((el) => el.nodeName === "CAPTION")),
        }));
    """)
    assert found["head"] == ["Time", "Destination", "Platform", "Expected", "Leave"]
    # Where they go, in full: the filter station's name, not its code (MAN).
    assert found["caption"] == "Next trains from Glossop to Manchester Piccadilly"
    first = found["first"]
    assert first["time"] == "07:12"
    # Row 1 alone says where it calls; it says where it is, as does a later
    # row whose train has a position strip to draw (the 08:12).
    # In the server's words (calling_at), the station board's line.
    assert first["calling"] == ["Calling at: Dinting, Broadbottom, Hattersley, Godley, Newton for Hyde, Flowery Field, "
                                "Guide Bridge, Gorton, Ashburys and Manchester Piccadilly. "
                                "This train is formed of 3 coaches."]
    assert first["where"] == ["Not started yet: leaves Hadfield at 07:11"]
    assert found["calling"] == [0] * 9
    assert found["where"] == ["", "Left Hadfield 08:04, on time"] + [""] * 7
    assert first["status"] == ["Expected 07:19", "Exp 07:19"]
    assert first["record"] == ["Often late: 4 of 10"]
    # Cancelled: struck through by its class, reversed out, with its reason.
    assert "row-cancelled" in found["cancelled"][0].split()
    assert found["cancelled"][1:] == [["This train has been cancelled because of a shortage of train crew"],
                                      "Cancelled", "No need to leave"]
    # On time is plain words, with no icon.
    assert found["onTime"] == ["On time", 0]
    # "Plat" labels the cell on narrow screens, where the header is hidden; a
    # screen reader has the header.
    assert found["platform"] == ["1", "not yet known", "Plat–"]
    assert found["walk"] == "10 min walk to Glossop."


@needs_node
def test_the_calling_at_line_is_timed_by_the_wall_clock():
    found = run_js(_boards() + """
        const line = byClass(bodyRows("trains-board")[0], "calling-at")[0];
        const text = byClass(line, "calling-text")[0];
        console.log(JSON.stringify({
          classes: line.getAttribute("class"),
          timing: [text.style.getPropertyValue("--calling-s"), text.style.getPropertyValue("--calling-delay")],
        }));
    """)
    assert found["classes"] == "sub calling-at"
    seconds, delay = found["timing"]
    # One pass at a steady pace for its length, started where the wall clock says it has got to.
    assert re.fullmatch(r"\d+s", seconds) and int(seconds[:-1]) >= 8
    assert re.fullmatch(r"-\d+\.\d\ds", delay) and 0 <= -float(delay[:-1]) < int(seconds[:-1])


@needs_node
def test_the_calling_at_delay_keeps_its_decimals_on_a_whole_second():
    found = run_js("Date.now = () => 0;\n" + _boards() + """
        const line = byClass(bodyRows("trains-board")[0], "calling-text")[0];
        console.log(JSON.stringify(line.style.getPropertyValue("--calling-delay")));
    """)
    assert found == "-0.00s"


@needs_node
def test_the_page_is_marked_only_while_scrolling_text_is_off():
    found = run_js("""
        import { applyScrolling } from "./scrolling.js";
        const root = { dataset: {} };
        const marks = [];
        for (const snapshot of [{ scrolling: false }, { scrolling: true }, { scrolling: false }, {},
                                { scrolling: "false" }, null]) {
          applyScrolling(root, snapshot);
          marks.push(root.dataset.scrolling ?? null);
        }
        console.log(JSON.stringify(marks));
    """)
    # Only a real false turns it off; anything else, an older server's snapshot too, leaves it on.
    assert found == ["off", None, "off", None, None, None]


SCROLLING = """
import { h } from "./dom.js";
import { applyScrolling, drawScrolling, setUpScrolling } from "./scrolling.js";
const saved = {};
globalThis.localStorage = { getItem: (k) => saved[k] ?? null, setItem: (k, v) => { saved[k] = v; } };
const root = { dataset: { theme: "board" } };
document.documentElement = root;
const button = h("button", { id: "scrolling", "aria-pressed": "true", hidden: true }, "Scrolling text",
  h("span", { "aria-hidden": "true" }, ": ", h("span", { "data-state": "" }, "on")));
document.body.append(button);
const press = () => button.listeners.find(([type]) => type === "click")[1]();
const state = () => [root.dataset.scrolling ?? null, button.hidden, button.getAttribute("aria-pressed"),
                     button.querySelector("[data-state]").textContent];
"""


@needs_node
def test_the_scrolling_button_turns_scrolling_off_for_this_browser_and_keeps_it():
    found = run_js(SCROLLING + """
        setUpScrolling();
        applyScrolling(root, { scrolling: true });
        drawScrolling();
        const start = state();
        press();
        const off = [...state(), saved["dashboard.scrolling"]];
        // A later snapshot, or a visit with the choice saved, keeps it off.
        applyScrolling(root, { scrolling: true });
        const snapshot = state();
        press();
        console.log(JSON.stringify({ start, off, snapshot, on: [...state(), saved["dashboard.scrolling"]] }));
    """)
    assert found["start"] == [None, False, "true", "on"]
    assert found["off"] == ["off", False, "false", "off", "off"]
    assert found["snapshot"] == ["off", False, "false", "off"]
    assert found["on"] == [None, False, "true", "on", "on"]


@needs_node
def test_the_scrolling_button_never_turns_on_what_the_settings_turned_off():
    found = run_js(SCROLLING + """
        saved["dashboard.scrolling"] = "on";
        setUpScrolling();
        applyScrolling(root, { scrolling: false });
        drawScrolling();
        console.log(JSON.stringify({ settingsOff: state(), saved: saved["dashboard.scrolling"] }));
    """)
    # Marked off, and no button to say otherwise.
    assert found["settingsOff"][:2] == ["off", True]


@needs_node
def test_the_scrolling_button_is_only_where_a_look_scrolls():
    found = run_js(SCROLLING + """
        setUpScrolling();
        applyScrolling(root, {});
        const hidden = {};
        for (const theme of ["modern", "board", "tft", "flap"]) {
          root.dataset.theme = theme;
          drawScrolling();
          hidden[theme] = button.hidden;
        }
        root.dataset.theme = "board";
        root.dataset.kiosk = "on";
        drawScrolling();
        const kiosk = button.hidden;
        delete root.dataset.kiosk;
        globalThis.matchMedia = () => ({ matches: true });
        drawScrolling();
        console.log(JSON.stringify({ hidden, kiosk, reduced: button.hidden }));
    """)
    assert found == {"hidden": {"modern": True, "board": False, "tft": False, "flap": False}, "kiosk": True, "reduced": True}


@needs_node
def test_the_scrolling_button_works_without_storage():
    found = run_js(SCROLLING.replace("globalThis.localStorage = ", "const unused = ") + """
        globalThis.localStorage = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
        setUpScrolling();
        applyScrolling(root, {});
        console.log(JSON.stringify(state()));
    """)
    assert found == [None, False, "true", "on"]


def test_the_scrolling_button_is_in_the_footer_beside_the_look():
    page = _page()
    buttons = [attrs for tag, attrs in page.elements if tag == "button" and attrs.get("id") == "scrolling"]
    assert buttons and buttons[0].get("aria-pressed") == "true" and "hidden" in buttons[0]
    # A wall tablet hides the whole Look part, the button with it.
    assert "display: none" in " ".join(_css_rules(":root[data-kiosk] .look"))


def test_the_calling_at_line_scrolls_in_every_look_but_standard_while_scrolling_is_on():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    motion = css[css.index("@media (prefers-reduced-motion: no-preference)"):]
    motion = motion[:motion.index("\n}\n")]
    # The animation is only inside the motion query: never with reduced motion.
    assert "animation: calling-scroll" in motion and css.count("animation: calling-scroll") == 1
    # Dot matrix, TFT and Split-flap scroll it, as the HDMI screen does in every look; Standard keeps it to
    # two lines cut short with "…", and so does every look with scrolling text off in the settings.
    selectors = re.findall(r"(?m)^\s*(:root[^{]*calling[^{]*)\{", motion)
    assert len(selectors) == 2
    for selector in selectors:
        assert selector.startswith(':root:is([data-theme="board"], [data-theme="tft"], [data-theme="flap"])'
                                   ':not([data-scrolling="off"]) '), selector
    # Scrolling, the window is one line, not the clamp's two (see below).
    window = re.search(r"\.calling-window\s*\{([^}]*)\}", motion).group(1)
    assert "display: block;" in window and "white-space: nowrap;" in window
    # The settings say whether it scrolls: the page has no button of its own for it, nor remembers one.
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "calling-pause" not in page and "calling-pause" not in css
    assert "dashboard.calling" not in (STATIC / "board.js").read_text(encoding="utf-8")


def test_the_calling_at_line_is_two_lines_cut_short_in_every_look_unless_it_scrolls():
    # Standard, and every look with scrolling text off or reduced motion: two lines, then "…"; the sheet has
    # the whole journey. The rule is for every look, not one of them.
    window = ".calling-window"
    assert _css_value(window, "display") == "-webkit-box"
    assert _css_value(window, "-webkit-box-orient") == "vertical"
    assert _css_value(window, "-webkit-line-clamp") == "2" and _css_value(window, "line-clamp") == "2"
    assert _css_value(window, "overflow") == "hidden"
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    themed = [s for s, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if "calling" in s and "line-clamp" in body]
    assert [s.strip() for s in themed] == [window]


@needs_node
def test_a_replacement_bus_in_the_trains_says_so_in_words():
    script = _boards().replace("observeSnapshot(snapshot.generated_at);", """
snapshot.trains.rows[0] = { ...snapshot.trains.rows[0], replacement_bus: true, platform: null, length: null };
observeSnapshot(snapshot.generated_at);""")
    assert script != _boards()
    found = run_js(script + """
        const [bus, train] = bodyRows("trains-board");
        const open = (tr) => byClass(tr, "open").map(said);
        console.log(JSON.stringify({
          platform: [said(cell(bus, "c-plat")), shown(cell(bus, "c-plat"))],
          words: byClass(bus, "replacement").map(said),
          open: open(bus),
          train: [said(cell(train, "c-plat")), byClass(train, "replacement").length, open(train)],
        }));
    """)
    assert found["platform"] == ["Bus", "PlatBus"]
    assert found["words"] == ["Replacement bus"]
    assert found["open"] == ["More about the 07:12 replacement bus to Manchester Piccadilly"]
    assert found["train"][:2] == ["1", 0]
    assert found["train"][2][0].startswith("More about the 07:42 to ")


@needs_node
def test_a_ferry_in_the_trains_says_so_in_words():
    script = _boards().replace("observeSnapshot(snapshot.generated_at);", """
snapshot.trains.rows[0] = { ...snapshot.trains.rows[0], ferry: true, platform: null, platform_changed: true,
                            length: null, destination: "Ryde Pier Head" };
observeSnapshot(snapshot.generated_at);""")
    assert script != _boards()
    found = run_js(script + """
        const [ferry, train] = bodyRows("trains-board");
        const open = (tr) => byClass(tr, "open").map(said);
        console.log(JSON.stringify({
          platform: [said(cell(ferry, "c-plat")), shown(cell(ferry, "c-plat")), byClass(ferry, "plat-changed").length],
          open: open(ferry),
          replacement: byClass(ferry, "replacement").length,
          train: [said(cell(train, "c-plat")), open(train)],
        }));
    """)
    assert found["platform"] == ["Ferry", "PlatFerry", 0]
    assert found["open"] == ["More about the 07:12 ferry to Ryde Pier Head"]
    assert found["replacement"] == 0  # a ferry is no stand-in for a train
    assert found["train"][0] == "1"
    assert found["train"][1][0].startswith("More about the 07:42 to ")


@needs_node
def test_a_changed_platform_and_the_via_words_are_in_the_row():
    script = _boards().replace("observeSnapshot(snapshot.generated_at);", """
snapshot.trains.rows[0] = { ...snapshot.trains.rows[0], platform: "2", platform_changed: true, via: "via Guide Bridge" };
snapshot.trains.rows[1] = { ...snapshot.trains.rows[1], replacement_bus: true, platform: null, platform_changed: true };
observeSnapshot(snapshot.generated_at);""")
    assert script != _boards()
    found = run_js(script + """
        const [changed, bus, plain] = bodyRows("trains-board");
        console.log(JSON.stringify({
          changed: [said(cell(changed, "c-plat")), shown(cell(changed, "c-plat")), byClass(changed, "plat-changed").length],
          via: byClass(changed, "via").map(said),
          bus: [said(cell(bus, "c-plat")), byClass(bus, "plat-changed").length],
          plain: [said(cell(plain, "c-plat")), byClass(plain, "plat-changed").length, byClass(plain, "via").length],
        }));
    """)
    # The words say it; the class only colours them.
    assert found["changed"] == ["2 (changed)", "Plat2 (changed)", 1]
    assert found["via"] == ["via Guide Bridge"]
    assert found["bus"] == ["Bus", 0]
    assert found["plain"][1:] == [0, 0]


@needs_node
def test_the_bus_board_caption_is_for_screen_readers_only():
    # The section's "Buses" heading says it on screen; the table keeps its name.
    found = run_js(_boards() + """
        const caption = (id) => elements(board(id)).find((el) => el.nodeName === "CAPTION");
        console.log(JSON.stringify([
          [said(caption("buses-board")), caption("buses-board").getAttribute("class")],
          [said(caption("trains-board")), caption("trains-board").getAttribute("class")],
        ]));
    """)
    assert found == [["Next buses", "vh"], ["Next trains from Glossop to Manchester Piccadilly", None]]


# Each row's position strip, as [drawings, hidden, vehicles drawn, words], or null.
ROW_STRIPS = """
const strips = (id) => bodyRows(id).map((tr) => {
  const svg = elements(tr).filter((el) => el.nodeName === "svg" && byClass(tr, "row-strip").includes(el));
  if (!svg.length) return null;
  return [svg.length, svg[0].getAttribute("aria-hidden"), byClass(svg[0], "strip-bus").length
    + byClass(svg[0], "strip-train").length, said(byClass(tr, "where")[0])];
});
console.log(JSON.stringify({ trains: strips("trains-board"), buses: strips("buses-board") }));
"""


@needs_node
def test_a_row_with_a_position_draws_its_strip_small_beside_its_words():
    found = run_js(_boards() + ROW_STRIPS)
    # Trains with a position strip: the 07:12 not started yet (no train
    # drawn), the 08:12 on its way. One drawing each, hidden: the words say it.
    assert found["trains"] == [[1, "true", 0, "Not started yet: leaves Hadfield at 07:11"], None,
                               [1, "true", 1, "Left Hadfield 08:04, on time"]] + [None] * 7
    # A live bus shows its stops, as does one whose bus is coming in to work
    # it (the 07:20), with no bus on them until it turns round. A bus known
    # only from the timetable (the 07:50) has no strip, though it has stops to
    # draw: an empty strip says nothing. The 07:05 has gone (just missed).
    assert found["buses"] == [[1, "true", 1, "2 stops away"], [1, "true", 0, "Bus on its way, due in 14 min"],
                              [1, "true", 1, "4 stops away"], None,
                              [1, "true", 0, "Not on the route yet"], None,
                              None, None, None]


@needs_node
def test_a_wall_tablet_row_has_no_position_strip():
    found = run_js(KIOSK + _boards() + ROW_STRIPS)
    assert found == {"trains": [None] * 4, "buses": [None] * 4}


# The bus board on the sample morning (07:01:30), with `change` run on the
# snapshot's rows first: `bus("07:35")` is that row. Each row by its time, as
# [where-words, strips drawn, ghost warnings, the Due cell said].
def _untracked(change, kiosk=False):
    script = _boards().replace("observeSnapshot(snapshot.generated_at);", f"""
const bus = (time) => snapshot.buses.rows.find((row) => row.scheduled === time);
const at = (hms) => `2026-10-10T${{hms}}+01:00`;
{change}
observeSnapshot(snapshot.generated_at);""", 1)
    return run_js((KIOSK if kiosk else "") + script + """
        const byId = new Map(snapshot.buses.rows.map((row) => [row.id, row.scheduled]));
        console.log(JSON.stringify(Object.fromEntries(bodyRows("buses-board").map((tr) => [byId.get(tr.dataset.id), [
          byClass(tr, "where").map(said).join(""), byClass(tr, "row-strip").length, byClass(tr, "ghost").length,
          said(cell(tr, "c-due"))]]))));
    """)


@needs_node
def test_a_timetable_only_bus_far_off_says_nothing_but_its_time():
    found = _untracked("")
    # The 07:50, leave at 07:42: 40 minutes off. Its stops are known, but it
    # has no strip and no words; the Due cell says it is the timetable's.
    assert found["07:50"] == ["", 0, 0, "07:50, timetable only"]
    assert found["08:24"] == ["", 0, 0, "08:24, timetable only"]
    # A live bus keeps its strip and words, as does one whose bus is coming in.
    assert found["07:09"][:2] == ["2 stops away", 1]
    assert found["07:20"][:2] == ["Bus on its way, due in 14 min", 1]


@needs_node
def test_a_timetable_only_bus_says_not_tracked_yet_within_10_minutes_of_leaving():
    found = _untracked("""
bus("07:35").leave_at = at("07:11:00");  // 9.5 min to leave: near
bus("07:50").leave_at = at("07:12:00");  // 10.5 min: still far
bus("08:05").leave_at = null; bus("08:05").scheduled_at = at("07:11:00");  // no walk: counts to its time
bus("08:09").leave_at = at("07:05:00"); bus("08:09").live = true;  // live: never
bus("08:24").leave_at = at("07:05:00"); bus("08:24").status = "cancelled";  // cancelled: never
""")
    assert found["07:35"] == ["Not tracked yet", 0, 0, "07:35, timetable only"]
    assert found["07:50"][:3] == ["", 0, 0]
    assert found["08:05"][:3] == ["Not tracked yet", 0, 0]
    assert "Not tracked yet" not in found["08:09"][0]
    assert found["08:24"][0] == ""


@needs_node
def test_a_timetable_only_bus_at_its_time_gives_the_warning_instead():
    found = _untracked("""
bus("07:35").leave_at = at("07:03:00"); bus("07:35").ghost = true;
""")
    # The server's "May not be running" warning says more; no second line.
    assert found["07:35"] == ["", 0, 1, "07:35, timetable only"]


@needs_node
def test_a_wall_tablet_says_not_tracked_yet_too():
    found = _untracked('bus("07:35").leave_at = at("07:11:00");', kiosk=True)
    assert found["07:35"][:2] == ["Not tracked yet", 0]


@needs_node
def test_the_board_is_drawn_again_when_a_bus_comes_near():
    found = run_js(_boards() + """
        import { tickBoards, NOT_TRACKED_WITHIN_MS } from "./board.js";
        import { observe } from "./time.js";
        // The 07:50 leaves at 07:42: near from 07:32.
        const leave = Date.parse("2026-10-10T07:42:00+01:00");
        const words = () => byClass(bodyRows("buses-board").find((tr) => tr.dataset.id === "d0aaaac897c1382c"), "where")
          .map(said).join("");
        // Just before: earlier rows have gone, so draw the boards as they are then.
        observe(leave - NOT_TRACKED_WITHIN_MS - 30_000);
        renderTrains(snapshot, alerts);
        renderBuses(snapshot, alerts);
        const before = [tickBoards(), words()];
        observe(leave - NOT_TRACKED_WITHIN_MS + 30_000);
        const after = tickBoards();
        renderBuses(snapshot, alerts);
        console.log(JSON.stringify({ before, after: [after, words()], within: NOT_TRACKED_WITHIN_MS }));
    """)
    assert found["within"] == 10 * 60_000
    assert found["before"] == [False, ""]
    assert found["after"] == [True, "Not tracked yet"]


# The page as a snapshot saying row_strips marks it, before the boards are drawn.
def _row_strips(setting, kiosk=False):
    page = '{ dataset: { kiosk: "on" } }' if kiosk else "{ dataset: {} }"
    return (f'import {{ applyRowStrips }} from "./board.js";\ndocument.documentElement = {page};\n'
            f"applyRowStrips(document.documentElement, {json.dumps(setting)});\n")


# Each row's drawings and where-words, as [drawings, words].
ROW_WHERE = """
const where = (id) => bodyRows(id).map((tr) => [byClass(tr, "row-strip").length, byClass(tr, "where").map(said).join("")]);
console.log(JSON.stringify({ trains: where("trains-board"), buses: where("buses-board") }));
"""


@needs_node
@pytest.mark.parametrize("setting", [{"row_strips": True}, {}])
def test_rows_draw_their_strips_when_the_setting_is_on_or_unsaid(setting):
    # A snapshot from an older server has no row_strips: they are on.
    found = run_js(_row_strips(setting) + _boards() + ROW_WHERE)
    assert [n for n, _ in found["trains"]] == [1, 0, 1] + [0] * 7
    assert [n for n, _ in found["buses"]] == [1, 1, 1, 0, 1, 0, 0, 0, 0]


@needs_node
def test_with_the_setting_off_rows_draw_no_strips_and_row_1_still_says_where():
    found = run_js(_row_strips({"row_strips": False}) + _boards() + ROW_WHERE)
    # As on a wall tablet: no drawings; row 1 says where its train is in
    # words, a later train row says nothing, and a bus row keeps its words.
    assert found["trains"] == [[0, "Not started yet: leaves Hadfield at 07:11"]] + [[0, ""]] * 9
    assert found["buses"] == [[0, "2 stops away"], [0, "Bus on its way, due in 14 min"], [0, "4 stops away"],
                              [0, ""], [0, "Not on the route yet"], [0, ""], [0, ""], [0, ""], [0, ""]]


@needs_node
@pytest.mark.parametrize("setting", [{"row_strips": True}, {"row_strips": False}])
def test_a_wall_tablet_draws_no_strips_whatever_the_setting(setting):
    found = run_js(_row_strips(setting, kiosk=True) + _boards() + ROW_WHERE)
    assert [n for n, _ in found["trains"] + found["buses"]] == [0] * 8
    assert found["trains"][0][1] == "Not started yet: leaves Hadfield at 07:11"


@needs_node
def test_the_page_is_marked_only_while_the_setting_is_off():
    found = run_js("""
        import { applyRowStrips } from "./board.js";
        const root = { dataset: {} };
        const marks = [];
        for (const snapshot of [{ row_strips: false }, { row_strips: true }, { row_strips: false }, {},
                                { row_strips: "false" }, null]) {
          applyRowStrips(root, snapshot);
          marks.push(root.dataset.rowStrips ?? null);
        }
        console.log(JSON.stringify(marks));
    """)
    # Only a real false turns them off; anything else leaves them on.
    assert found == ["off", None, "off", None, None, None]


@needs_node
def test_a_row_drops_once_its_leaving_time_is_two_minutes_gone():
    found = run_js(_boards() + """
        import { arrange, leaveText } from "./board.js";
        const at = (hm) => `2026-10-10T${hm}:00+01:00`;
        const ms = (hms) => Date.parse(`2026-10-10T${hms}+01:00`);
        const rows = [
          { id: "a", leave_at: at("07:00"), scheduled_at: at("07:10") },
          { id: "b", leave_at: null, status: "cancelled", scheduled_at: at("07:05") },
          { id: "c", leave_at: at("07:01"), scheduled_at: at("07:09") },
          { id: "d", leave_at: at("07:20"), scheduled_at: at("07:30") },
        ];
        const ids = (hms) => {
          const { shown, missed } = arrange(rows, ms(hms));
          return [shown.map((r) => r.id).join(""), missed && missed.id];
        };
        console.log(JSON.stringify({
          arranged: ["07:01:59", "07:02:01", "07:03:01", "07:09:01", "07:10:01"].map(ids),
          words: [leaveText(26 * 60_000 + 5_000), leaveText(60_000), leaveText(59_000), leaveText(-119_000)],
          // The fixture's 07:05 bus left its walk at 06:59: at 07:01:30 it is gone, just missed.
          buses: bodyRows("buses-board").map((tr) => /the (\\d\\d:\\d\\d)/.exec(said(cell(tr, "c-dest")))[1]),
          // The line is always there, hidden and empty when nothing is missed.
          missed: byClass(board("buses-board"), "just-missed").filter((el) => !el.hasAttribute("hidden")).map(said),
          trainsMissed: byClass(board("trains-board"), "just-missed").filter((el) => !el.hasAttribute("hidden")).length,
        }));
    """)
    assert found["arranged"] == [
        ["abcd", None],  # Go now still
        ["bcd", "a"],  # dropped, just missed
        ["bd", "c"],  # the latest one missed
        ["bd", "a"],  # the 07:09 has gone; the 07:10 hasn't
        ["bd", None],  # both gone; the cancelled row stays
    ]
    assert found["words"] == ["in 26 min", "in 1 min", "Go now", "Go now"]
    assert "07:05" not in found["buses"] and found["buses"][0] == "07:09"
    assert found["missed"] == ["Just missed 07:05 237 to Ashton Bus Station"]
    assert found["trainsMissed"] == 0


@needs_node
def test_the_just_missed_line_coming_and_going_keeps_the_table_and_its_rows():
    found = run_js(_boards() + """
        import { now } from "./time.js";
        const t = now();
        const iso = (ms) => new Date(ms).toISOString();
        const table = () => elements(board("trains-board")).find((el) => el.nodeName === "TABLE");
        const line = () => byClass(board("trains-board"), "just-missed")[0];
        const rowsNow = () => bodyRows("trains-board");
        const start = { table: table(), rows: rowsNow(), line: line() };
        // The first train's leave time is 3 minutes gone, its train not yet left: the "Just missed" line.
        const later = structuredClone(snapshot);
        later.trains.rows[0].leave_at = iso(t - 3 * 60_000);
        later.trains.rows[0].expected_at = iso(t + 5 * 60_000);
        renderTrains(later, alerts);
        const during = { table: table(), rows: rowsNow(), line: line(), words: said(line()), hidden: line().hasAttribute("hidden") };
        renderTrains(snapshot, alerts);
        const after = { table: table(), rows: rowsNow(), line: line(), hidden: line().hasAttribute("hidden"), words: said(line()) };
        console.log(JSON.stringify({
          startHidden: start.line.hasAttribute("hidden"),
          appeared: { table: during.table === start.table, hidden: during.hidden, words: during.words,
                      rowsKept: during.rows.filter((r) => start.rows.includes(r)).length, line: during.line === start.line },
          gone: { table: after.table === start.table, hidden: after.hidden, words: after.words,
                  rowsKept: after.rows.filter((r) => during.rows.includes(r)).length, line: after.line === start.line },
          counts: [start.rows.length, during.rows.length, after.rows.length],
        }));
    """)
    assert found["startHidden"] is True
    counts = found["counts"]
    assert found["appeared"]["table"] is True and found["appeared"]["line"] is True
    assert found["appeared"]["hidden"] is False and found["appeared"]["words"].startswith("Just missed ")
    assert found["appeared"]["rowsKept"] == counts[1]  # every row kept its node, one fewer than before
    assert found["gone"]["table"] is True and found["gone"]["line"] is True
    assert found["gone"]["hidden"] is True and found["gone"]["words"] == ""
    assert found["gone"]["rowsKept"] >= counts[1]


@needs_node
def test_the_tick_says_go_now_then_asks_for_the_row_to_drop():
    # Between snapshots: the 07:09 bus's walk starts at 07:03.
    found = run_js(_boards() + """
        import { observe } from "./time.js";
        import { tickBoards } from "./board.js";
        const generated = Date.parse(snapshot.generated_at);
        const countdown = () => byClass(bodyRows("buses-board")[0], "countdown")[0];
        const at = (minutes) => {
          observe(generated + minutes * 60_000);  // the server's clock, moved on
          const redraw = tickBoards();
          return [shown(countdown()), countdown().classList.contains("go"), redraw];
        };
        const ticks = [at(0), at(1), at(3), at(4)];
        // Drawn again, it has gone; and a board whose section goes away asks for nothing more.
        renderBuses(snapshot, alerts);
        const redrawn = [/the (\\d\\d:\\d\\d)/.exec(said(cell(bodyRows("buses-board")[0], "c-dest")))[1], tickBoards()];
        renderBuses({ ...snapshot, buses: null }, alerts);
        renderTrains({ ...snapshot, trains: null }, alerts);
        observe(generated + 60 * 60_000);
        console.log(JSON.stringify({ ticks, redrawn, gone: tickBoards() }));
    """)
    assert found["ticks"] == [
        ["in 1 min", False, False],  # 07:01:30
        ["Go now", True, False],  # 07:02:30
        ["Go now", True, False],  # 07:04:30, still within 2 min of 07:03
        ["Go now", True, True],  # 07:05:30: it has to go
    ]
    assert found["redrawn"] == ["07:20", False]
    assert found["gone"] is False


@needs_node
def test_an_unchanged_snapshot_keeps_the_row_nodes_and_the_focus():
    # A screen reader loses its place when the rows are rebuilt on every snapshot.
    found = run_js(_boards() + """
        import { focusKey, refocus } from "./dom.js";
        globalThis.CSS = { escape: (text) => text };
        const nodes = () => [...bodyRows("trains-board"), ...elements(board("trains-board")).filter((el) => el.nodeName === "BUTTON")];
        const before = nodes();
        const button = before.find((el) => el.nodeName === "BUTTON" && el.dataset.action === "open");
        button.focus();
        renderTrains(snapshot, alerts);
        const same = nodes().length === before.length && nodes().every((el, i) => el === before[i]);
        const focused = document.activeElement === button;
        // One row changes: its words update in the node that was there.
        const changed = structuredClone(snapshot);
        changed.trains.rows[0].destination = "Hadfield";
        renderTrains(changed, alerts);
        const dest = byClass(bodyRows("trains-board")[0], "dest")[0];
        console.log(JSON.stringify({ same, focused, kept: nodes()[0] === before[0], dest: dest.textContent,
          button: said(button), id: button.dataset.id === snapshot.trains.rows[0].id }));
    """)
    assert found["same"] is True and found["focused"] is True and found["kept"] is True
    assert found["dest"] == "Hadfield" and found["button"] == "More about the 07:12 to Hadfield"
    assert found["id"] is True


@needs_node
def test_a_focused_row_that_has_gone_hands_the_focus_to_its_board_s_heading():
    found = run_js(_boards() + """
        import { focusKey, refocus } from "./dom.js";
        globalThis.CSS = { escape: (text) => text };
        document.body.append(h("h2", { id: "trains-heading", tabindex: "-1" }, "Trains"));
        const open = () => byClass(bodyRows("trains-board")[0], "open")[0];
        open().focus();
        const key = focusKey();
        const gone = structuredClone(snapshot);
        gone.trains.rows.shift();
        renderTrains(gone, alerts);
        refocus(key, "trains-heading");
        const afterGone = document.activeElement.id;
        // A row still there keeps the focus, whatever the heading.
        const second = byClass(bodyRows("trains-board")[0], "open")[0];
        second.focus();
        const kept = focusKey();
        renderTrains(gone, alerts);
        refocus(kept, "trains-heading");
        console.log(JSON.stringify({ afterGone, kept: document.activeElement === second }));
    """)
    assert found == {"afterGone": "trains-heading", "kept": True}
    main = (STATIC / "main.js").read_text(encoding="utf-8")
    assert main.count("refocus(key, heading)") == 2


@needs_node
def test_focus_is_not_left_on_a_button_reused_for_another_departure_when_its_own_row_is_hidden():
    # A departure sorts in before the focused one, which moves into a row behind "Show later
    # departures"; the positional patch reuses the focused button for another departure. A browser
    # cannot focus what is not rendered, so refocus must not pick it.
    found = run_js(_boards() + """
        import { focusKey, refocus } from "./dom.js";
        globalThis.CSS = { escape: (text) => text };
        document.body.append(h("h2", { id: "trains-heading", tabindex: "-1" }, "Trains"));
        const opens = () => bodyRows("trains-board").map((tr) => byClass(tr, "open")[0]);
        const moved = structuredClone(snapshot);
        const extra = structuredClone(moved.trains.rows[3]);
        extra.id = "abcdefabcdef0123";
        moved.trains.rows.splice(4, 0, extra);
        const trial = (fallback) => {
          renderTrains(snapshot, alerts);
          const target = opens()[4];
          target.focus();
          const key = focusKey();
          renderTrains(moved, alerts);
          const keyed = opens().find((b) => b.dataset.focusKey === key);
          const hiddenRow = keyed.parentNode.parentNode.hasAttribute("hidden");
          refocus(key, fallback);
          return { hiddenRow, id: document.activeElement.id || null, onReused: document.activeElement === target,
                   onKeyed: document.activeElement === keyed };
        };
        console.log(JSON.stringify({ withHeading: trial("trains-heading"), without: trial(null) }));
    """)
    assert found["withHeading"] == {"hiddenRow": True, "id": "trains-heading", "onReused": False, "onKeyed": False}
    assert found["without"]["hiddenRow"] is True
    assert found["without"]["onReused"] is False and found["without"]["onKeyed"] is False


@needs_node
def test_split_flap_tiles_stay_put_while_their_words_are_the_same():
    found = run_js("""
        document.documentElement = { dataset: { theme: "flap" } };
    """ + _boards() + """
        const tiles = () => byClass(bodyRows("trains-board")[0], "flap-tiles");
        const before = tiles();
        renderTrains(snapshot, alerts);
        const kept = tiles().length === before.length && tiles().every((el, i) => el === before[i]);
        const changed = structuredClone(snapshot);
        changed.trains.rows[0].destination = "Hadfield";
        renderTrains(changed, alerts);
        const dest = byClass(bodyRows("trains-board")[0], "dest")[0];
        console.log(JSON.stringify({ kept, tiles: before.length > 0, said: said(dest), text: dest.dataset.flapText }));
    """)
    assert found == {"kept": True, "tiles": True, "said": "Hadfield", "text": "Hadfield"}


@needs_node
def test_five_rows_show_then_show_later_departures():
    found = run_js(_boards() + """
        const state = (id) => bodyRows(id).map((tr) => tr.hasAttribute("hidden"));
        const more = (id) => byClass(board(id), "more")[0];
        const button = (id) => [said(more(id)), more(id).getAttribute("aria-expanded"), more(id).getAttribute("aria-controls")];
        const before = { trains: state("trains-board"), buses: state("buses-board"), button: button("trains-board"),
                         table: elements(board("trains-board")).find((el) => el.nodeName === "TABLE").id };
        toggleMore(more("trains-board"));
        const opened = [bodyRows("trains-board").map((tr) => tr.hidden !== false && tr.hasAttribute("hidden")),
                        more("trains-board").getAttribute("aria-expanded")];
        renderTrains(snapshot, alerts);  // a new snapshot keeps them open
        console.log(JSON.stringify({ before, opened, redrawn: [state("trains-board"), button("trains-board")[1]] }));
    """)
    before = found["before"]
    assert before["trains"] == [False] * 5 + [True] * 5
    assert before["buses"] == [False] * 5 + [True] * 4  # one has dropped out
    assert before["button"] == ["Show later departures", "false", "trains-table"] and before["table"] == "trains-table"
    assert found["opened"] == [[False] * 10, "true"]
    assert found["redrawn"] == [[False] * 10, "true"]


@needs_node
def test_each_row_is_one_tab_stop_that_names_its_departure():
    found = run_js(_boards() + """
        const focusable = (tr) => elements(tr).filter((el) => ["BUTTON", "A", "INPUT", "SELECT", "TEXTAREA"].includes(el.nodeName)
          || (el.hasAttribute("tabindex") && el.getAttribute("tabindex") !== "-1"));
        const rows = [...bodyRows("trains-board"), ...bodyRows("buses-board")];
        console.log(JSON.stringify({
          stops: rows.map((tr) => focusable(tr).map((el) => [el.nodeName, el.dataset.action, el.dataset.focusKey === `open:${tr.dataset.id}`])),
          names: [bodyRows("trains-board")[0], bodyRows("buses-board")[0]].map((tr) => said(focusable(tr)[0])),
        }));
    """)
    assert found["stops"] == [[["BUTTON", "open", True]]] * 19
    assert found["names"] == ["More about the 07:12 to Manchester Piccadilly", "More about the 07:09 341 to Hyde Bus Station"]


@needs_node
def test_a_bus_row_is_headed_by_its_line_and_destination_only():
    # The row header is said with every cell: what is extra about the bus
    # (where it is, no tracker, its record) belongs in a cell of its own.
    found = run_js(_boards() + """
        import { markBusRows } from "./disruptions.js";
        markBusRows(snapshot, new Map(snapshot.buses.rows.map((row) => [row.id, { row, mode: "bus" }])));
        const byId = new Map(snapshot.buses.rows.map((row) => [row.id, row]));
        const head = elements(board("buses-board")).filter((el) => el.nodeName === "TH" && el.getAttribute("scope") === "col");
        console.log(JSON.stringify({
          head: head.map(said),
          rows: bodyRows("buses-board").map((tr) => {
            const th = tr.childNodes.find((el) => el.nodeName === "TH");
            const row = byId.get(tr.dataset.id);
            return [th.getAttribute("role"), said(th), `${row.line} to ${row.destination}`, shown(th),
                    elements(th).length, byClass(cell(tr, "c-dest"), "open").length];
          }),
          extras: bodyRows("buses-board").flatMap((tr) => ["where", "record", "ghost", "dis-mark"]
            .flatMap((name) => byClass(tr, name).map((el) => [name, el.parentNode.nodeName === "TH"]))),
        }));
    """)
    assert found["head"] == ["Bus", "Destination", "Stop", "Due", "Leave"]
    for role, said, expected, shown, nodes, buttons in found["rows"]:
        # "341 to Hyde Bus Station": the line once, the destination, nothing more.
        assert (role, said, buttons) == ("rowheader", expected, 1)
        assert shown == expected.split(" to ")[0] and nodes <= 3
    extras = {name for name, _ in found["extras"]}
    assert {"where", "dis-mark"} <= extras and not any(in_th for _, in_th in found["extras"])


@needs_node
def test_a_stop_without_a_letter_keeps_its_way_on_the_quiet_line(tmp_path):
    # With no letters on the signs, two Henry Streets are told apart by where
    # they go next. The name stays one line and "towards ..." joins the walk
    # on the quiet line, so a row isn't four lines tall.
    snapshot = _fixture("dashboard_snapshot.json")
    for label, towards in (("A", "Market Hall"), ("B", "Victoria Street")):
        snapshot["buses"]["stops"][label].update(letter=None, towards=towards)
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(snapshot))
    found = run_js(BOARDS % str(path) + """
        const stop = cell(bodyRows("buses-board")[0], "c-stop");
        console.log(JSON.stringify({
          name: byClass(stop, "stop").map((el) => el.textContent),
          quiet: byClass(stop, "sub").map(shown),
          said: said(stop),
        }));
    """)
    assert found["name"] == ["Henry Street"]
    assert found["quiet"] == ["towards Market Hall · 8 min walk"]
    assert found["said"] == "Henry Street, towards Market Hall, 8 min walk"


@needs_node
def test_a_stop_and_its_walk_are_kept_apart():
    found = run_js(_boards() + """
        const stop = cell(bodyRows("buses-board")[0], "c-stop");
        const sep = byClass(stop, "walk-sep")[0];
        console.log(JSON.stringify([said(stop), sep.getAttribute("aria-hidden"), sep.textContent]));
    """)
    assert found == ["Henry Street A, 8 min walk", "true", " · "]
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    # A real node, not generated content with alt text, which older browsers don't read.
    assert "::before { content: \" · \"" not in css
    assert re.search(r"\n\.walk-sep\s*\{\s*display:\s*none;", css)
    assert re.search(r"table\.board \.c-stop \.walk-sep\s*\{\s*display:\s*inline;", css)


@needs_node
def test_a_bus_row_with_a_disruption_in_force_links_to_it():
    found = run_js(_boards() + """
        import { markBusRows } from "./disruptions.js";
        const rowsById = new Map(snapshot.buses.rows.map((row) => [row.id, { row, mode: "bus" }]));
        markBusRows(snapshot, rowsById);
        console.log(JSON.stringify(bodyRows("buses-board").flatMap((tr) => byClass(tr, "dis-mark").map((a) =>
          [a.parentNode.getAttribute("class"), a.getAttribute("href").startsWith("#disruption-"), shown(a)]))));
    """)
    # Under the destination, where the narrow layout has room for it.
    assert found and all(mark == ["c-dest", True, "Disruption"] for mark in found)


@needs_node
def test_a_timetable_only_bus_shows_its_clock_time_never_minutes():
    found = run_js(_boards() + """
        import { dueText } from "./board.js";
        const byId = new Map(snapshot.buses.rows.map((row) => [row.id, row]));
        console.log(JSON.stringify({
          rows: bodyRows("buses-board").map((tr) => {
            const due = cell(tr, "c-due");
            return [byId.get(tr.dataset.id).live, byId.get(tr.dataset.id).scheduled, shown(due), said(due),
                    byClass(due, "due").length, said(cell(tr, "c-stop"))];
          }),
          words: [dueText(30_000), dueText(-5_000), dueText(4 * 60_000 + 59_000)],
        }));
    """)
    rows = found["rows"]
    # The 07:09 is live and 2 min late: it counts down from 07:11, the time the
    # tracker gives, with a quiet mark (an icon) that screen readers hear as "live".
    assert rows[0][2:] == ["9 min", "9 min, live, expected 07:11", 1, "Henry Street A, 8 min walk"]
    for live, scheduled, shown, spoken, minutes, _ in rows:
        if live:
            assert minutes == 1 and "sched." not in shown and ", live, " in spoken
        else:
            assert minutes == 0 and shown == f"{scheduled}sched." and spoken == f"{scheduled}, timetable only"
    assert any(not r[0] for r in rows) and any(r[0] for r in rows)
    assert found["words"] == ["Due", "Due", "4 min"]


@needs_node
def test_a_record_shows_in_the_row_only_when_it_is_notable():
    from twobells.dashboard.history import Stats, phrase

    def said(late, cancelled, days, day_type="weekday"):
        return phrase(Stats(days, late, cancelled, 0, days - late - cancelled, 5.0 if late else None, 9), day_type)

    phrases = [said(4, 0, 10), said(3, 0, 10), said(3, 0, 8), said(0, 2, 10), said(0, 3, 9, "saturday"),
               said(3, 1, 10, "sunday"), said(0, 0, 10), said(2, 0, 3), None]
    found = run_js(f"""
        import {{ recordNote }} from "./board.js";
        console.log(JSON.stringify({json.dumps(phrases)}.map(recordNote)));
    """)
    assert found == ["Often late: 4 of 10", "", "Often late: 3 of 8", "", "Often cancelled: 3 of 9",
                     "Often late or cancelled: 4 of 10", "", "", ""]


# Where the train is along its journey: the stops before this station (0, 1),
# this station (2), and the stops after (3, 4).
BEFORE = '[{ name: "Hadfield" }, { name: "Dinting" }]'
AFTER = '[{ name: "Broadbottom" }, { name: "Manchester Piccadilly" }]'
STRIP = '["Dinting", "Glossop", "Broadbottom"]'  # the strip starts one stop before this station


@needs_node
@pytest.mark.parametrize(
    "train_at, before, place",
    [
        (1, BEFORE, {"at": 2}),  # at this station
        (0, BEFORE, {"at": 1}),
        (0.5, BEFORE, {"gap": 1, "part": 0.5}),  # between Dinting and here
        (1.25, BEFORE, {"gap": 2, "part": 0.25}),
        (0.01, BEFORE, {"at": 1}),  # as good as at a stop
        (0.99, BEFORE, {"at": 2}),
        (-3, BEFORE, {"at": 1}),  # off the strip: held to its ends
        (9, BEFORE, {"at": 3}),
        (None, BEFORE, None),  # not placed
        (1, '[{ name: "Dinting" }]', {"at": 1}),  # a shorter journey before: the strip lines up on this station
        (0, "[]", None),  # the strip's first stop isn't in the journey
    ],
)
def test_the_train_is_placed_on_its_journey_from_the_strip(train_at, before, place):
    train_at = "null" if train_at is None else train_at
    found = run_js(f"""
        import {{ placeOnJourney }} from "./train.js";
        const row = {{ position: {{ where: "x", strip: {{ stops: {STRIP}, yours: 1, train_at: {train_at} }} }} }};
        console.log(JSON.stringify(placeOnJourney(row, {before}, {AFTER})));
    """)
    assert found == place


@needs_node
def test_actual_times_place_the_train_when_the_strip_cannot_or_lags():
    found = run_js("""
        import { placeOnJourney } from "./train.js";
        const before = [{ name: "Hadfield", actual: "07:01" }, { name: "Dinting", actual: "07:04" }];
        const after = [{ name: "Broadbottom", actual: "07:12" }, { name: "Manchester Piccadilly" }];
        const strip = (at) => ({ position: { strip: { stops: ["Dinting", "Glossop", "Broadbottom"], yours: 1,
                                                       train_at: at } } });
        console.log(JSON.stringify([
          placeOnJourney({}, before, []),  // no strip: just past the last stop it left
          placeOnJourney(strip(0), before, after),  // the strip lags the actual times
          placeOnJourney(strip(2), before, after),  // the strip agrees with them
          placeOnJourney({}, before, [{ name: "Broadbottom", actual: "07:12" }]),  // there: at the last stop
          placeOnJourney({}, [{ name: "Hadfield" }], [{ name: "Broadbottom", cancelled: true }]),  // nothing to go on
        ]));
    """)
    assert found == [{"gap": 1, "part": 0.5}, {"gap": 3, "part": 0.5}, {"at": 3}, {"at": 3}, None]


# The departure sheet on a fake page, as index.html has it, with the history
# API answering from its fixture; and a train for it: `train(at)` is the 07:20
# from Glossop with its strip's train_at (null: not placed). `body` is the
# train's journey part, `summary` its status and facts.
SHEET = """
import { readFileSync } from "node:fs";
import { h } from "./dom.js";
import { openSheet, refreshSheet, setUpSheet } from "./sheet.js";
const HISTORY = JSON.parse(readFileSync(%r, "utf-8"));
globalThis.fetch = async () => ({
  status: 200, ok: true, json: async () => HISTORY,
  headers: { get: (name) => (name === "Content-Type" ? "application/json" : null) },
});
const dialog = h("dialog", { id: "sheet" });
dialog.showModal = () => { dialog.open = true; };
dialog.querySelector = () => ({ focus() {}, addEventListener() {} });
dialog.addEventListener = () => {};
const title = h("h2", { id: "sheet-title" });
const summary = h("div", { id: "sheet-summary" });
const remind = h("button", { id: "sheet-remind" });
const note = h("p", { id: "remind-note" });
const announceButton = h("button", { id: "sheet-announce", hidden: true }, "Announce");
const announceWords = h("p", { id: "announce-words", hidden: true });
const body = h("div", { id: "sheet-train" });
const history = h("div", { id: "history-body" });
dialog.append(title, summary, remind, note, announceButton, announceWords, body, h("div", { id: "sheet-bus" }), history);
document.body.append(dialog);
const ctx = { station: "Glossop", stops: {}, generatedMs: null };
const openTrain = (row) => openSheet({ row, mode: "train" }, null, ctx);
const refreshTrain = (rows) => refreshSheet(rows, ctx);
const train = (at) => ({
  id: "0123456789abcdef", service: "Northern", scheduled: "07:20", destination: "Manchester Piccadilly",
  origin: "Hadfield", status: "on_time", status_text: "On time",
  previous_points: [{ name: "Hadfield", scheduled: "07:14", actual: "07:14" }, { name: "Dinting", scheduled: "07:17" }],
  calling_points: [{ name: "Broadbottom", scheduled: "07:24" }, { name: "Manchester Piccadilly", scheduled: "07:50" }],
  position: { where: "Left Hadfield 07:14, on time", strip: { stops: ["Dinting", "Glossop", "Broadbottom"], yours: 1, train_at: at } },
});
const journey = () => elements(body).find((el) => el.nodeName === "OL");
const said = () => journey().childNodes.map((li) => spoken(li).replace(/\\s+/g, " ").trim());
"""


def _sheet():
    return SHEET % str(FIXTURES / "dashboard_history.json")


@needs_node
def test_the_journey_says_where_the_train_is_once():
    found = run_js(_sheet() + """
        openTrain(train(1));
        const atGlossop = said();
        openTrain(train(0.5));
        console.log(JSON.stringify([atGlossop, said()]));
    """)
    at_glossop, between = found
    assert at_glossop == [
        "07:14 Hadfield passed actual 07:14",
        "07:17 Dinting passed",
        "07:20 Glossop (this station) train here on time",
        "07:24 Broadbottom",
        "07:50 Manchester Piccadilly",
    ]
    # Between stops no tag says so, so a sentence does, with where it is.
    assert between[1] == ("07:17 Dinting passed. Train is between Dinting and Glossop "
                          "(Left Hadfield 07:14, on time).")
    assert between[2] == "07:20 Glossop (this station) next stop on time"


@needs_node
@needs_node
def test_the_sheet_shows_its_route_s_figures():
    found = run_js(_sheet() + """
        openTrain(train(1));
        await new Promise((resolve) => setTimeout(resolve, 0));
        const table = elements(history).find((el) => (el.getAttribute("class") || "").includes("measures"));
        const rows = elements(table).filter((el) => el.nodeName === "TR").map((tr) => tr.childNodes.map(spoken));
        const caption = spoken(elements(table).find((el) => el.nodeName === "CAPTION"));
        const region = table.parentNode;
        console.log(JSON.stringify({ caption, rows, region: [region.getAttribute("role"), region.getAttribute("aria-label")] }));
    """)
    assert found["caption"] == "Every train to Manchester Piccadilly"
    assert found["region"] == ["region", "Every train to Manchester Piccadilly"]
    route = _fixture("dashboard_history.json")["route"]["periods"]
    week, month = route
    # A row per measure, a column per span: narrow enough for the sheet.
    assert found["rows"] == [
        ["Measure", "Last 7 days", "Last 28 days"],
        ["Right Time at or before its time", _cell(week, "right_time"), _cell(month, "right_time")],
        ["T-3 under 3 min late", _cell(week, "within_3"), _cell(month, "within_3")],
        ["T-15 under 15 min late", _cell(week, "within_15"), _cell(month, "within_15")],
        ["Cancelled", _cell(week, "cancelled"), _cell(month, "cancelled")],
        ["Not known no time given", str(week["unknown"]), str(month["unknown"])],
        ["Days", str(week["days"]), str(month["days"])],
    ]


@needs_node
def test_a_span_without_figures_says_why_once_down_its_column():
    found = run_js("""
        import { spanRows } from "./measures.js";
        const [head, body] = spanRows("bus", 2, [[7, { enough: false, days: 2 }], [28, { enough: true, days: 3,
          counted: 4, on_time: 3, within_15: 4, unknown: 1 }]]);
        const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
        console.log(JSON.stringify([head.childNodes.map(said), body.map((tr) => tr.childNodes.map(said)),
          body[0].childNodes[1].getAttribute("rowspan")]));
    """)
    head, body, rowspan = found
    assert head == ["Measure", "Last 7 days", "Last 28 days"]
    assert body == [
        ["On time under 2 min late", "Not enough days yet", "75% (3 of 4)"],
        ["T-15 under 15 min late", "100% (4 of 4)"],
        ["No tracker not counted", "1"],
        ["Days", "3"],
    ]
    assert rowspan == "4"


@needs_node
def test_a_bus_sheet_names_its_stop_and_its_late_threshold():
    found = run_js(_sheet() + """
        import { routeCaption } from "./history.js";
        import { columns } from "./measures.js";
        console.log(JSON.stringify([
          routeCaption("bus", { label: "341 to Hyde Bus Station", stop: "A" }, { A: "Henry Street A" }),
          routeCaption("bus", { label: "341 to Hyde Bus Station", stop: "C" }, { A: "Henry Street A" }),
          routeCaption("bus", { label: "341 to Hyde", stop: "constructor" }, {}),
          columns("bus", 4).map(([key, heading, sub]) => `${key}:${heading}:${sub}`),
          columns("bus", "4").map(([, , sub]) => sub)[0],
          routeCaption("train", { label: "Manchester Piccadilly" }),
          routeCaption("train", { label: "Manchester Piccadilly (replacement bus)" }),
          routeCaption("train", { label: "Ryde Pier Head (ferry)" }),
        ]));
    """)
    assert found == [
        "Every 341 to Hyde Bus Station from Henry Street A",
        "Every 341 to Hyde Bus Station from stop C",
        "Every 341 to Hyde from stop constructor",
        ["on_time:On time:under 4 min late", "within_15:T-15:under 15 min late"],
        "under 2 min late",  # not a whole number from the feed: the default
        "Every train to Manchester Piccadilly",
        "Every replacement bus to Manchester Piccadilly",
        "Every ferry to Ryde Pier Head",
    ]


@needs_node
def test_a_new_snapshot_updates_the_open_sheet_in_place():
    # Rebuilding it would move a screen reader's place: what's there stays,
    # and only what changed is changed.
    found = run_js(_sheet() + """
        openTrain(train(0.5));
        const now = () => [...summary.childNodes, ...body.childNodes];
        const parts = now();
        const items = [...journey().childNodes];
        const first = elements(items[0]);
        const was = { part: items[1].style.getPropertyValue("--part"), said: said() };
        const moved = { ...train(1), delay_reason: "A late crew" };
        refreshTrain(new Map([[moved.id, { row: moved, mode: "train" }]]));
        console.log(JSON.stringify({
          was,
          now: said(),
          part: items[1].style.getPropertyValue("--part"),
          sameParts: parts.filter((node) => now().includes(node)).length,
          parts: parts.length,
          partsNow: now().length,
          sameItems: journey().childNodes.every((li, i) => li === items[i]),
          firstKept: elements(journey().childNodes[0]).every((el, i) => el === first[i]),
          reasons: byClass(summary, "reason").map((p) => [p.hasAttribute("hidden"), spoken(p)]),
        }));
    """)
    assert found["was"]["part"] == "0.500" and found["part"] == ""
    assert found["was"]["said"][1].startswith("07:17 Dinting passed. Train is between")
    assert found["now"][1:3] == ["07:17 Dinting passed", "07:20 Glossop (this station) train here on time"]
    assert found["sameItems"] and found["firstKept"]
    # The delay reason has its place kept for it, so nothing after it moves.
    assert found["sameParts"] == found["parts"] == found["partsNow"]
    assert found["reasons"] == [[True, ""], [False, "A late crew"]]


@needs_node
def test_patch_keeps_matching_nodes_and_replaces_the_rest():
    found = run_js("""
        import { h, patch } from "./dom.js";
        const el = h("div", {}, h("p", { class: "a", title: "old" }, "one"), h("span", {}, "two"), h("em", {}, "three"));
        const [p, span] = el.childNodes;
        const text = p.firstChild;
        patch(el, h("p", { class: "b" }, "uno"), h("ul", {}, "dos"));
        console.log(JSON.stringify([
          el.childNodes[0] === p, p.firstChild === text, text.nodeValue,
          p.getAttribute("class"), p.hasAttribute("title"),
          el.childNodes[1] !== span, el.childNodes[1].nodeName, el.childNodes.length,
        ]));
    """)
    assert found == [True, True, "uno", "b", False, True, "UL", 2]


@needs_node
def test_the_sheet_and_reminders_call_a_replacement_bus_one():
    found = run_js(_sheet() + """
        import { describe } from "./alerts.js";
        const bus = { ...train(1), replacement_bus: true, platform: null };
        openTrain(bus);
        const facts = elements(summary).filter((el) => el.nodeName === "DD" || el.nodeName === "DT").map(spoken);
        const words = byClass(summary, "replacement").map((el) => [spoken(el), el.hasAttribute("hidden")]);
        const busTitle = spoken(title);
        openTrain({ ...train(1), platform: "2" });
        console.log(JSON.stringify({
          title: busTitle, facts, words, describe: describe(bus, "train"),
          train: [spoken(title), byClass(summary, "replacement").map((el) => el.hasAttribute("hidden")),
                  describe({ ...train(1), platform: "2" }, "train")],
        }));
    """)
    assert found["title"] == "07:20 replacement bus to Manchester Piccadilly"
    assert found["words"] == [["Replacement bus, running in place of the train", False]]
    platform = found["facts"].index("Platform")
    assert found["facts"][platform + 1] == "Bus"
    assert found["describe"] == "the 07:20 replacement bus to Manchester Piccadilly"
    assert found["train"] == ["07:20 to Manchester Piccadilly", [True],
                              "the 07:20 train to Manchester Piccadilly, platform 2"]


@needs_node
def test_the_sheet_and_reminders_call_a_ferry_one():
    found = run_js(_sheet() + """
        import { describe } from "./alerts.js";
        const ferry = { ...train(1), ferry: true, platform: null, usual_platform: "1", destination: "Ryde Pier Head",
                        formation: { coaches: [], loading_text: null, detach_text: "Front coaches detach here",
                                     reverse: false } };
        openTrain(ferry);
        const facts = elements(summary).filter((el) => el.nodeName === "DD" || el.nodeName === "DT").map(spoken);
        const words = byClass(summary, "replacement").map((el) => el.hasAttribute("hidden"));
        console.log(JSON.stringify({ title: spoken(title), facts, words, describe: describe(ferry, "train") }));
    """)
    assert found["title"] == "07:20 ferry to Ryde Pier Head"
    platform = found["facts"].index("Platform")
    assert found["facts"][platform + 1] == "Ferry"
    assert "Usually" not in found["facts"] and "Coaches" not in found["facts"]
    assert found["words"] == [True]
    assert found["describe"] == "the 07:20 ferry to Ryde Pier Head"


FORMATION_ROW = """
const coach = (number, cls, toilet, loading, busy, out = false) =>
  ({ number, class: cls, toilet, toilet_out_of_order: out, loading, busy });
const formed = (formation) => ({ ...train(1), length: 3, formation });
const coachList = () => elements(body).find((el) => el.nodeName === "OL" && el.getAttribute("class") === "formation");
const coachesSaid = () => coachList().childNodes.map((li) => spoken(li).replace(/\\s+/g, " ").trim());
const headings = () => elements(body).filter((el) => el.nodeName === "H3").map(spoken);
const notes = () => byClass(body, "formation-note").map(spoken);
"""


@needs_node
def test_the_sheet_lists_a_train_s_coaches_from_the_front_in_words():
    found = run_js(_sheet() + FORMATION_ROW + """
        openTrain(formed({
          coaches: [coach("1", "first", null, 80, "Very busy"), coach("2", "standard", "accessible", 50, "Busy"),
                    coach("3", "standard", "standard", 10, "Quiet", true)],
          loading_text: "Quietest at the back", detach_text: "Front 1 coach detaches here", reverse: true,
        }));
        const list = coachList();
        console.log(JSON.stringify({
          headings: headings(), notes: notes(), said: coachesSaid(), role: list.getAttribute("role"),
          first: list.childNodes.map((li) => li.getAttribute("class")),
          bars: byClass(list, "coach-load").map((el) => [el.getAttribute("aria-hidden"), el.style.getPropertyValue("--load")]),
          front: byClass(body, "formation-front").map(spoken),
        }));
    """)
    assert found["headings"] == ["Coaches", "Where it is now", "Journey"]
    assert found["notes"] == ["Front 1 coach detaches here",
                              "Running in reverse formation, the other way round from usual", "Quietest at the back"]
    assert found["front"] == ["Front of the train first"]
    # A list a screen reader counts, each coach said in full; the bars and
    # the boxes only back the words up.
    assert found["role"] == "list"
    assert found["said"] == [
        "Coach 1: First Class, very busy",
        "Coach 2: Standard, accessible toilet, busy",
        "Coach 3: Standard, toilet out of order, quiet",
    ]
    assert found["first"] == ["coach coach-first", "coach", "coach"]
    assert found["bars"] == [["true", "0.80"], ["true", "0.50"], ["true", "0.10"]]


@needs_node
def test_a_train_darwin_says_nothing_of_keeps_its_coach_count_alone():
    found = run_js(_sheet() + FORMATION_ROW + """
        openTrain({ ...train(1), length: 3, formation: null });
        const facts = elements(summary).filter((el) => el.nodeName === "DD" || el.nodeName === "DT").map(spoken);
        const none = { headings: headings(), list: !!coachList(), facts };
        openTrain(formed({ coaches: [], loading_text: null, detach_text: "Front coaches detach here", reverse: false }));
        const wordsOnly = { headings: headings(), notes: notes(), list: !!coachList() };
        openTrain({ ...formed({ coaches: [coach("1", "first", null, 10, "Quiet")], loading_text: null,
                                detach_text: null, reverse: false }), replacement_bus: true });
        console.log(JSON.stringify({ none, wordsOnly, bus: headings() }));
    """)
    assert found["none"]["headings"] == ["Where it is now", "Journey"] and not found["none"]["list"]
    coaches = found["none"]["facts"].index("Coaches")
    assert found["none"]["facts"][coaches + 1] == "3 coaches"
    assert found["wordsOnly"] == {"headings": ["Coaches", "Where it is now", "Journey"],
                                  "notes": ["Front coaches detach here"], "list": False}
    assert found["bus"] == ["Where it is now", "Journey"]


@needs_node
def test_odd_coach_values_never_reach_the_sheet():
    found = run_js(_sheet() + FORMATION_ROW + """
        openTrain(formed({
          coaches: [coach("<b>", "constructor", "__proto__", 500, 7), coach(null, null, null, null, null), "x", null],
          loading_text: 3, detach_text: ["x"], reverse: "yes",
        }));
        console.log(JSON.stringify({
          said: coachesSaid(), notes: notes(),
          bars: byClass(coachList(), "coach-load").length,
        }));
    """)
    assert found["said"] == ["Coach <b>", "Coach"]
    assert found["notes"] == []
    assert found["bars"] == 0


@needs_node
def test_the_sheet_says_a_changed_platform_the_usual_one_and_the_via():
    found = run_js(_sheet() + """
        const facts = () => elements(summary).filter((el) => el.nodeName === "DD" || el.nodeName === "DT").map(spoken);
        openTrain({ ...train(1), platform: "2", platform_changed: true, usual_platform: "1", via: "via Guide Bridge" });
        const changed = [spoken(title), facts()];
        openTrain({ ...train(1), platform: "1", usual_platform: "1" });
        const usual = facts();
        openTrain({ ...train(1), platform: "1" });
        const unknown = facts();
        openTrain({ ...train(1), replacement_bus: true, platform: null, usual_platform: "1" });
        console.log(JSON.stringify({ changed, usual, unknown, bus: facts() }));
    """)
    title, facts = found["changed"]
    assert title == "07:20 to Manchester Piccadilly via Guide Bridge"
    platform = facts.index("Platform")
    assert facts[platform:platform + 4] == ["Platform", "2 (changed)", "Usually", "Platform 1"]
    usual = found["usual"]
    assert usual[usual.index("Platform"):usual.index("Platform") + 4] == ["Platform", "1", "Usually", "Platform 1"]
    # Without a few days of history, or for a replacement bus, nothing is said.
    assert "Usually" not in found["unknown"] and "Usually" not in found["bus"]


@needs_node
def test_a_changed_platform_is_announced_once():
    found = run_js(ANNOUNCEMENT_TIMERS + """
        import { noteSnapshot } from "./live.js";
        const live = document.createElement("div");
        live.setAttribute("id", "live");
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const snapshot = { generated_at: "2026-10-10T07:00:00+01:00", disruptions: { status: {}, items: [] } };
        const row = (id, platform, changed, extra = {}) => ({
          id, scheduled: "07:12", destination: "Manchester Piccadilly", status: "on_time",
          platform, platform_changed: changed, ...extra,
        });
        const rows = (...list) => new Map(list.map((r) => [r.id, { row: r, mode: "train" }]));
        // Changed already when the page opens: not spoken, nor ever after.
        noteSnapshot(snapshot, rows(row("a", "1", false), row("c", "3", true)));
        noteSnapshot(snapshot, rows(row("a", "2", true), row("c", "3", true),
                                    row("d", "4", true, { scheduled: "07:42" })));
        runDue();
        const spokenOnce = live.textContent;
        // The same again, snapshot after snapshot: nothing more is queued.
        let queued = 0;
        globalThis.setTimeout = () => { queued += 1; return 1; };
        noteSnapshot(snapshot, rows(row("a", "2", true), row("c", "3", true), row("d", "4", true)));
        noteSnapshot(snapshot, rows(row("a", "2", true), row("c", "3", true), row("d", "4", true)));
        // A replacement bus is never a platform change, whatever it says.
        noteSnapshot(snapshot, rows(row("a", "2", true), row("e", null, false, { replacement_bus: true })));
        noteSnapshot(snapshot, rows(row("a", "2", true), row("e", "1", true, { replacement_bus: true })));
        // Nor a ferry.
        noteSnapshot(snapshot, rows(row("a", "2", true), row("f", "1", false, { ferry: true })));
        noteSnapshot(snapshot, rows(row("a", "2", true), row("f", "2", true, { ferry: true })));
        const repeated = queued;
        // A second change is news too.
        noteSnapshot(snapshot, rows(row("a", "3", true)));
        console.log(JSON.stringify([spokenOnce, repeated, queued]));
    """)
    assert found[0] == "The 07:12 train to Manchester Piccadilly now leaves from platform 2."
    assert found[1] == 0
    assert found[2] == 1


@needs_node
def test_a_cancelled_train_s_platform_is_never_announced():
    found = run_js(ANNOUNCEMENT_TIMERS + """
        import { noteSnapshot } from "./live.js";
        const live = document.createElement("div");
        live.setAttribute("id", "live");
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const snapshot = { generated_at: "2026-10-10T07:00:00+01:00", disruptions: { status: {}, items: [] } };
        const row = (status, platform, changed) => ({
          id: "a", scheduled: "07:12", destination: "Manchester Piccadilly", status, platform, platform_changed: changed,
        });
        const rows = (r) => new Map([[r.id, { row: r, mode: "train" }]]);
        noteSnapshot(snapshot, rows(row("on_time", "1", false)));
        // An older server, or a stale mark: cancelled on another platform is still only cancelled.
        noteSnapshot(snapshot, rows(row("cancelled", "2", true)));
        runDue();
        console.log(JSON.stringify(live.textContent));
    """)
    assert found == "The 07:12 train to Manchester Piccadilly is now cancelled."


@needs_node
def test_the_open_sheet_says_when_its_train_has_gone():
    found = run_js(_sheet() + """
        openTrain(train(1));
        refreshTrain(new Map());
        const gone = [spoken(summary), body.childNodes.length, remind.hidden];
        openTrain(train(1));
        console.log(JSON.stringify([gone, said().length]));
    """)
    assert found == [["This train has left the board.", 0, True], 5]


@needs_node
def test_the_focus_stays_in_the_sheet_when_its_departure_leaves_the_board():
    found = run_js(_sheet() + """
        openTrain({ ...train(1), leave_at: "2026-10-10T07:10:00+01:00" });
        remind.focus();
        refreshTrain(new Map());
        console.log(JSON.stringify([remind.hidden, document.activeElement === title]));
    """)
    assert found == [True, True]


@needs_node
def test_the_history_never_reads_inherited_keys_as_words():
    found = run_js(_sheet() + """
        HISTORY.day_type = "constructor";
        HISTORY.days = HISTORY.days.map((d) => ({ ...d, status: "toString" }));
        openTrain(train(1));
        await new Promise((resolve) => setTimeout(resolve, 0));
        const caption = elements(history).filter((el) => el.nodeName === "CAPTION").at(-1);
        console.log(JSON.stringify([spoken(caption), byClass(history, "badge-text").map((el) => el.textContent)[0]]));
    """)
    assert found[0].endswith(" days, newest first") and found[1] == "Unknown"


@needs_node
def test_the_history_shows_every_day_the_setting_keeps():
    # history_days goes up to 3650 and the server sends at most that many:
    # all are shown, not just 90, and no more than the setting's most.
    from twobells.dashboard.config import _MAX_HISTORY_DAYS

    script = """
        const day = HISTORY.days[0];
        HISTORY.days = Array.from({ length: %d }, () => ({ ...day }));
        openTrain(train(1));
        await new Promise((resolve) => setTimeout(resolve, 0));
        const table = elements(history).filter((el) => el.nodeName === "TABLE").at(-1);
        const caption = elements(table).find((el) => el.nodeName === "CAPTION");
        console.log(JSON.stringify([elements(table).filter((el) => el.nodeName === "TR").length, spoken(caption)]));
    """
    assert run_js(_sheet() + script % 400) == [400 + 1, "The last 400 weekdays, newest first"]  # and the header row
    assert run_js(_sheet() + script % (_MAX_HISTORY_DAYS + 1))[0] == _MAX_HISTORY_DAYS + 1


@needs_node
def test_the_sheet_holds_the_history_and_remind_me():
    # One sheet, not three dialogs: the punctuality loads into it on opening,
    # and Remind me is in it, saying honestly that on the LAN's plain http the
    # reminder can only show on the page.
    found = run_js(_sheet() + """
        setUpSheet(() => {});
        const row = { ...train(1), leave_at: "2026-10-10T07:10:00+01:00", scheduled_at: "2026-10-10T07:20:00+01:00" };
        openTrain(row);
        const before = [remind.hidden, remind.getAttribute("aria-pressed"), spoken(remind), spoken(note)];
        await new Promise((resolve) => setTimeout(resolve, 0));
        const phrase = byClass(history, "phrase").map(spoken);
        const table = elements(history).filter((el) => el.nodeName === "TABLE").at(-1);
        const days = elements(table).filter((el) => el.nodeName === "TR").length;
        const click = remind.listeners.find(([type]) => type === "click")[1];
        click();
        const on = remind.getAttribute("aria-pressed");
        click();
        const off = remind.getAttribute("aria-pressed");
        openTrain({ ...row, status: "cancelled", leave_at: null });
        console.log(JSON.stringify({
          title: spoken(title), before, on, off, phrase, days, cancelled: [remind.hidden, spoken(note)],
        }));
    """)
    assert found["title"] == "07:20 to Manchester Piccadilly"
    assert found["before"] == [False, "false", "Remind me", "The reminder shows only on this page, while it is open."]
    assert (found["on"], found["off"]) == ("true", "false")
    history = _fixture("dashboard_history.json")
    assert found["phrase"] == [history["phrase"]]
    assert found["days"] == len(history["days"]) + 1  # and the header row
    # A cancelled train has nothing to leave for, so no reminder.
    assert found["cancelled"] == [True, ""]


# --- The Performance page ---


# The page's parts on a fake document, and its report from the fixture.
# `tables(key)` reads each of a section's tables as rows of cells, as said.
PERFORMANCE_PAGE = """
import { readFileSync } from "node:fs";
import { h } from "./dom.js";
import { renderReport } from "./performance.js";
const REPORT = JSON.parse(readFileSync(%r, "utf-8"));
const part = (key) => h("section", { id: `perf-${key}`, hidden: true }, h("div", { id: `perf-${key}-body` }));
document.body.append(h("h1", { id: "title" }), h("p", { id: "perf-status" }), part("trains"), part("buses"),
  part("repay"), h("span", { id: "perf-bus-late" }, "2 minutes"));
const $ = (id) => document.getElementById(id);
const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
const tables = (key) => elements($(`perf-${key}-body`)).filter((el) => el.nodeName === "TABLE")
  .map((table) => elements(table).filter((el) => el.nodeName === "TR").map((tr) => tr.childNodes.map(said)));
const names = { A: "Henry Street A", B: "Henry Street B" };
"""


def _performance_page():
    return PERFORMANCE_PAGE % str(FIXTURES / "dashboard_performance.json")


def _cell(period, key):
    return f"{round(100 * period[key] / period['counted'])}% ({period[key]} of {period['counted']})"


@needs_node
def test_the_performance_page_lists_the_measures_route_by_route():
    found = run_js(_performance_page() + """
        renderReport(REPORT, names);
        const headings = elements($("perf-trains-body")).filter((el) => el.nodeName === "H3").map(said);
        const regions = elements($("perf-trains-body")).filter((el) => el.getAttribute("role") === "region")
          .map((el) => el.getAttribute("aria-label"));
        console.log(JSON.stringify({
          status: said($("perf-status")), shown: [$("perf-trains").hidden, $("perf-buses").hidden],
          headings, regions, trains: tables("trains"), buses: tables("buses"), late: said($("perf-bus-late")),
        }));
    """)
    report = _fixture("dashboard_performance.json")
    assert found["status"] == "Figures at 07:01."
    assert found["shown"] == [False, False]
    assert found["headings"] == ["Last 7 days", "Last 28 days"]
    assert found["regions"] == ["Last 7 days, trains", "Last 28 days, trains"]
    week = found["trains"][0]
    assert week[0] == ["Route", "Right Time at or before its time", "T-3 under 3 min late", "T-15 under 15 min late",
                       "Cancelled", "Not known no time given", "Days"]
    total = report["trains"]["all"]["periods"][0]
    assert week[1] == ["All trains", _cell(total, "right_time"), _cell(total, "within_3"), _cell(total, "within_15"),
                       _cell(total, "cancelled"), str(total["unknown"]), str(total["days"])]
    # Routes by name; one with too few days says so, in one cell across the row.
    assert week[2] == ["Hadfield", "Not enough days yet"]
    manchester = report["trains"]["routes"][1]["periods"][0]
    assert week[3][:2] == ["Manchester Piccadilly", _cell(manchester, "right_time")]
    # Buses: on time by the bus late threshold, and no cancellations; each route says its stop.
    week, month = found["buses"]
    assert week[0] == ["Route", "On time under 2 min late", "T-15 under 15 min late", "No tracker not counted", "Days"]
    assert [row[0] for row in week[1:]] == ["All buses", "237 to Ashton Bus Station from Henry Street B",
                                            "341 to Hyde Bus Station from Henry Street A",
                                            "61 to Buxton Market Place from Henry Street A"]
    assert week[4][1:] == ["Not enough days yet"]
    buxton = report["buses"]["routes"][2]["periods"][1]
    assert month[4][1:] == [_cell(buxton, "on_time"), _cell(buxton, "within_15"), str(buxton["unknown"]), "3"]
    assert found["late"] == "2 minutes"


@needs_node
def test_the_performance_page_says_when_there_is_nothing_to_show():
    found = run_js(_performance_page() + """
        renderReport(null);
        const none = said($("perf-status"));
        const empty = structuredClone(REPORT);
        for (const key of ["trains", "buses"]) {
          empty[key].routes = [];
          for (const p of empty[key].all.periods) Object.assign(p, { days: 0, counted: 0, enough: false });
        }
        empty.buses.late_minutes = 1;
        renderReport(empty);
        console.log(JSON.stringify([none, said($("perf-trains-body")), said($("perf-buses-body")),
          said($("perf-bus-late"))]));
    """)
    assert found == [
        "There's no punctuality history yet. It starts once the dashboard has seen departures leave.",
        "No trains recorded in the last 28 days.",
        "No buses recorded in the last 28 days.",
        "1 minute",
    ]


@needs_node
def test_the_performance_page_never_trusts_the_report():
    # Feed words never reach a lookup's inherited keys, nor any count past
    # what was counted; times nobody knows say so rather than "NaN%".
    found = run_js(_performance_page() + """
        const odd = structuredClone(REPORT);
        const route = odd.buses.routes[0];
        route.stop = "constructor";
        route.label = "<b>341</b>";
        Object.assign(route.periods[0], { right_time: 99, on_time: 500, within_15: -4, counted: 10, unknown: "x" });
        odd.trains.routes[0].periods[0] = { span: 7, enough: true, days: 3, counted: 0, unknown: 4 };
        odd.trains.routes.push("not a route", { label: "" });
        renderReport(odd, names);
        console.log(JSON.stringify({ buses: tables("buses")[0][2], trains: tables("trains")[0].slice(2) }));
    """)
    assert found["buses"] == ["<b>341</b> from Stop constructor", "100% (10 of 10)", "0% (0 of 10)", "0", "6"]
    assert found["trains"][0] == ["Hadfield", "No times known yet"]
    assert len(found["trains"]) == 2  # nothing drawn for the rows that aren't routes


@needs_node
def test_the_performance_page_lists_the_delay_repay_trains():
    found = run_js(_performance_page() + """
        renderReport(REPORT, names);
        const body = $("perf-repay-body");
        const link = elements(body).find((el) => el.nodeName === "A");
        console.log(JSON.stringify({
          hidden: $("perf-repay").hidden, said: said(body.childNodes[0]), rows: tables("repay"),
          link: [link.getAttribute("href"), link.getAttribute("rel"), said(link)],
          region: elements(body).find((el) => el.getAttribute("role") === "region").getAttribute("aria-label"),
        }));
    """)
    assert found["hidden"] is False
    assert found["said"] == ("Trains that reached Manchester Piccadilly 15 or more minutes late in the last 28 days. "
                             "Claim from the company you travelled with: National Rail's compensation page links to "
                             "each one's Delay Repay.")
    assert found["link"] == ["https://www.nationalrail.co.uk/help-and-assistance/compensation-and-refunds/",
                             "noopener noreferrer", "National Rail's compensation page"]
    assert found["region"] == "Trains 15 or more minutes late at Manchester Piccadilly"
    [rows] = found["rows"]
    assert rows == [
        ["Date", "Train", "Booked", "Arrived", "Late", "Delay Repay", "Operator"],
        ["Thu 8 Oct", "17:25 to Hadfield", "17:57", "18:31", "34 min", "30 to 59 min", "Northern"],
        ["Tue 6 Oct", "07:42 to Manchester Piccadilly", "08:14", "08:31 estimated", "17 min", "15 to 29 min",
         "Northern"],
        ["Tue 22 Sept", "23:40 to Manchester Piccadilly", "23:58", "00:16", "18 min", "15 to 29 min", "Northern"],
    ]


@needs_node
def test_the_delay_repay_bands_go_to_two_hours():
    found = run_js(_performance_page() + """
        const odd = structuredClone(REPORT);
        const good = odd.delay_repay.trains[0];
        odd.delay_repay.trains = [15, 29, 30, 59, 60, 119, 120, 300].map((late) => ({ ...good, minutes_late: late }));
        renderReport(odd, names);
        const [rows] = tables("repay");
        console.log(JSON.stringify(rows.slice(1).map((row) => row[5])));
    """)
    assert found == ["15 to 29 min", "15 to 29 min", "30 to 59 min", "30 to 59 min", "60 to 119 min",
                     "60 to 119 min", "120 min or more", "120 min or more"]


@needs_node
def test_the_delay_repay_section_says_why_it_is_off_or_empty():
    found = run_js(_performance_page() + """
        const said_with = (repay) => {
          renderReport({ ...REPORT, delay_repay: repay });
          return [$("perf-repay").hidden, said($("perf-repay-body"))];
        };
        const repay = REPORT.delay_repay;
        console.log(JSON.stringify([
          said_with({ ...repay, station: null, station_name: null, off: "no_filter", trains: [] }),
          said_with({ ...repay, station: "SHF", station_name: null, trains: [] }),
          said_with({ ...repay, off: "no_details_key", trains: [] }),
          (() => {
            const link = elements($("perf-repay-body")).find((el) => el.nodeName === "A");
            return [link.getAttribute("href"), link.getAttribute("rel")];
          })(),
          said_with({ ...repay, station: null, off: "no_trains", trains: [] })[0],
          said_with(undefined)[0],
        ]));
    """)
    assert found == [
        [False, "Delay Repay needs to know where your journeys end. Set Only trains calling at on the Trains and "
                "buses settings page, and the dashboard starts noting when your trains get there."],
        [False, "No train reached SHF 15 or more minutes late in the last 28 days."],
        [False, "Delay Repay needs a Service Details key, to follow each train to Manchester Piccadilly after it "
                "leaves your station. Add one on the Keys settings page: how to get a Service Details key."],
        ["https://github.com/acornelissen/twobells/blob/main/docs/keys.md#rail-data-marketplace-service-details",
         "noopener noreferrer"],
        True,
        True,
    ]


@needs_node
def test_the_delay_repay_section_never_trusts_the_report():
    found = run_js(_performance_page() + """
        const odd = structuredClone(REPORT);
        const good = odd.delay_repay.trains[0];
        odd.delay_repay.station_name = "<b>Manchester</b>";
        odd.delay_repay.trains = [
          { ...good, destination: "<img src=x>", operator: 7 },
          { ...good, minutes_late: 9 }, { ...good, minutes_late: "34" }, { ...good, booked: "25:00" },
          { ...good, day: "yesterday" }, { ...good, scheduled: null }, "not a train", null,
          ...Array.from({ length: 120 }, () => good),
        ];
        renderReport(odd, names);
        const [rows] = tables("repay");
        console.log(JSON.stringify({ first: rows[1], count: rows.length - 1, said: said($("perf-repay-body").childNodes[0]) }));
    """)
    assert found["first"] == ["Thu 8 Oct", "17:25 to <img src=x>", "17:57", "18:31", "34 min", "30 to 59 min", ""]
    assert found["count"] == 100
    assert found["said"].startswith("Trains that reached <b>Manchester</b> 15 or more")


@needs_node
def test_percentages_are_never_rounded_to_all_or_none():
    found = run_js("""
        import { percent } from "./measures.js";
        console.log(JSON.stringify([percent(199, 200), percent(1, 300), percent(0, 5), percent(5, 5), percent(31, 50),
          percent(1, 0)]));
    """)
    assert found == ["99%", "1%", "0%", "100%", "62%", ""]


# --- Next to catch ---


# The hero on a fake page, with the live region. The clock starts at 07:00:00
# and `clock("07:01:30")` moves it on (never back); it doesn't move by itself. `bus(n, scheduled, leave)`
# and `train(...)` make rows; `rows(...)` indexes them as main.js does; `draw`
# renders the hero with your stops' names and `rain`. `announced` collects
# every announcement the live region makes.
HERO = """
import { h } from "./dom.js";
import { observe } from "./time.js";
import { renderHero, setUpHero } from "./hero.js";
const p = (id) => h("p", { id });
const hero = h("section", { id: "leave" }, h("h2", { id: "leave-heading" }), p("leave-time"), p("leave-what"),
  p("leave-sure"), p("leave-then"), p("leave-rain"), h("button", { id: "leave-remind" }), p("notify-note"));
const stand = h("section", { id: "now", hidden: true }, h("h2", { id: "now-heading" }), p("now-clock"), p("now-date"),
  h("div", { id: "now-weather" }), p("now-rain"));
const live = h("div", { id: "live" });
document.body.append(hero, stand, live);
const announced = [];
globalThis.requestAnimationFrame = (fn) => { fn(); announced.push(live.textContent); };
const at = (hms) => `2026-10-10T${hms}+01:00`;
// The page's clock stands still between moves, so a time on a whole minute
// stays on it (real milliseconds passing would make 10 min read as 9).
const stopped = Date.now();
Date.now = () => stopped;
const clock = (hms) => observe(Date.parse(at(hms)));
clock("07:00:00");
const id = (n) => String(n).padStart(16, "0");
const bus = (n, scheduled, leave, extra = {}) => ({
  id: id(n), scheduled, line: "237", destination: "Ashton-under-Lyne Interchange", stop: "A", walk_min: 5,
  leave_at: leave && at(`${leave}:00`), scheduled_at: at(`${scheduled}:00`), status: "unknown", live: false,
  ghost: false, ...extra,
});
const train = (n, scheduled, leave, extra = {}) => ({
  id: id(n), scheduled, destination: "Manchester Piccadilly", platform: "1", walk_min: 12,
  leave_at: leave && at(`${leave}:00`), scheduled_at: at(`${scheduled}:00`), status: "on_time", ...extra,
});
const rows = (...list) => new Map(list.map((row) => [row.id, { row, mode: "platform" in row ? "train" : "bus" }]));
const ctx = { stops: { A: "Henry Street A" }, rain: "" };
const draw = (map, more = {}) => renderHero(map, { ...ctx, ...more });
const $ = (name) => document.getElementById(name);
// What shows on screen (skipping what only screen readers get) and what is said.
const shown = (el) => (el.nodeType === 3 ? el.nodeValue
  : (el.getAttribute("class") || "").split(" ").includes("vh") ? "" : el.childNodes.map(shown).join(""));
const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
"""


@needs_node
def test_countdowns_over_an_hour_are_split_into_days_hours_and_minutes():
    found = run_js(_boards() + """
        import { dueText } from "./board.js";
        import { relative, span } from "./time.js";
        const min = 60_000;
        console.log(JSON.stringify({
          spans: [0, 1, 59, 60, 61, 705, 1439, 1440, 1445, 1620, 3065].map(span),
          due: [59, 65, 120].map((m) => dueText(m * min)),
          relative: [685, 1620, -65].map((m) => relative(m * min)),
        }));
    """)
    assert found["spans"] == ["0 min", "1 min", "59 min", "1h", "1h 1m", "11h 45m", "23h 59m",
                              "1d", "1d 5m", "1d 3h", "2d 3h 5m"]
    assert found["due"] == ["59 min", "1h 5m", "2h"]
    assert found["relative"] == ["in 11h 25m", "in 1d 3h", "1h 5m ago"]


@needs_node
def test_a_row_more_than_twelve_hours_ahead_says_its_weekday():
    found = run_js(_boards() + """
        import { bookedText } from "./time.js";
        import { describe } from "./alerts.js";
        const bus = structuredClone(snapshot.buses.rows.find((row) => !row.live));
        const at = (day, time) => ({ ...bus, scheduled: time, scheduled_at: `${day}T${time}:00+01:00`,
          expected: null, expected_at: null, leave_at: null, ghost: false });
        const base = snapshot.generated_at.slice(0, 10);
        const day = (n) => new Date(Date.parse(base) + n * 86_400_000).toISOString().slice(0, 10);
        const rows = [at(day(0), "19:01"), at(day(0), "19:02"), at(day(3), "07:15")];
        const later = { ...snapshot, buses: { ...snapshot.buses, rows: [rows[2]] } };
        renderBuses(later, alerts);
        console.log(JSON.stringify({
          base, words: rows.map(bookedText), none: bookedText({ scheduled: "07:15" }),
          shown: shown(cell(bodyRows("buses-board")[0], "c-due")), alert: describe(rows[2], "bus", false),
        }));
    """)
    names = [(date.fromisoformat(found["base"]) + timedelta(days=n)).strftime("%a") for n in (0, 3)]
    # The page's time is 07:01:30.
    assert found["words"] == ["19:01", f"{names[0]} 19:02", f"{names[1]} 07:15"]
    assert found["none"] == "07:15"
    assert found["shown"] == f"{names[1]} 07:15sched."
    assert found["alert"].startswith(f"the {names[1]} 07:15 ")


@needs_node
def test_the_hero_counts_seconds_only_under_two_minutes():
    found = run_js(HERO + """
        import { leaveWords } from "./hero.js";
        const s = 1000, min = 60 * s;
        const words = [64 * min + 30 * s, 6 * min + 59 * s, 2 * min, 2 * min - 1, 113.9 * s, 61 * s, 60 * s, 5 * s]
          .map(leaveWords);
        const map = rows(bus(1, "07:20", "07:15"));
        const state = (time) => {
          clock(time);
          draw(map);
          return [shown($("leave-time")), said($("leave-time")),
                  ["soon", "now"].filter((name) => hero.classList.contains(name))];
        };
        console.log(JSON.stringify({
          words, states: ["07:05:00", "07:12:00", "07:13:07", "07:14:15", "07:14:59"].map(state),
        }));
    """)
    assert found["words"] == [
        ["Leave in 1h 4m", "Leave in 1h 4m"],
        ["Leave in 6 min", "Leave in 6 min"],  # rounded down: never more time than there is
        ["Leave in 2 min", "Leave in 2 min"],
        ["Leave in 1:59", "Leave in 1 min 59 s"],
        ["Leave in 1:53", "Leave in 1 min 53 s"],
        ["Leave in 1:01", "Leave in 1 min 1 s"],
        ["Leave now", "Leave now"],
        ["Leave now", "Leave now"],
    ]
    assert found["states"] == [
        ["Leave in 10 min", "Leave in 10 min", []],
        ["Leave in 3 min", "Leave in 3 min", ["soon"]],  # amber from 3 minutes
        ["Leave in 1:53", "Leave in 1 min 53 s", ["soon"]],
        ["Leave now", "Leave now", ["now"]],  # the last minute
        ["Leave now", "Leave now", ["now"]],
    ]


@needs_node
def test_the_hero_keeps_a_departure_as_long_as_its_row_says_go_now():
    found = run_js(HERO + """
        const map = rows(bus(1, "07:20", "07:15"), bus(2, "07:30", "07:25"));
        const state = (time) => { clock(time); draw(map); return [shown($("leave-time")), shown($("leave-what")).slice(0, 5)]; };
        console.log(JSON.stringify(["07:14:30", "07:16:00", "07:16:59", "07:17:01"].map(state)));
    """)
    assert found == [
        ["Leave now", "07:20"],
        ["Leave now", "07:20"],  # its row says "Go now" until 2 min after its leaving time
        ["Leave now", "07:20"],
        ["Leave in 7 min", "07:30"],  # then the row drops, and so does the hero
    ]


@needs_node
def test_the_hero_says_how_sure_its_departure_is():
    found = run_js(HERO + """
        const sure = (row) => { draw(rows(row)); return said($("leave-sure")); };
        console.log(JSON.stringify([
          sure(bus(1, "07:20", "07:15", { live: true, status: "on_time" })),
          sure(bus(2, "07:20", "07:15")),
          sure(bus(3, "07:20", "07:15", { ghost: true })),
          sure(train(4, "07:20", "07:08")),
          sure(train(5, "07:20", "07:08", { status: "late", expected_at: at("07:24:00") })),
        ]));
    """)
    assert found == ["Live", "Timetable only", "May not be running", "Live", "Live"]


@needs_node
def test_the_hero_names_its_departure_on_one_line():
    found = run_js(HERO + """
        const line = (row) => { draw(rows(row)); return [shown($("leave-what")), said($("leave-what"))]; };
        console.log(JSON.stringify([
          line(bus(1, "17:55", "07:15")),
          line(train(2, "18:22", "07:15")),
          line(train(3, "18:22", "07:15", { platform: null, walk_min: null })),
        ]));
    """)
    assert found == [
        ["17:55 237 Ashton-under-Lyne Interchange · Henry Street A · 5 min walk",
         "17:55 237 bus to Ashton-under-Lyne Interchange, Henry Street A, 5 min walk"],
        ["18:22 train to Manchester Piccadilly · Platform 1 · 12 min walk",
         "18:22 train to Manchester Piccadilly, Platform 1, 12 min walk"],
        ["18:22 train to Manchester Piccadilly", "18:22 train to Manchester Piccadilly"],
    ]


@needs_node
def test_then_offers_the_next_train_and_the_next_bus():
    found = run_js(HERO + """
        const then = (...list) => {
          draw(rows(...list));
          const el = $("leave-then");
          return [el.hidden === true, shown(el), said(el), shown($("leave-what")).slice(0, 5)];
        };
        console.log(JSON.stringify({
          both: then(
            train(1, "07:05", "06:55", { status: "cancelled", leave_at: null }),  // cancelled: never the one
            bus(2, "07:12", null),  // no walk time: never the one
            bus(3, "07:15", "07:10"),
            train(4, "07:25", "07:13"),
            bus(5, "07:27", "07:22", { line: "341" }),
            bus(6, "07:40", "07:35"),
            train(7, "07:55", "07:43"),
          ),
          buses: then(bus(3, "07:15", "07:10"), bus(5, "07:27", "07:22", { line: "341" }), bus(6, "07:40", "07:35")),
          trainFirst: then(train(4, "07:25", "07:13"), bus(5, "07:27", "07:22", { line: "341" })),
          none: then(bus(3, "07:15", "07:10")),
        }));
    """)
    assert found["both"] == [False, "Then: 07:25 train (leave 07:13) · 07:27 341 (leave 07:22)",
                             "Then: 07:25 train (leave 07:13), 07:27 341 bus (leave 07:22)", "07:15"]
    assert found["buses"][:2] == [False, "Then: 07:27 341 (leave 07:22)"]
    assert found["trainFirst"] == [False, "Then: 07:27 341 (leave 07:22)", "Then: 07:27 341 bus (leave 07:22)",
                                   "07:25"]
    assert found["none"][:2] == [True, ""]


@needs_node
def test_the_hero_calls_a_replacement_bus_one():
    found = run_js(HERO + """
        const replacement = { replacement_bus: true, platform: null };
        draw(rows(train(1, "07:25", "07:13", replacement), train(2, "07:55", "07:43", replacement)));
        console.log(JSON.stringify([shown($("leave-what")), shown($("leave-then"))]));
    """)
    assert found == ["07:25 replacement bus to Manchester Piccadilly · 12 min walk",
                     "Then: 07:55 replacement bus (leave 07:43)"]


@needs_node
def test_the_hero_calls_a_ferry_one():
    found = run_js(HERO + """
        const ferry = { ferry: true, platform: null };
        draw(rows(train(1, "07:25", "07:13", ferry), train(2, "07:55", "07:43", ferry)));
        console.log(JSON.stringify([shown($("leave-what")), shown($("leave-then"))]));
    """)
    assert found == ["07:25 ferry to Manchester Piccadilly · 12 min walk", "Then: 07:55 ferry (leave 07:43)"]


@needs_node
def test_a_bus_that_may_not_be_running_gives_way_to_a_live_one_soon_after():
    found = run_js(HERO + """
        import { nextCatchable } from "./hero.js";
        const ghost = bus(1, "07:15", "07:10", { ghost: true });
        const pick = (...list) => nextCatchable(rows(...list)).row.id.slice(-1);
        console.log(JSON.stringify([
          pick(ghost, bus(2, "07:19", "07:14", { live: true })),  // live, 4 min after: take it
          pick(ghost, bus(2, "07:20", "07:15", { live: true })),  // 5 min after: still
          pick(ghost, bus(2, "07:21", "07:16", { live: true })),  // 6 min after: the ghost stays
          pick(ghost, bus(2, "07:16", "07:11"), bus(3, "07:18", "07:13", { live: true })),  // timetable only doesn't count
          pick(ghost, train(4, "07:25", "07:13")),  // a train is live
          pick(bus(2, "07:15", "07:10"), bus(3, "07:16", "07:11", { live: true })),  // only a ghost gives way
          pick(ghost),
        ]));
    """)
    assert found == ["2", "2", "1", "3", "4", "2", "1"]


@needs_node
def test_the_hero_announces_a_new_departure_once_it_holds_and_never_the_countdown():
    found = run_js(ANNOUNCEMENT_TIMERS + HERO + """
        const map = rows(bus(1, "07:10", "07:05"), train(2, "07:20", "07:08"));
        draw(map);  // the first draw only notes what was there
        for (const time of ["07:01:00", "07:02:00", "07:04:30", "07:06:59"]) { clock(time); draw(map); }
        runDue();
        const ticking = [...announced];
        clock("07:07:01");  // the bus's "Go now" is over: the train is next
        draw(map);
        clock("07:07:20");
        draw(map);
        runDue();
        const early = [...announced];
        clock("07:07:31");  // it has held for 30 s
        draw(map);
        clock("07:07:40");
        draw(map);
        runDue();
        console.log(JSON.stringify({ ticking, early, after: announced, region: live.textContent,
                                     hero: said($("leave-what")) }));
    """)
    assert found["ticking"] == []
    assert found["early"] == []
    assert found["after"] == ["Next to catch is now the 07:20 train to Manchester Piccadilly."]
    assert found["region"] == "Next to catch is now the 07:20 train to Manchester Piccadilly."
    assert found["hero"].startswith("07:20 train to Manchester Piccadilly")


@needs_node
def test_the_hero_never_announces_a_departure_that_flips_back():
    # A bus whose tracker comes and goes gives way to a live one and takes the
    # place back, snapshot after snapshot: only a change that holds is spoken.
    found = run_js(ANNOUNCEMENT_TIMERS + HERO + """
        const timers = [];
        const realTimeout = globalThis.setTimeout;
        const ghostly = (ghost) => rows(bus(1, "07:40", "07:35", { ghost }), bus(2, "07:42", "07:37", { live: true }));
        const pointsAt = () => said($("leave-what")).slice(0, 5);
        const flips = [];
        draw(ghostly(false));
        // Flipping every 10 s for a minute and a half: never said.
        for (let s = 10; s <= 90; s += 10) {
          clock(`07:0${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
          draw(ghostly(s % 20 === 10));
          flips.push(pointsAt());
        }
        runDue();
        const flipping = [...announced];
        // The live bus holds for 30 s: said once.
        clock("07:02:00"); draw(ghostly(true));
        clock("07:02:31"); draw(ghostly(true));
        runDue();
        const held = [...announced];
        // The first bus comes back and holds, but its words wait their turn
        // behind the last; the live bus is back before they are spoken.
        globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
        clock("07:03:00"); draw(ghostly(false));
        clock("07:03:31"); draw(ghostly(false));
        const waiting = timers.length;
        clock("07:03:40"); draw(ghostly(true));
        for (const fn of timers) fn();
        globalThis.setTimeout = realTimeout;
        runDue();
        console.log(JSON.stringify({ flips, flipping, held, waiting, after: announced }));
    """)
    assert found["flips"] == ["07:42", "07:40"] * 4 + ["07:42"]
    assert found["flipping"] == []
    assert found["held"] == ["Next to catch is now the 07:42 237 bus to Ashton-under-Lyne Interchange."]
    assert found["waiting"] == 1
    # The live region last said the live bus, and it is the one again: nothing more.
    assert found["after"] == found["held"]


@needs_node
def test_the_hero_has_its_own_remind_me_and_the_rain():
    found = run_js(HERO + """
        let changed = 0;
        setUpHero(() => { changed += 1; });
        const map = rows(bus(1, "07:20", "07:15"));
        draw(map, { rain: "Rain from 08:00 (70%)" });
        const button = $("leave-remind");
        const note = $("notify-note");
        const state = () => [button.getAttribute("aria-pressed"), said(button), note.hidden, said(note)];
        const before = state();
        const click = button.listeners.find(([type]) => type === "click")[1];
        click();
        const on = state();
        click();
        const off = state();
        const rain = [$("leave-rain").hidden, said($("leave-rain"))];
        draw(map);
        console.log(JSON.stringify({ before, on, off, changed, rain, dry: $("leave-rain").hidden }));
    """)
    # It says which departure it is for, as the sheet's title does there.
    assert found["before"] == ["false", "Remind me for the 07:20 237 bus to Ashton-under-Lyne Interchange", True, ""]
    # The same honest words as the sheet's: on plain http it shows only on the page.
    assert found["on"] == ["true", "Remind me for the 07:20 237 bus to Ashton-under-Lyne Interchange", False,
                           "The reminder shows only on this page, while it is open."]
    assert found["off"] == found["before"]
    assert found["changed"] == 2
    assert found["rain"] == [False, "Rain from 08:00 (70%)"]
    assert found["dry"] is True


@needs_node
def test_a_focused_remind_me_hidden_hands_the_focus_to_the_clock_s_heading():
    # WCAG 2.4.3: with nothing left to leave for, the time and weather take the
    # hero's place; if Remind me had the focus, the focus goes to their heading
    # rather than to nowhere, and comes back to the hero's when it returns.
    found = run_js(HERO + """
        setUpHero(() => {});
        draw(rows(bus(1, "07:20", "07:15")));
        $("leave-remind").focus();
        draw(rows());
        const gone = [$("leave-remind").hidden, hero.hidden, document.activeElement.id];
        draw(rows(bus(2, "07:30", "07:25")));
        const back = document.activeElement.id;
        // Focus elsewhere is left alone.
        live.focus();
        draw(rows());
        console.log(JSON.stringify({ gone, back, elsewhere: document.activeElement.id }));
    """)
    assert found == {"gone": [True, True, "now-heading"], "back": "leave-heading", "elsewhere": "live"}


@needs_node
def test_the_hero_s_remind_shows_a_bell_and_one_word_and_says_the_rest():
    found = run_js(HERO + """
        setUpHero(() => {});
        draw(rows(bus(1, "07:20", "07:15")));
        const button = $("leave-remind");
        const seen = (node) => node.nodeType === 3 ? node.nodeValue
          : (node.getAttribute("class") || "").split(" ").includes("vh") ? "" : node.childNodes.map(seen).join("");
        const bell = () => button.childNodes[0].getAttribute("aria-hidden");
        const first = [seen(button).trim(), bell(), spoken(button).trim()];
        button.listeners.find(([type]) => type === "click")[1]();
        console.log(JSON.stringify({ first, on: [seen(button).trim(), button.getAttribute("aria-pressed")] }));
    """)
    # The visible word starts its name (WCAG 2.5.3), which says which departure it is for.
    assert found["first"] == ["Remind", "true", "Remind me for the 07:20 237 bus to Ashton-under-Lyne Interchange"]
    assert found["on"] == ["Remind", "true"]


def test_remind_sits_at_the_right_of_the_hero_s_label_small_but_a_full_target():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    head = page[page.index('<div class="leave-head">'):page.index('id="leave-time"')]
    assert head.index('id="leave-heading"') < head.index('id="leave-remind"')  # read in the order it is seen
    assert re.search(r'<button type="button" id="leave-remind" class="remind"[^>]*>Remind</button>', page)
    assert re.search(r'<button type="button" id="sheet-remind" class="remind"[^>]*>Remind me</button>', page)
    assert _css_value(".leave-head", "justify-content") == "space-between"
    # Smaller than the page's other buttons, still well over WCAG 2.5.8's 24 by 24 CSS pixels.
    assert _css_value("button.remind", "min-height") == "2rem" and _css_value("button", "min-height") == "2.75rem"
    assert _css_value("button.remind", "font-size") == "var(--t-sm)"
    assert _css_value('button.remind[aria-pressed="true"]', "color") == "var(--accent)"
    # No control on a wall tablet.
    assert "display: none" in _kiosk_rule("#leave-remind")


def test_the_dashboard_clock_is_bigger_than_the_place_but_not_on_a_wall_tablet():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert _css_value(".clock", "font-size") == "var(--t-clock)"
    assert _css_value(".top h1", "font-size") == "var(--t-xl)"
    assert re.search(r"--t-xl: 1\.75rem;", css) and re.search(r"--t-clock: clamp\(2\.25rem, [^;]+\);", css)
    assert _css_value(":root[data-kiosk]", "--t-clock") == "var(--t-xl)"  # the wall tablet's own sizing, as before


# --- Reminders while a dialog is open ---


@needs_node
def test_a_reminder_due_while_a_dialog_is_open_is_shown_and_said_in_it():
    # The page behind a modal dialog is inert: an alert or announcement made
    # there is neither seen nor heard.
    found = run_js("""
        import { h, openDialog, setUpDialog } from "./dom.js";
        import { observe } from "./time.js";
        import { tickAlerts, toggle } from "./alerts.js";
        observe(Date.parse("2026-10-10T07:00:00+01:00"));
        const heading = h("h2", { id: "leave-heading" });
        const banner = h("div", { id: "alert-banner", role: "alert" });
        const live = h("div", { id: "live", "aria-live": "polite" });
        const title = h("h2", { "data-dialog-title": "" });
        const inDialog = h("div", { "data-alerts": "", role: "alert" });
        const dialog = h("dialog", { id: "sheet" }, title, h("button", { "data-close": "" }), inDialog);
        dialog.showModal = () => { dialog.open = true; dialog.setAttribute("open", ""); };
        const closed = () => dialog.listeners.filter(([type]) => type === "close").map(([, fn]) => fn);
        dialog.close = () => { dialog.open = false; dialog.removeAttribute("open"); closed().forEach((fn) => fn()); };
        document.body.append(h("main", { id: "main" }, heading, banner), live, dialog);
        setUpDialog(dialog);
        const row = { id: "0123456789abcdef", scheduled: "07:20", destination: "Manchester Piccadilly",
                      leave_at: "2026-10-10T07:00:30+01:00", scheduled_at: "2026-10-10T07:20:00+01:00" };
        toggle(row.id, row, () => {});
        openDialog(dialog, null);
        const liveIn = live.parentNode === dialog;
        tickAlerts(new Map([[row.id, { row, mode: "train" }]]));
        const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
        const fired = [said(inDialog), said(banner)];
        // Dismissed in the dialog: gone from both, and the focus stays in the dialog.
        const dismiss = elements(inDialog).find((el) => el.nodeName === "BUTTON");
        dismiss.focus();
        dismiss.listeners.find(([type]) => type === "click")[1]();
        const dismissed = [said(inDialog), said(banner), document.activeElement === title];
        dialog.close();
        console.log(JSON.stringify({ liveIn, fired, dismissed, liveBack: live.parentNode === document.body }));
    """)
    alert = "Time to leave. Leave now for the 07:20 train to Manchester Piccadilly.Dismiss"
    assert found["liveIn"] is True
    assert found["fired"] == [alert, alert]
    assert found["dismissed"] == ["", "", True]
    assert found["liveBack"] is True


@needs_node
def test_a_cancelled_reminder_is_titled_by_what_was_cancelled():
    found = run_js("""
        import { h } from "./dom.js";
        import { observe } from "./time.js";
        import { tickAlerts, toggle } from "./alerts.js";
        observe(Date.parse("2026-10-10T07:00:00+01:00"));
        const banner = h("div", { id: "alert-banner", role: "alert" });
        document.body.append(h("main", { id: "main" }, h("h2", { id: "leave-heading" }), banner), h("div", { id: "live" }));
        const row = (n, extra) => ({ id: `000000000000000${n}`, scheduled: "07:20", destination: "Altrincham",
                                     status: "cancelled", scheduled_at: "2026-10-10T07:20:00+01:00", ...extra });
        const rows = [
          [row(1, {}), "metro"], [row(2, { kind: "tube" }), "metro"], [row(3, { kind: "river-bus" }), "metro"],
          [row(4, { line: "341" }), "bus"], [row(5, {}), "train"], [row(6, { ferry: true }), "train"],
        ];
        const titles = [];
        for (const [r, mode] of rows) {
          toggle(r.id, r, () => {});
          tickAlerts(new Map([[r.id, { row: r, mode }]]));
          titles.push(elements(banner).filter((el) => el.nodeName === "STRONG").at(-1).textContent);
        }
        console.log(JSON.stringify(titles));
    """)
    assert found == ["Tram cancelled.", "Train cancelled.", "River bus cancelled.", "Bus cancelled.",
                     "Train cancelled.", "Ferry cancelled."]


def test_every_dialog_has_a_place_for_alerts():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    dialogs = re.findall(r"<dialog.*?</dialog>", html, re.S)
    assert len(dialogs) == 3
    for dialog in dialogs:
        assert '<div class="alert-banner" data-alerts role="alert"></div>' in dialog


# --- Around here: the line and the area map ---


def test_the_area_map_has_real_buttons_a_credit_and_a_text_list():
    page = _page().elements
    ids = {attrs.get("id"): (tag, attrs) for tag, attrs in page}
    for button in ("area-open", "area-zoom-in", "area-zoom-out", "area-fit"):
        assert ids[button][0] == "button" and ids[button][1].get("type") == "button"
    assert ids["area-dialog"][0] == "dialog" and ids["area-map"][1].get("role") == "region"
    assert ids["area-vehicles"][0] == "ul" and ids["line-diagram"][0] == "ol"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    dialog = html[html.index('id="area-dialog"'):]
    assert "OpenStreetMap contributors" in dialog[:dialog.index("</dialog>")]


@pytest.mark.parametrize("name", PAGES)
def test_the_footer_has_one_place_for_the_version_the_server_fills_in(name):
    from twobells.web.server import PAGES as SERVED_PAGES
    from twobells.web.server import VERSION_SLOT

    html = (STATIC / name).read_text(encoding="utf-8")
    footer = html[html.index('<footer class="foot">'):html.index("</footer>")]
    assert html.count(VERSION_SLOT.decode()) == 1 and VERSION_SLOT.decode() in footer
    assert name in SERVED_PAGES


def test_every_map_credit_links_to_fix_the_map():
    # The road router's policy (routing.openstreetmap.de/about.html) asks for the
    # OpenStreetMap credit and a link to "fix the map" wherever its roads are drawn.
    # Both are plain links that open in the same tab.
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    map_credits = re.findall(r"<p[^>]*>Map data ©.*?</p>", html)
    assert len(map_credits) == 3  # the page footer, the bus map and the area map
    for credit in map_credits:
        assert re.findall(r"<a ([^>]*)>([^<]*)</a>", credit) == [
            ('href="https://www.openstreetmap.org/copyright"', "OpenStreetMap contributors"),
            ('href="https://www.openstreetmap.org/fixthemap"', "Fix the map"),
        ]


@needs_node
def test_maps_draw_along_the_roads_or_else_straight_between_stops():
    found = run_js("""
        import { roadLine } from "./map.js";
        const stops = [[53.4438, -1.949], [53.4434, -1.9554]];
        const road = [[53.4438, -1.949], [53.4436, -1.952], [53.4434, -1.9554]];
        console.log(JSON.stringify([
          roadLine(road, stops),
          roadLine([[53.4438, -1.949], "x", [53.4436, NaN], [53.4434], null, { lat: 1, lon: 2 }, [53.4434, -1.9554]], stops),
          roadLine([[53.4438, -1.949]], stops),  // one point is no road
          roadLine("junk", stops),
          roadLine(undefined, stops),
          roadLine([[53.4438, "-1.949"], [53.4434, -1.9554]]),  // no stops to fall back on
        ]));
    """)
    stops = [[53.4438, -1.949], [53.4434, -1.9554]]
    assert found == [[[53.4438, -1.949], [53.4436, -1.952], [53.4434, -1.9554]], stops, stops, stops, stops, []]
    # Both maps draw their lines through it.
    assert "roadLine(data.path, points)" in (STATIC / "map.js").read_text(encoding="utf-8")
    assert "roadLine(route.path" in (STATIC / "area.js").read_text(encoding="utf-8")


def test_the_area_map_gives_leaflet_nodes_never_strings():
    text = (STATIC / "area.js").read_text(encoding="utf-8")
    # Leaflet parses a string as HTML: popups, tooltips and icons get DOM nodes from h().
    for call in re.findall(r"\.bind(?:Popup|Tooltip)\(\s*([^,)]+)", text):
        assert call.strip().startswith("h("), call
    # The icon is map.js's bus marker, a DOM node built with h() (checked below).
    assert re.search(r"divIcon\(\{\s*html: busPin\(", text)
    assert 'makeMap($("area-map"), { zoomControl: false })' in text  # basemap.js leaves the credit to us


def test_both_maps_draw_a_bus_built_as_svg_nodes():
    map_js = (STATIC / "map.js").read_text(encoding="utf-8")
    area_js = (STATIC / "area.js").read_text(encoding="utf-8")
    # svg() is dom.js's s(), which builds with createElementNS.
    assert "document.createElementNS(SVG_NS, tag)" in (STATIC / "dom.js").read_text(encoding="utf-8")
    assert 'import { $, h, s as svg,' in map_js
    pin = map_js[map_js.index("export function busPin("):]
    pin = pin[:pin.index("\n}\n")]
    assert 'svg("svg", { class: "bus-heading"' in pin and 'return h("span", { class: "bus-pin" }' in pin
    glyph = map_js[map_js.index("function busGlyph("):map_js.index("export function busPin(")]
    assert 'svg("svg", { class: "bus-glyph"' in glyph and glyph.count('class: "bus-body"') >= 1
    # Only the bearing chevron turns, through the CSSOM; the bus stays upright.
    assert "heading.style.transform = `rotate(${bearing}deg)`" in pin
    assert pin.count("style.transform") == 1
    assert re.search(r"divIcon\(\{\s*html: busPin\(", map_js)
    assert "busPin(num(vehicle.bearing), str(vehicle.line))" in area_js
    # The old arrows are gone.
    for old in ("bus-arrow", "area-arrow", "area-pin"):
        assert old not in map_js + area_js + (STATIC / "app.css").read_text(encoding="utf-8"), old


def _css_value(selector, prop):
    """The value of prop in the app.css rule for exactly this selector."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector in [s.strip() for s in selectors.split(",")]:
            found = re.search(r"(?:^|;)\s*%s:\s*([^;]+)" % re.escape(prop), body)
            if found:
                return found.group(1).strip()
    raise AssertionError(f"no {prop} for {selector}")


OSM_LAND = "#f2efe9"  # the light background of OpenStreetMap's standard tiles


def test_bus_marker_colours_stand_out_on_the_tiles():
    disc = _css_value(".bus-pin", "background")
    edge = _css_value(".bus-pin", "border").split()[-1]
    pairs = [
        (disc, OSM_LAND, 3.0),  # the disc on the map
        (edge, disc, 3.0),  # its white edge, for dark map areas
        (_css_value(".bus-body", "fill"), disc, 3.0),  # the bus on its disc
        (_css_value(".bus-dark", "fill"), _css_value(".bus-body", "fill"), 3.0),  # windows on the bus
        (_css_value(".bus-heading", "fill"), OSM_LAND, 3.0),  # the bearing chevron
        (_css_value(".bus-heading", "stroke"), _css_value(".bus-heading", "fill"), 3.0),
        (_css_value(".bus-pin-line", "color"), _css_value(".bus-pin-line", "background"), 4.5),  # the line number
    ]
    for fg, bg, need in pairs:
        assert contrast(fg, bg) >= need, f"{fg} on {bg} is {contrast(fg, bg):.2f}:1"


# --- Weather ---


# The weather panel on a fake page, at the fixture's time (07:01): the hours
# from 07:00 to 18:00 are the next 12.
WEATHER_PANEL = """
import { readFileSync } from "node:fs";
import { h } from "./dom.js";
import { observeSnapshot } from "./time.js";
import { renderWeather } from "./weather.js";
const status = h("span", { id: "weather-status" });
const hours = h("div", { id: "weather-hours" });
document.body.append(h("section", { id: "weather" }, status, h("div", { id: "weather-now" }),
                       h("p", { id: "weather-rain" }), hours));
const snapshot = JSON.parse(readFileSync(%r, "utf-8"));
observeSnapshot(snapshot.generated_at);
const items = (node) => elements(node).filter((el) => el.nodeName === "LI");
"""


def _weather_panel():
    return WEATHER_PANEL % str(FIXTURES / "dashboard_snapshot.json")


@needs_node
def test_the_weather_shows_four_hours_and_the_rest_behind_more_hours():
    found = run_js(_weather_panel() + """
        renderWeather(snapshot);
        const [first, more] = hours.childNodes;
        const said = (node) => items(node).map((li) => spoken(li));
        console.log(JSON.stringify({
          parts: hours.childNodes.map((el) => el.nodeName),
          first: said(first),
          summary: spoken(more.childNodes[0]),
          later: said(more),
          regions: byClass(hours, "wx-strip").map((el) =>
            [el.getAttribute("role"), el.getAttribute("tabindex"),
             el.getAttribute("aria-labelledby") || el.getAttribute("aria-label")]),
          now: spoken(document.getElementById("weather-now")),
        }));
    """)
    assert found["parts"] == ["DIV", "DETAILS"]
    # Each hour is one sentence for a screen reader; the drawing is hidden.
    # The hour it is now (07:01) is "Now".
    assert found["first"] == [
        "Now, light rain, 11 degrees, 70% chance of rain",
        "08:00, light rain, 11 degrees, 70% chance of rain",
        "09:00, rain, 12 degrees, 85% chance of rain",
        "10:00, rain showers, 12 degrees, 60% chance of rain",
    ]
    assert found["summary"] == "More hours"
    assert [s[:5] for s in found["later"]] == ["11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "18:00"]
    # Named regions; a tab stop only while they overflow (see below), which a
    # page without layout never does.
    assert found["regions"] == [["region", None, "weather-hours-heading"], ["region", None, "Later hours"]]
    # The fixture's 07:01 is before sunrise, so sunrise is the one shown.
    assert found["now"] == ("11° Light rain"
                            "Feels like 9 degrees. Wind 12 mph from the west-south-west, gusts 25 mph. Sunrise 07:24.")


@needs_node
def test_the_weather_calls_the_hour_it_is_now_now():
    found = run_js(_weather_panel() + """
        const label = () => byClass(hours, "wx-hour").map((el) => el.textContent).slice(0, 2);
        const said = () => items(hours).map((li) => spoken(li).split(",")[0]).slice(0, 2);
        renderWeather(snapshot);
        const current = [label(), said()];
        // A forecast that starts with an hour still to come has no "Now".
        const later = structuredClone(snapshot);
        later.weather.hours = later.weather.hours.slice(1);
        renderWeather(later);
        console.log(JSON.stringify([current, [label(), said()]]));
    """)
    # At 07:01 the 07:00 hour is the one it is now.
    assert found == [[["Now", "08:00"], ["Now", "08:00"]], [["08:00", "09:00"], ["08:00", "09:00"]]]


@needs_node
def test_a_weather_strip_is_a_tab_stop_only_while_it_overflows():
    # Keyboard users need to reach a strip to scroll it, and only then.
    found = run_js(_weather_panel() + """
        renderWeather(snapshot);
        const [first] = byClass(hours, "wx-strip");
        const stop = () => first.getAttribute("tabindex");
        const fits = stop();
        first.scrollWidth = 480;
        first.clientWidth = 320;
        renderWeather(snapshot);  // a new snapshot, or the window resized
        const overflows = [byClass(hours, "wx-strip")[0] === first, stop()];
        first.clientWidth = 480;
        renderWeather(snapshot);
        console.log(JSON.stringify([fits, overflows, stop()]));
    """)
    assert found == [None, [True, "0"], None]


@needs_node
def test_the_weather_writes_the_chance_of_rain_from_30_percent():
    found = run_js(_weather_panel() + """
        renderWeather(snapshot);
        console.log(JSON.stringify(items(hours).map((li) => {
          const bar = byClass(li, "wx-bar-fill")[0];
          return [byClass(li, "wx-pct").map((el) => el.textContent).join(""),
                  bar.style.getPropertyValue("--rain"), byClass(li, "wx-rain")[0].getAttribute("aria-hidden")];
        })));
    """)
    written = [pct for pct, _, _ in found]
    assert written == ["70%", "70%", "85%", "60%", "30%", "", "", "", "", "", "", ""]
    # Every hour has its bar, drawn to scale and hidden from screen readers.
    assert [bar for _, bar, _ in found] == ["70%", "70%", "85%", "60%", "30%", "20%", "10%", "10%", "5%", "0%", "0%",
                                            "5%"]
    assert all(hidden == "true" for _, _, hidden in found)


@needs_node
def test_more_hours_stays_open_across_a_new_snapshot():
    found = run_js(_weather_panel() + """
        renderWeather(snapshot);
        const more = document.getElementById("weather-more");
        more.setAttribute("open", "");
        more.open = true;
        renderWeather(snapshot);
        console.log(JSON.stringify([document.getElementById("weather-more") === more, more.hasAttribute("open")]));
    """)
    assert found == [True, True]


def test_the_weather_hours_are_one_row_not_a_wrapping_grid():
    for body in _css_rules(".wx-hours"):
        assert "auto-fill" not in body and "auto-fit" not in body and "wrap" not in body
    assert _css_value(".wx-hours", "display") == "flex"
    strip = " ".join(_css_rules(".wx-strip"))
    assert "overflow-x: auto" in strip and "scroll-snap-type: x" in strip
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<h3 id="weather-hours-heading">Next hours</h3>' in html


# --- Kiosk mode: a wall tablet at /?kiosk ---

# Every test page below is a wall tablet's: theme.js has marked <html>.
KIOSK = 'document.documentElement = { dataset: { kiosk: "on" } };\n'


@needs_node
def test_kiosk_mode_and_its_board_look_are_set_before_the_first_paint_from_the_address():
    found = run_js("""
        import { readFileSync } from "node:fs";
        const source = readFileSync("theme.js", "utf-8");
        const run = (search, saved) => {
          const root = { dataset: { theme: "modern" } };
          document.documentElement = root;
          const storage = { getItem: () => { if (saved === "blocked") throw new Error("blocked"); return saved; } };
          for (const [name, value] of [["location", { search }], ["localStorage", storage]]) {
            Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
          }
          new Function(source)();
          return [root.dataset.kiosk ?? null, root.dataset.theme];
        };
        console.log(JSON.stringify([
          run("", null), run("", "board"), run("?kiosk", null), run("?kiosk", "modern"), run("?kiosk", "board"),
          run("?kiosk", "blocked"), run("?from=home&kiosk=1", null), run("?kiosks", null),
          run("", "tft"), run("?kiosk", "tft"), run("", "neon"), run("?kiosk", "constructor"),
        ]));
    """)
    assert found == [
        [None, "modern"],  # the page as ever
        [None, "board"],
        ["on", "board"],  # a wall tablet takes the Board look...
        ["on", "modern"],  # ...unless this browser chose a look
        ["on", "board"],
        ["on", "board"],  # storage blocked: still a wall tablet
        ["on", "board"],
        [None, "modern"],
        [None, "tft"],  # the TFT look, kept per browser like the others
        ["on", "tft"],
        [None, "modern"],  # a saved value that is no look is ignored
        ["on", "board"],
    ]
    # theme.js is a classic script in <head>, so it runs before the page is
    # drawn; the modules run after parsing.
    tags = [tag for tag, _ in _page().elements]
    scripts = [attrs for tag, attrs in _page().elements if tag == "script"]
    assert scripts[0] == {"src": "/static/theme.js"}
    assert tags.index("script") < tags.index("body")


class _Tree(HTMLParser):
    """index.html's elements, each with the (tag, attrs) of its ancestors."""

    VOID = frozenset({"meta", "link", "br", "img", "input", "hr", "source"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.found = []  # (tag, attrs, ancestors)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.found.append((tag, attrs, list(self.stack)))
        if tag not in self.VOID:
            self.stack.append((tag, attrs))

    def handle_endtag(self, tag):
        while self.stack:
            if self.stack.pop()[0] == tag:
                break


def _kiosk_hidden():
    """The selectors app.css hides on a wall tablet, without their :root[data-kiosk] part."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    hidden = []
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(r"(?:^|;)\s*display:\s*none\s*(?:;|$)", body.strip()):
            for selector in selectors.split(","):
                selector = selector.strip()
                # Elements only: a hidden ::marker hides no control.
                if selector.startswith(":root[data-kiosk] ") and "::" not in selector:
                    hidden.append(selector.removeprefix(":root[data-kiosk] "))
    return hidden


def _compound(selector, tag, attrs):
    """Whether a compound selector of a tag, an #id and .classes matches."""
    parts = re.findall(r"^[a-z0-9]+|#[\w-]+|\.[\w-]+", selector)
    assert "".join(parts) == selector, f"can't read {selector}"
    classes = attrs.get("class", "").split()

    def one(part):
        if part[0] == "#":
            return attrs.get("id") == part[1:]
        return part[1:] in classes if part[0] == "." else part == tag

    return all(one(part) for part in parts)


def _matches(selector, path):
    """Whether a selector of compounds joined by spaces (descendants) matches
    the last of path, a list of (tag, attrs) from the root down."""
    *outer, last = selector.split()
    if not _compound(last, *path[-1]):
        return False
    for tag, attrs in reversed(path[:-1]):
        if outer and _compound(outer[-1], tag, attrs):
            outer.pop()
    return not outer


def test_a_wall_tablet_page_has_nothing_to_focus_or_press():
    # Everything in index.html that takes a click or the focus is hidden by
    # app.css on a wall tablet, itself or by a part it is in. The one left is
    # the disruption line's <summary>, which disruptions.js takes out of the
    # tab order (tested below). Dialogs are closed, and nothing opens them.
    tree = _Tree()
    tree.feed((STATIC / "index.html").read_text(encoding="utf-8"))
    hidden = _kiosk_hidden()
    left = []
    for tag, attrs, ancestors in tree.found:
        focusable = (tag in ("button", "summary", "input", "select", "textarea") or (tag == "a" and "href" in attrs)
                     or attrs.get("tabindex", "-1") != "-1")
        if not focusable or any(t == "dialog" for t, _ in ancestors):
            continue
        path = [*ancestors, (tag, attrs)]
        if not any(_matches(s, path[:i + 1]) for s in hidden for i in range(len(path))):
            left.append(attrs.get("id") or attrs.get("class") or tag)
    assert left == ["dis-line"]
    # And a click on a row opens nothing on a wall tablet.
    main = (STATIC / "main.js").read_text(encoding="utf-8")
    assert "if (kiosk) return; // nothing on a wall tablet opens" in main


def _kiosk_rule(selector):
    """The declarations app.css gives exactly this :root[data-kiosk] selector, wherever they are."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(encoding="utf-8"), flags=re.S)
    return " ".join(body for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
                    if f":root[data-kiosk] {selector}" in [s.strip() for s in selectors.split(",")])


def test_a_wall_tablet_header_and_rows_keep_to_their_lines():
    # The header is one line: the place gives way (cut short), never the clock or the status.
    assert "flex-wrap: nowrap" in _kiosk_rule(".top") and "width: 100%" in _kiosk_rule(".top")
    assert "white-space: nowrap" in _kiosk_rule(".top h1") and "min-width: 0" in _kiosk_rule(".top h1")
    assert "flex: none" in _kiosk_rule(".top .connection") and "flex: none" in _kiosk_rule(".top .clock")
    # Rows: the stop never wraps, so the destination does; the leave time's
    # second line goes, and the captions are for screen readers only.
    assert "white-space: nowrap" in _kiosk_rule("table.board .c-stop")
    assert "display: none" in _kiosk_rule("table.board .leave-at")
    caption = _kiosk_rule("table.board caption")
    assert "clip-path: inset(50%)" in caption and "display: none" not in caption


@needs_node
def test_a_wall_tablet_board_has_four_rows_and_no_controls():
    found = run_js(KIOSK + _boards() + """
        import { markBusRows } from "./disruptions.js";
        const rowsById = new Map(snapshot.buses.rows.map((row) => [row.id, { row, mode: "bus" }]));
        markBusRows(snapshot, rowsById);
        const controls = ["BUTTON", "A", "INPUT", "SELECT", "TEXTAREA", "SUMMARY"];
        const focusable = (el) => elements(el).filter((e) => controls.includes(e.nodeName)
          || (e.hasAttribute("tabindex") && e.getAttribute("tabindex") !== "-1"));
        const rows = [...bodyRows("trains-board"), ...bodyRows("buses-board")];
        console.log(JSON.stringify({
          rows: [bodyRows("trains-board").length, bodyRows("buses-board").length],
          hidden: rows.filter((tr) => tr.hasAttribute("hidden")).length,
          focusable: [...focusable(board("trains-board")), ...focusable(board("buses-board"))].map((e) => e.nodeName),
          dest: said(byClass(bodyRows("trains-board")[0], "dest")[0]),
        }));
    """)
    # The fixture has 10 trains and 9 buses still to catch: 4 of each, no "Show later departures".
    assert found["rows"] == [4, 4] and found["hidden"] == 0
    # No open buttons, no disruption links: the destination is plain text.
    assert found["focusable"] == []
    assert found["dest"] == "Manchester Piccadilly"


@needs_node
def test_a_wall_tablet_hero_has_no_remind_me():
    found = run_js(HERO + KIOSK + """
        draw(rows(bus(1, "07:20", "07:10")));
        console.log(JSON.stringify([$("leave-remind").hidden, shown($("leave-time"))]));
    """)
    assert found == [True, "Leave in 10 min"]


@needs_node
def test_a_wall_tablet_disruption_line_is_its_summary_only():
    found = run_js(DISRUPTION_PAGE + KIOSK + """
        $("disruptions-details").open = true;
        renderDisruptions(at({ disruptions: { status: {}, items: [item("a000000000000001", "your_stop")] } }));
        const line = $("disruptions-details").childNodes[0];
        console.log(JSON.stringify([words($("disruptions-summary")), $("disruptions-details").open,
                                    line.nodeName, line.getAttribute("tabindex")]));
    """)
    assert found == ["Roadworks at Station Road (your stop)", False, "SUMMARY", "-1"]
    # What would open it is hidden too.
    assert ".dis-body" in _kiosk_hidden()


@needs_node
def test_a_wall_tablet_weather_is_now_and_four_hours_with_nothing_to_focus():
    found = run_js(KIOSK + _weather_panel() + """
        renderWeather(snapshot);
        console.log(JSON.stringify({
          parts: hours.childNodes.map((el) => el.nodeName),
          hours: items(hours).length,
          focus: elements(hours).filter((el) => el.hasAttribute("tabindex") || el.hasAttribute("role")).length,
          more: document.getElementById("weather-more"),
        }));
    """)
    assert found == {"parts": ["DIV"], "hours": 4, "focus": 0, "more": None}


@needs_node
def test_the_wall_tablet_shifts_a_pixel_or_two_and_never_far():
    found = run_js("""
        import { h } from "./dom.js";
        import { SHIFTS, SHIFT_MS, applyShift, shiftAt } from "./kiosk.js";
        const root = h("html", {});
        const applied = [0, 1, 2, SHIFTS.length, SHIFTS.length + 1].map((step) => {
          applyShift(root, step);
          return [root.style.getPropertyValue("--shift-x"), root.style.getPropertyValue("--shift-y")];
        });
        console.log(JSON.stringify({ shifts: SHIFTS, every: SHIFT_MS, applied, wraps: shiftAt(SHIFTS.length) === SHIFTS[0] }));
    """)
    shifts = found["shifts"]
    assert shifts[0] == [0, 0] and len({tuple(s) for s in shifts}) == len(shifts) > 4
    assert all(abs(x) <= 2 and abs(y) <= 2 for x, y in shifts)
    # Each step, the last back to the first included, moves the page 1 or 2 px.
    for (x1, y1), (x2, y2) in zip(shifts, shifts[1:] + shifts[:1], strict=True):
        assert 1 <= max(abs(x2 - x1), abs(y2 - y1)) <= 2
    assert 60_000 <= found["every"] <= 10 * 60_000  # every few minutes
    assert found["wraps"] is True
    assert found["applied"] == [[f"{x}px", f"{y}px"] for x, y in (shifts[0], shifts[1], shifts[2], shifts[0], shifts[1])]
    # The page moves by the property; a jump, so there is no transition to reduce.
    body = " ".join(_css_rules(":root[data-kiosk] body"))
    assert "translate(var(--shift-x, 0px), var(--shift-y, 0px))" in body and "transition" not in body


@needs_node
def test_a_wall_tablet_dims_while_the_snapshot_says_a_quiet_window_is_on():
    found = run_js("""
        import { applyDim } from "./kiosk.js";
        const root = { dataset: { kiosk: "on" } };
        const states = [{ quiet: true }, { quiet: false }, { quiet: true }, {}, { quiet: "yes" }].map((snapshot) => {
          applyDim(root, snapshot);
          return root.dataset.dim ?? null;
        });
        console.log(JSON.stringify(states));
    """)
    assert found == ["on", None, "on", None, None]
    # Dimmed is darker: black, with the words at most 60% of the light they
    # have in the look's own dark palette. test_theme_contrast keeps them legible.
    palettes = _palettes()
    for dim, look in (("kiosk-dim", "modern-dark"), *DIMMED.items()):
        assert luminance(palettes[dim]["fg"]) <= 0.6 * luminance(palettes[look]["fg"])
        assert palettes[dim]["bg"] == "#000000"
        if "time" in palettes[look]:  # the TFT look's yellow times dim too
            assert luminance(palettes[dim]["time"]) <= 0.6 * luminance(palettes[look]["time"])
    # Only on a wall tablet, in a quiet window, each look with its own.
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    for look in _looks():
        assert f':root[data-kiosk][data-dim][data-theme="{look}"] {{' in css


NIGHT_CLOCK = """
import { h } from "./dom.js";
import { drawNightClock } from "./kiosk.js";
const root = { dataset: { kiosk: "on" } };
const box = h("div", { id: "night-clock", class: "night-clock" });
document.body.append(box);
const face = () => box.childNodes[0];
const hands = () => ["--pc-hour", "--pc-minute", "--pc-second"].map((name) => face().style.getPropertyValue(name));
"""


@needs_node
def test_a_wall_tablet_shows_a_platform_clock_while_it_is_dimmed():
    found = run_js(NIGHT_CLOCK + """
        drawNightClock(root, [7, 24, 13]);
        const before = box.childNodes.length;
        root.dataset.dim = "on";
        drawNightClock(root, [7, 24, 13]);
        const first = { hands: hands(), said: spoken(box).trim(), datetime: byClass(box, "night-time")[0].childNodes[1].getAttribute("datetime") };
        drawNightClock(root, [7, 24, 14]);
        const built = face();
        drawNightClock(root, [7, 24, 15]);
        console.log(JSON.stringify({
          before, first, next: hands(), same: face() === built, parts: box.childNodes.map((el) => el.nodeName),
          drawing: [face().getAttribute("aria-hidden"), face().getAttribute("viewBox")],
          seconds: byClass(face(), "pc-second").length, red: byClass(face(), "pc-red").length,
          batons: face().childNodes.filter((el) => el.getAttribute("class") === "pc-ink").length,
        }));
    """)
    # Nothing until the page dims; then the face, built once, and the time in words.
    assert found["before"] == 0
    assert found["parts"] == ["svg", "P"] and found["same"] is True
    assert found["first"]["said"] == "Time now: 07:24" and found["first"]["datetime"] == "07:24"
    # 07:24:13: the hour hand past 7, the minute hand past 24, the seconds hand at 13.
    assert found["first"]["hands"] == ["222.11deg", "145.3deg", "78deg"]
    assert found["next"] == ["222.13deg", "145.5deg", "90deg"]
    # Hidden from screen readers (the words say it); 12 hour and 48 minute batons.
    assert found["drawing"] == ["true", "0 0 200 200"]
    assert found["seconds"] == 1 and found["red"] == 2 and found["batons"] == 60


@needs_node
def test_the_platform_clock_s_seconds_hand_only_ever_goes_forwards():
    found = run_js(NIGHT_CLOCK + """
        import { onwards } from "./platformclock.js";
        root.dataset.dim = "on";
        const seen = [];
        for (const second of [58, 59, 0, 1]) {
          drawNightClock(root, [6, 59 + (second < 30 ? 1 : 0), second]);
          seen.push(hands()[2]);
        }
        console.log(JSON.stringify({ seen, wraps: [onwards(null, 6), onwards(354, 0), onwards(714, 12), onwards(10, 10)] }));
    """)
    # From 59 s to 0 s it sweeps on 6 degrees, not 354 back round the face.
    assert found["seen"] == ["348deg", "354deg", "360deg", "366deg"]
    assert found["wraps"] == [6, 360, 732, 10]


def test_the_night_clock_takes_the_departures_place_dimmed_and_ticks_with_reduced_motion():
    # While dimmed, the clock in place of the departures (and the header's
    # own clock); otherwise never shown.
    assert _css_value(".night-clock", "display") == "none"
    assert "display: none" in " ".join(_css_rules(":root[data-kiosk][data-dim] main"))
    assert _css_value(":root[data-kiosk][data-dim] .top .clock", "display") == "none"
    assert _css_value(":root[data-kiosk][data-dim] .night-clock", "display") == "flex"
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r'</main>\s*<div id="night-clock" class="night-clock"></div>', html)
    # It is in the body, so it shifts with the page against burn-in.
    assert "translate(var(--shift-x, 0px), var(--shift-y, 0px))" in " ".join(_css_rules(":root[data-kiosk] body"))
    # The seconds hand sweeps by a transition, which reduced motion turns off: it ticks.
    assert _css_value(".pc-second", "transition") == "transform 1s linear"
    assert "animation" not in " ".join(_css_rules(".pc-"))
    motion = re.search(r"@media \(prefers-reduced-motion: reduce\) \{\s*\*, \*::before, \*::after \{([^}]*)\}",
                       (STATIC / "app.css").read_text(encoding="utf-8"))
    assert motion and "transition: none !important" in motion.group(1)
    # Dimmed: a grey face, not white, at no more light than the dimmed words;
    # the batons and hands stand out on it, and the time is in the page's words.
    face, ink, red = (_css_value(":root[data-kiosk][data-dim] .night-clock", f"--pc-{name}") for name in ("face", "ink", "red"))
    assert luminance(face) <= luminance(_palettes()["kiosk-dim"]["fg"])
    assert contrast(face, ink) >= 4.5 and contrast(face, red) >= 3
    assert _css_value(".night-time", "color") == "var(--fg)"


STALE_BANNER = """
import { h } from "./dom.js";
import { STATE } from "./api.js";
import { pill } from "./header.js";
import { drawBanner } from "./kiosk.js";
const banner = h("p", { id: "stale-banner", hidden: true });
document.body.append(banner);
const status = (extra) => ({ last_success: "2026-10-10T17:42:00+01:00", stale: false, error: null, note: null, ...extra });
const snapshot = (trains) => ({ trains: { status: status(trains) }, buses: { status: status() } });
const show = (state, data) => {
  const [kind, , words] = pill(state, data, 0, Date.now());
  drawBanner(kind, words);
  return banner.hidden ? null : spoken(banner).trim();
};
"""


@needs_node
def test_a_wall_tablet_says_across_the_room_when_it_is_behind():
    found = run_js(STALE_BANNER + """
        console.log(JSON.stringify([
          show(STATE.live, snapshot({})),
          show(STATE.live, snapshot({ stale: true })),
          show(STATE.polling, snapshot({ error: "timed out" })),
          show(STATE.live, snapshot({})),
          show(STATE.offline, snapshot({})),
          show(STATE.reconnecting, snapshot({})),
        ]));
    """)
    assert found == [
        None,
        "Not updated since 17:42",
        "Not updated since 17:42",
        None,  # and gone again once it catches up
        "Offline",  # the server can't be reached
        None,  # a moment's reconnecting is only the pill's
    ]
    # Full width, outside the page's parts, and large: to be seen from 2 m.
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r'</header>\s*<p id="stale-banner" class="stale-banner" hidden></p>\s*<main', html)
    rule = " ".join(_css_rules(".stale-banner"))
    assert "font-size: var(--t-xl);" in rule and "background: var(--late-fg);" in rule


@needs_node
def test_a_wall_tablet_reloads_once_a_day_at_half_three_when_the_server_answers():
    found = run_js("""
        import { RELOAD_AT, RETRY_MS, msUntil, scheduleReload } from "./kiosk.js";
        const local = (d, h, m) => new Date(2026, 9, d, h, m).getTime();
        const timers = [];
        let reloads = 0;
        const answers = [false, "throws", true];
        const reachable = async () => {
          const next = answers.shift();
          if (next === "throws") throw new Error("down");
          return next;
        };
        scheduleReload({ now: () => local(10, 14, 0), setTimer: (fn, ms) => timers.push([fn, ms]), reachable,
                         reload: () => { reloads += 1; } });
        const delays = [timers[0][1]];
        for (let i = 0; i < 3; i++) {
          await timers[i][0]();
          delays.push(timers[i + 1] ? timers[i + 1][1] : null);
        }
        console.log(JSON.stringify({
          at: RELOAD_AT, retry: RETRY_MS, delays, reloads,
          until: [msUntil(RELOAD_AT, local(10, 2, 0)), msUntil(RELOAD_AT, local(10, 3, 30)),
                  msUntil(RELOAD_AT, local(10, 3, 31))],
        }));
    """)
    assert found["at"] == [3, 30]
    hour = 3_600_000
    assert found["until"] == [1.5 * hour, 24 * hour, 24 * hour - 60_000]
    # At 14:00 the first try is 13.5 h off; the server down twice, it tries
    # again every 5 min, then reloads, once.
    assert found["delays"] == [13.5 * hour, found["retry"], found["retry"], None]
    assert found["retry"] == 5 * 60_000 and found["reloads"] == 1


# --- Station announcements (pa.js) ---

# Train rows at 07:00 (the server's clock), each with its announcements as
# the server words them: row(id, minutes ahead, changes).
PA_ROWS = """
import { due, forget, announcements, announcementText } from "./pa.js";
const T0 = Date.parse("2026-10-10T07:00:00+01:00");
const at = (minutes) => new Date(T0 + minutes * 60_000).toISOString();
const row = (id, minutes, extra = {}) => ({
  id, status: "on_time", platform: "1", scheduled_at: at(minutes), expected_at: at(minutes),
  announce: [{ kind: "departs", text: `Train ${id} will depart.` }], ...extra,
});
const keys = (found) => found.map((item) => item.key);
const texts = (found) => found.map((item) => item.text);
"""


@needs_node
def test_a_wall_tablet_announces_each_cancellation_alteration_and_next_train_once():
    found = run_js(PA_ROWS + """
        const rows = [
          row("a", 10, { announce: [{ kind: "delayed", text: "A is late." }, { kind: "next", text: "A is next." }] }),
          row("b", 20, { platform: "2", announce: [{ kind: "platform", text: "B moved." }, { kind: "departs", text: "B departs." }] }),
          row("c", 30, { status: "cancelled", expected_at: null, announce: [{ kind: "cancelled", text: "C is cancelled." }] }),
          row("d", 120, { status: "cancelled", expected_at: null, announce: [{ kind: "cancelled", text: "D is cancelled." }] }),
        ];
        const said = new Set();
        const first = due(rows, T0, said);
        const again = due(rows, T0 + 1000, said);
        const nextIn = due(rows, T0 + 7 * 60_000, said);
        const nextAgain = due(rows, T0 + 8 * 60_000, said);
        rows[1].platform = "3";
        const movedAgain = due(rows, T0 + 8 * 60_000, said);
        const later = due(rows, T0 + 61 * 60_000, said);
        console.log(JSON.stringify({ first: texts(first), again, next: texts(nextIn), nextAgain, movedAgain: keys(movedAgain),
                                     later: texts(later) }));
    """)
    # Cancellations and alterations within the hour at once; the next train a few minutes before it goes.
    assert found["first"] == ["B moved.", "C is cancelled."]
    assert found["again"] == []
    assert found["next"] == ["A is late. A is next."]
    assert found["nextAgain"] == []
    assert found["movedAgain"] == ["platform:b:3"]  # a second change is a new alteration
    # D comes within the hour once A, B and C have gone.
    assert found["later"] == ["D is cancelled."]


@needs_node
def test_the_next_train_is_the_one_the_server_words_as_next():
    # The server says which is next (snapshot.py), by the same rule: the first
    # not cancelled, not gone and not late with no time to go by.
    found = run_js(PA_ROWS + """
        const late = (id, minutes) => row(id, minutes, { status: "late", expected_at: null, announce: [
          { kind: "delayed", text: `${id} is delayed.` }, { kind: "departs", text: `${id} will depart.` }] });
        const rows = [
          row("gone", -1, { announce: [{ kind: "next", text: "Gone is next." }] }),
          row("off", 1, { status: "cancelled", expected_at: null, announce: [] }),
          late("untimed", -5),
          late("untimedLater", 10),
          row("next", 3, { announce: [{ kind: "next", text: "Next is next." }] }),
          row("after", 4),
        ];
        const said = new Set();
        const now = due(rows, T0, said);
        rows.splice(4, 1);  // the next has gone from the board
        forget(said, new Set(rows.map((r) => r.id)));
        const stale = due(rows, T0 + 60_000, said);
        // The next snapshot words the following train as next.
        rows[4].announce = [{ kind: "next", text: "After is next." }];
        const then = due(rows, T0 + 60_000, said);
        const later = due(rows, T0 + 6 * 60_000, said);
        console.log(JSON.stringify([texts(now), stale, keys(then), keys(later)]));
    """)
    # A train late with no time to go by has its delay said a few minutes
    # before it was due; it isn't the next train, which has its own words.
    assert found[0] == ["untimed is delayed.", "Next is next."]
    # A later train is never said as departing, however soon it goes.
    assert found[1] == []
    assert found[2] == ["next:after"]
    assert found[3] == ["delayed:untimedLater"]


@needs_node
def test_nothing_is_announced_in_a_quiet_window_or_kept_back_for_after():
    found = run_js(PA_ROWS + """
        const rows = [row("a", 2, { announce: [{ kind: "next", text: "A is next." }] }),
                      row("c", 30, { status: "cancelled", expected_at: null,
                                                  announce: [{ kind: "cancelled", text: "C is cancelled." }] })];
        const said = new Set();
        const quiet = due(rows, T0, said, true);
        const size = said.size;
        const after = due(rows, T0, said, false);
        console.log(JSON.stringify([quiet, size, keys(after)]));
    """)
    assert found == [[], 0, ["next:a", "cancelled:c"]]


@needs_node
def test_only_well_formed_announcements_are_said():
    found = run_js(PA_ROWS + """
        const odd = { announce: [
          { kind: "next", text: "  Said.  " }, { kind: "shout", text: "Not a kind." }, { kind: "departs", text: 42 },
          { kind: "departs", text: "   " }, { kind: "departs", text: "x".repeat(2001) }, "next", null,
          { kind: "platform", text: "Also said." },
        ] };
        console.log(JSON.stringify([announcements(odd), announcementText(odd), announcementText({ announce: "next" }),
                                    announcementText(null)]));
    """)
    assert found == [
        [{"kind": "next", "text": "Said."}, {"kind": "platform", "text": "Also said."}],
        "Said. Also said.", "", "",
    ]


@needs_node
def test_the_voice_is_british_where_there_is_one():
    found = run_js("""
        import { pickVoice } from "./pa.js";
        const v = (name, lang, localService = true) => ({ name, lang, localService });
        console.log(JSON.stringify([
          pickVoice([v("us", "en-US"), v("net", "en-GB", false), v("local", "en-GB")])?.name,
          pickVoice([v("us", "en-US"), v("android", "en_GB")])?.name,
          pickVoice([v("us", "en-US")]), pickVoice(undefined),
        ]));
    """)
    assert found == ["local", "android", None, None]


@needs_node
def test_the_chime_is_three_rising_tones_of_our_own():
    found = run_js("""
        import { chime, CHIME_S } from "./pa.js";
        const made = [];
        const param = () => ({ setValueAtTime() {}, exponentialRampToValueAtTime() {} });
        const context = {
          currentTime: 10, destination: {},
          createOscillator: () => {
            const tone = { connect() {}, start(at) { this.at = at; }, stop(at) { this.end = at; } };
            tone.frequency = { setValueAtTime: (hz) => { tone.hz = hz; } };
            made.push(tone);
            return tone;
          },
          createGain: () => ({ gain: param(), connect() {} }),
        };
        const takes = chime(context);
        console.log(JSON.stringify({ takes, total: CHIME_S, none: chime(null),
                                     tones: made.map((t) => [Math.round(t.hz), +(t.at - 10).toFixed(2), t.end > t.at]) }));
    """)
    fundamentals = [t for t in found["tones"] if t[0] < 1000]
    assert [hz for hz, _, _ in fundamentals] == [523, 659, 784]  # C, E, G: three tones, rising
    assert [at for _, at, _ in fundamentals] == sorted(at for _, at, _ in fundamentals)
    assert all(stops for _, _, stops in found["tones"])
    assert found["none"] == 0 and found["takes"] >= found["total"] > 2


# A fake speech synthesis that records what it is asked to say.
FAKE_SPEECH = ANNOUNCEMENT_TIMERS + """
const spokenWords = [];
globalThis.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
globalThis.speechSynthesis = {
  getVoices: () => [{ name: "Daniel", lang: "en-GB", localService: true }],
  speak(u) { spokenWords.push(u); },
  cancel() { this.cancelled = (this.cancelled || 0) + 1; },
};
const finishSpeaking = () => spokenWords.filter((u) => u.onend).forEach((u) => u.onend());
"""


@needs_node
def test_a_train_s_sheet_announces_it_with_its_words_shown_and_can_stop():
    found = run_js(FAKE_SPEECH + _sheet() + """
        const click = () => announceButton.listeners.find(([type]) => type === "click")[1]();
        const state = () => [announceButton.hidden, announceButton.textContent, announceWords.hidden,
                             announceWords.textContent];
        setUpSheet(() => {});
        const text = "The next train will be the 07:20. Calling at Broadbottom only.";
        openTrain({ ...train(null), announce: [{ kind: "next", text }] });
        const shown = state();
        click();
        runDue();
        const speaking = state();
        const utterances = spokenWords.filter((u) => u.text).map((u) => [u.text, u.lang, u.voice?.name]);
        finishSpeaking();
        const after = state();
        click();
        runDue();
        click();  // stop
        const stopped = [...state(), speechSynthesis.cancelled > 0];
        openTrain({ ...train(null), announce: [] });
        const none = announceButton.hidden;
        console.log(JSON.stringify({ shown, speaking, said: utterances, after, stopped, none }));
    """)
    assert found["shown"][:2] == [False, "Announce"]
    text = "The next train will be the 07:20. Calling at Broadbottom only."
    # The words are shown while said, and the button stops them.
    assert found["speaking"] == [False, "Stop announcement", False, text]
    # A sentence an utterance, in a British voice.
    assert found["said"] == [["The next train will be the 07:20.", "en-GB", "Daniel"],
                             ["Calling at Broadbottom only.", "en-GB", "Daniel"]]
    assert found["after"] == [False, "Announce", True, ""]
    assert found["stopped"] == [False, "Announce", True, "", True]
    assert found["none"] is True


@needs_node
def test_a_wall_tablet_speaks_only_once_tapped_and_never_in_a_quiet_window():
    found = run_js(FAKE_SPEECH + PA_ROWS + """
        import { h } from "./dom.js";
        import { startAnnouncements, tickAnnouncements } from "./pa.js";
        const listeners = [];
        document.addEventListener = (type, fn) => listeners.push([type, fn]);
        document.removeEventListener = (type, fn) => {
          const i = listeners.findIndex(([t, f]) => t === type && f === fn);
          if (i >= 0) listeners.splice(i, 1);
        };
        const pa = h("div", { id: "pa" });
        const note = h("p", { id: "pa-note" });
        const words = h("p", { id: "pa-words" });
        pa.hidden = true;
        pa.append(note, words);
        document.body.append(pa);
        const said = () => spokenWords.filter((u) => u.text).map((u) => u.text);
        const rows = [row("a", 3, { announce: [{ kind: "next", text: "A is next." }] })];
        startAnnouncements();
        const asking = [pa.hidden, note.textContent, note.hidden ?? false];
        tickAnnouncements({ quiet: false }, rows, T0);
        runDue();
        const before = said();
        listeners.find(([type]) => type === "click")[1]();
        const tapped = [note.hidden, listeners.length];
        tickAnnouncements({ quiet: true }, rows, T0);
        runDue();
        const quiet = said();
        tickAnnouncements({ quiet: false }, rows, T0);
        runDue();
        const shown = [words.hidden, words.textContent];
        const first = said();
        finishSpeaking();
        tickAnnouncements({ quiet: false }, rows, T0 + 1000);
        runDue();
        console.log(JSON.stringify({ asking, before, tapped, quiet, shown, spoken: first, once: said(),
                                     cleared: words.hidden }));
    """)
    assert found["asking"] == [False, "Tap the screen once to turn on station announcements.", False]
    assert found["before"] == []  # no sound until a tap
    assert found["tapped"] == [True, 0]
    assert found["quiet"] == []
    assert found["shown"] == [False, "A is next."]
    assert found["spoken"] == ["A is next."]
    assert found["once"] == ["A is next."] and found["cleared"] is True


# --- What the settings leave out ([dashboard] show; show.js) ---


def _hiding(*items):
    """The page marked as a snapshot leaving `items` out marks it, before anything is drawn."""
    shown = [item for item in SHOWABLE if item not in items]
    return (f'import {{ applyShow }} from "./show.js";\ndocument.documentElement = {{ dataset: {{}} }};\n'
            f"applyShow(document.documentElement, {json.dumps({'show': shown})});\n")


def test_the_page_knows_every_item_the_server_can_leave_out():
    from twobells.settings import show

    text = (STATIC / "show.js").read_text(encoding="utf-8")
    listed = re.search(r"export const ITEMS = \[(.*?)\];", text, re.S).group(1)
    assert tuple(re.findall(r'"(\w+)"', listed)) == SHOWABLE == show.keys("dashboard")


@needs_node
def test_the_page_is_marked_with_what_the_snapshot_leaves_out():
    found = run_js("""
        import { applyShow, shows, ITEMS } from "./show.js";
        const root = { dataset: {} };
        document.documentElement = root;
        const marks = [];
        for (const snapshot of [{ show: ITEMS.filter((item) => item !== "weather") }, {}, { show: [] },
                                { show: "weather" }, null, { show: ITEMS }]) {
          applyShow(root, snapshot);
          marks.push([root.dataset.hide ?? null, shows("weather"), shows("coaches")]);
        }
        console.log(JSON.stringify(marks));
    """)
    every = " ".join(SHOWABLE)
    assert found == [
        ["weather", False, True],
        [None, True, True],  # an older server says nothing: everything shows
        [every, False, False],
        [None, True, True],  # anything but a list is as if unsaid
        [None, True, True],
        [None, True, True],
    ]


# The class each item draws in the rows, counted on both boards.
ROW_ITEMS = {"where": "where", "calling_at": "calling-at", "punctuality": "record", "remind": "reminder"}


@needs_node
@pytest.mark.parametrize("item", [None, *ROW_ITEMS])
def test_rows_leave_out_what_the_settings_leave_out_and_keep_the_rest(item):
    found = run_js((_hiding(item) if item else "") + _boards() + """
        const reminding = { isOn: () => true };
        renderTrains(snapshot, reminding);
        renderBuses(snapshot, reminding);
        const count = (cls) => byClass(board("trains-board"), cls).length + byClass(board("buses-board"), cls).length;
        console.log(JSON.stringify({ counts: Object.fromEntries(CLASSES.map((cls) => [cls, count(cls)])),
                                     rows: bodyRows("trains-board").length + bodyRows("buses-board").length,
                                     time: said(bodyRows("trains-board")[0].childNodes[0]) }));
    """.replace("CLASSES", json.dumps(list(ROW_ITEMS.values()))))
    for key, cls in ROW_ITEMS.items():
        assert (found["counts"][cls] == 0) is (key == item), cls
    # The departures and their times are all there, whatever is left out.
    assert found["rows"] == 19 and found["time"] == "07:12"


@needs_node
def test_the_last_buses_are_left_out_when_the_settings_say():
    found = run_js(_hiding("last_buses") + _boards() + """
        const evening = structuredClone(snapshot);
        for (const bus of evening.buses.last_buses) bus.show = true;
        renderBuses(evening, alerts);
        const list = document.getElementById("last-buses");
        console.log(JSON.stringify([list.hidden, list.childNodes.length]));
    """)
    assert found == [True, 0]


@needs_node
def test_the_hero_is_left_out_and_never_announced_when_the_settings_say():
    found = run_js(ANNOUNCEMENT_TIMERS + _hiding("next_to_catch") + HERO + """
        draw(rows(bus(1, "07:20", "07:15")));
        clock("07:01:00");
        draw(rows(train(2, "07:10", "06:58"), bus(1, "07:20", "07:15")));
        runDue();
        console.log(JSON.stringify({ hidden: hero.hidden, time: $("leave-time").textContent,
                                     remind: $("leave-remind").hidden, announced: announced.filter(Boolean) }));
    """)
    assert found == {"hidden": True, "time": "", "remind": True, "announced": []}


WEATHER_NOW = '{ now: { temperature: 11.6, code: 61, is_day: true, text: "Light rain" }, rain: "Rain likely from 08:00." }'


@needs_node
def test_the_time_and_weather_take_the_hero_s_place_when_the_settings_leave_it_out():
    found = run_js(_hiding("next_to_catch") + HERO + f"""
        draw(rows(bus(1, "07:20", "07:15")), {{ weather: {WEATHER_NOW} }});
        console.log(JSON.stringify({{ hero: hero.hidden, stand: stand.hidden, flag: "now" in document.documentElement.dataset,
          time: $("now-clock").textContent, date: $("now-date").textContent, weather: shown($("now-weather")).trim(),
          rain: [$("now-rain").textContent, $("now-rain").hidden], announced: announced.filter(Boolean) }}));
    """)
    assert found["hero"] is True and found["stand"] is False and found["flag"] is True
    assert re.fullmatch(r"\d\d:\d\d", found["time"]) and found["date"].endswith(" 10 October")
    assert found["weather"] == "12° Light rain"
    assert found["rain"] == ["Rain likely from 08:00.", False] and found["announced"] == []


@needs_node
def test_with_nothing_to_catch_the_time_stands_in_until_there_is():
    found = run_js(_hiding() + HERO + """
        draw(rows());
        const none = [hero.hidden, stand.hidden, "now" in document.documentElement.dataset, $("now-weather").textContent];
        draw(rows(bus(1, "07:20", "07:15")));
        const back = [hero.hidden, stand.hidden, "now" in document.documentElement.dataset, shown($("leave-time"))];
        console.log(JSON.stringify({ none, back }));
    """)
    assert found["none"] == [True, False, True, ""]  # no weather on show: the time alone
    assert found["back"] == [False, True, False, "Leave in 15 min"]


@needs_node
def test_next_to_catch_picks_only_from_the_modes_the_settings_give_leave_times():
    found = run_js(HERO + """
        const map = rows(train(1, "07:30", "07:18"), bus(2, "07:40", "07:35"));
        draw(map);
        const all = shown($("leave-what")).slice(0, 5);
        draw(map, { leaveModes: ["bus"] });
        const buses = [shown($("leave-what")).slice(0, 5), shown($("leave-then"))];
        draw(map, { leaveModes: [] });
        console.log(JSON.stringify({ all, buses, none: [hero.hidden, stand.hidden] }));
    """)
    assert found["all"] == "07:30"
    assert found["buses"][0] == "07:40" and "train" not in found["buses"][1]
    assert found["none"] == [True, False]

@needs_node
def test_the_hero_has_no_remind_me_when_the_settings_leave_reminders_out():
    found = run_js(_hiding("remind") + HERO + """
        draw(rows(bus(1, "07:20", "07:15")));
        console.log(JSON.stringify({ hidden: hero.hidden, remind: $("leave-remind").hidden,
                                     time: shown($("leave-time")) }));
    """)
    assert found == {"hidden": False, "remind": True, "time": "Leave in 15 min"}


@needs_node
def test_the_weather_is_left_out_when_the_settings_say():
    found = run_js(_hiding("weather") + _weather_panel() + """
        renderWeather(snapshot);
        console.log(JSON.stringify([document.getElementById("weather").hidden, hours.childNodes.length]));
    """)
    assert found == [True, 0]


@needs_node
def test_disruption_is_left_out_drawn_linked_and_spoken_when_the_settings_say():
    found = run_js(ANNOUNCEMENT_TIMERS + _hiding("disruptions") + DISRUPTION_PAGE + """
        import { noteSnapshot } from "./live.js";
        const live = h("div", { id: "live" });
        document.body.append(live);
        globalThis.requestAnimationFrame = (fn) => fn();
        const bus = item("cccccccccccccccc", "your_stop", { lines: ["341"] });
        const snapshot = at({ disruptions: { status: {}, items: [bus] } });
        renderDisruptions(snapshot);
        const table = h("table", { id: "buses-board" },
          h("tr", { dataset: { id: "0123456789abcdef" } }, h("td", { class: "c-dest" })));
        document.body.append(table);
        const rowsById = new Map([["0123456789abcdef", { mode: "bus",
          row: { line: "341", stop: "A", scheduled: "07:20", scheduled_at: "2026-10-10T07:20:00+01:00" } }]]);
        markBusRows(snapshot, rowsById);
        noteSnapshot(at({ disruptions: { status: {}, items: [] } }), new Map());
        noteSnapshot(snapshot, new Map());
        runDue();
        console.log(JSON.stringify({ section: $("disruptions").hidden, links: byClass(table, "dis-mark").length,
                                     spoken: live.textContent }));
    """)
    assert found == {"section": True, "links": 0, "spoken": ""}


SHOW_TRAIN = """
const formed = { ...train(1), length: 3, leave_at: "2026-10-10T07:08:00+01:00",
  formation: { coaches: [{ number: "1", class: "standard", toilet: null, loading: 20, busy: "Quiet" }],
               loading_text: "Quietest at the front", detach_text: null, reverse: false },
  announce: [{ kind: "next", text: "The next train will be the 07:20." }] };
setUpSheet(() => {});
openTrain(formed);
await new Promise((resolve) => setTimeout(resolve, 0));
const facts = () => byClass(summary, "facts")[0].childNodes.map((div) => spoken(div.childNodes[0]));
console.log(JSON.stringify({
  facts: facts(), headings: elements(body).filter((el) => el.nodeName === "H3").map(spoken),
  remind: remind.hidden ?? false, announce: announceButton.hidden, history: history.childNodes.length,
}));
"""


@needs_node
@pytest.mark.parametrize("item", [None, "coaches", "remind", "announce", "punctuality"])
def test_a_train_s_sheet_leaves_out_what_the_settings_leave_out(item):
    found = run_js((_hiding(item) if item else "") + _sheet() + SHOW_TRAIN)
    assert ("Coaches" in found["facts"]) is (item != "coaches")
    assert ("Coaches" in found["headings"]) is (item != "coaches")
    assert found["remind"] is (item == "remind")
    assert found["announce"] is (item == "announce")
    assert (found["history"] == 0) is (item == "punctuality")  # not even loaded
    assert {"Where it is now", "Journey"} <= set(found["headings"])  # the journey always shows


SHOW_BUS = """
const bus = { id: "not-a-row-id", scheduled: "07:20", line: "341", destination: "Hyde", stop: "A",
  scheduled_at: "2026-10-10T07:20:00+01:00", status: "on_time", status_text: "On time",
  vehicle: { fleet_number: "3017", registration: "AB25 CDE" },
  history: { phrase: null, no_show_phrase: "No tracker on 3 of the last 10 weekdays" } };
const lastBuses = [{ line: "341", destination: "Hyde", stop: "A", scheduled: "23:05",
  scheduled_at: "2026-10-10T23:05:00+01:00", remaining: 4 }];
openSheet({ row: bus, mode: "bus" }, null, { ...ctx, lastBuses });
const facts = byClass(summary, "facts")[0].childNodes.map((div) => spoken(div.childNodes[0]));
console.log(JSON.stringify(facts));
"""


@needs_node
@pytest.mark.parametrize("item, fact", [(None, None), ("fleet_numbers", "Bus"), ("last_buses", "Last bus"),
                                        ("punctuality", "Tracker")])
def test_a_bus_s_sheet_leaves_out_what_the_settings_leave_out(item, fact):
    found = run_js((_hiding(item) if item else "") + _sheet() + SHOW_BUS)
    for each in ("Bus", "Last bus", "Tracker"):
        assert (each in found) is (each != fact), each


@needs_node
def test_the_area_is_left_out_and_never_fetched_when_the_settings_say():
    found = run_js(_hiding("area_map") + """
        import { h } from "./dom.js";
        import { renderArea } from "./area.js";
        let fetched = 0;
        globalThis.fetch = async () => { fetched += 1; throw new Error("no network here"); };
        document.body.append(h("section", { id: "area" }), h("ul", { id: "timetable-changes", hidden: true }));
        await renderArea({ generated_at: "2026-10-10T07:00:00+01:00", trains: { rows: [] }, buses: { rows: [] },
                           timetable_changes: [{ line: "341", operator: "HIPK", from: "2026-10-12" }] });
        console.log(JSON.stringify({ area: document.getElementById("area").hidden, fetched,
                                     changes: document.getElementById("timetable-changes").hidden }));
    """)
    # The buses' timetable changes are the buses', and still show.
    assert found == {"area": True, "fetched": 0, "changes": False}


@needs_node
def test_a_wall_tablet_says_nothing_nor_asks_for_a_tap_when_the_settings_leave_announcements_out():
    found = run_js(_hiding("announce") + FAKE_SPEECH + PA_ROWS + """
        import { h } from "./dom.js";
        import { startAnnouncements, tickAnnouncements } from "./pa.js";
        const listeners = [];
        document.addEventListener = (type, fn) => listeners.push([type, fn]);
        document.removeEventListener = () => {};
        const pa = h("div", { id: "pa" }, h("p", { id: "pa-note" }), h("p", { id: "pa-words" }));
        document.body.append(pa);
        const rows = [row("a", 3, { announce: [{ kind: "next", text: "A is next." }] })];
        startAnnouncements();
        listeners.find(([type]) => type === "click")[1]();
        tickAnnouncements({ quiet: false }, rows, T0);
        runDue();
        console.log(JSON.stringify({ hidden: pa.hidden, said: spokenWords.filter((u) => u.text).length }));
    """)
    assert found == {"hidden": True, "said": 0}


@needs_node
@pytest.mark.parametrize("show, off", [(None, False), (list(SHOWABLE), False),
                                       ([i for i in SHOWABLE if i != "performance"], True)])
def test_the_performance_page_says_when_the_settings_leave_it_out(show, off):
    snapshot = {"title": "Glossop", "trains": None, "buses": None} | ({"show": show} if show is not None else {})
    found = run_js(f"""
        import {{ h }} from "./dom.js";
        import {{ load }} from "./performance.js";
        const SNAPSHOT = {json.dumps(snapshot)};
        globalThis.fetch = async (path) => ({{
          status: 200, ok: true, json: async () => (path === "/api/snapshot" ? SNAPSHOT : null),
          headers: {{ get: (name) => (name === "Content-Type" ? "application/json" : null) }},
        }});
        document.body.append(h("h1", {{ id: "title" }}), h("p", {{ id: "perf-status" }}),
          h("section", {{ id: "perf-repay", hidden: true }}, h("div", {{ id: "perf-repay-body" }})));
        await load();
        console.log(JSON.stringify(document.getElementById("perf-status").textContent));
    """)
    left_out = "Performance is left out on the Dashboard settings page, under What to show."
    assert (found == left_out) is off


# Trams, from TfGM's timetable alone (snapshot.metro_part).

TRAMS = """
import { h } from "./dom.js";
import { observe } from "./time.js";
import { renderTrams } from "./board.js";
import { describe } from "./alerts.js";
import { nextCatchable, confidence } from "./hero.js";
document.body.append(h("section", { id: "metro" }, h("h2", { id: "metro-heading" }, "Trams"),
  h("p", { id: "metro-walk" }), h("p", { id: "metro-status" }), h("div", { id: "metro-board" }),
  h("div", { id: "metro-info", hidden: true })),
  h("p", { id: "tfgm-credit", hidden: true }), h("p", { id: "tfl-credit", hidden: true }));
const at = (hm) => `2026-10-10T${hm}:00+01:00`;
const row = (id, time, dest, extra = {}) => ({
  id, line: "Blue Line", destination: dest, stop: "T", stop_name: "Piccadilly", scheduled: time,
  scheduled_at: at(time), expected: null, expected_at: null, status: "unknown", status_text: "Timetable only",
  status_spoken: "Timetable only", live: false, replacement_bus: false, walk_min: 5, leave_at: at("07:1" + time[4]),
  ...extra });
const stops = %s;
const snapshot = { metro: { label: "Trams", status: { last_success: at("07:00"), stale: false, error: null, note: null },
  timetable: { state: "ready", built: at("03:00") }, stops,
  rows: [row("aaaaaaaaaaaaaaa1", "07:15", "Bury"),
         row("aaaaaaaaaaaaaaa2", "07:18", "Altrincham", { replacement_bus: true, line: "Replacement Bus",
                                                         stop: "U", stop_name: null })] } };
observe(Date.parse(at("07:01")));
const rows = renderTrams(snapshot, { isOn: () => false });
const board = document.getElementById("metro-board");
const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
const body = elements(board).filter((el) => el.nodeName === "TR" && el.parentNode.nodeName === "TBODY");
const head = elements(board).filter((el) => el.nodeName === "TH" && el.getAttribute("scope") === "col");
const map = new Map(rows.map((r) => [r.id, { row: r, mode: "metro" }]));
const next = nextCatchable(map, Date.parse(at("07:01")));
console.log(JSON.stringify({
  head: head.map(said), rows: body.map(said), walk: said(document.getElementById("metro-walk")),
  walkHidden: document.getElementById("metro-walk").hidden, credit: document.getElementById("tfgm-credit").hidden,
  next: next.row.id, sure: confidence(next.row, next.mode),
  describe: [describe(rows[0], "metro"), describe(rows[1], "metro", false)],
}));
"""


@needs_node
def test_trams_are_their_booked_times_marked_as_the_timetable_s():
    found = run_js(TRAMS % '{ T: { name: "Piccadilly", code: "9400ZZMAPIC", walk_min: 5 } }')
    assert found["head"] == ["Time", "Destination", "Leave"]  # one tram stop: no Stop column
    # Said: the time is the timetable's ("sched." on screen), then the line under the destination.
    assert found["rows"][0].startswith("07:15, timetable onlyMore about the 07:15 tram to BuryBlue Linein ")
    assert found["rows"][0].endswith(" min at 07:15")
    assert "the 07:18 replacement bus to AltrinchamReplacement bus" in found["rows"][1]
    assert (found["walk"], found["walkHidden"]) == ("5 min walk to Piccadilly.", False)
    assert found["credit"] is False  # the ODbL's attribution, while trams show
    # The hero takes a tram as it does a bus known only from the timetable.
    assert (found["next"], found["sure"]) == ("aaaaaaaaaaaaaaa1", "timetable")
    assert found["describe"] == ["the 07:15 tram to Bury from Piccadilly", "the 07:18 replacement bus to Altrincham"]


@needs_node
def test_with_several_tram_stops_each_row_says_its_stop():
    found = run_js(TRAMS % ('{ T: { name: "Piccadilly", code: "9400ZZMAPIC", walk_min: 5 }, '
                            'U: { name: "Deansgate-Castlefield", code: "9400ZZMAGMX", walk_min: null } }'))
    assert found["head"] == ["Time", "Destination", "Stop", "Leave"]
    assert "Blue LinePiccadilly, 5 min walk" in found["rows"][0]
    assert "Deansgate-Castlefield" in found["rows"][1]
    assert found["walkHidden"] is True


# London's metro, live from TfL (snapshot.tfl_part).

LONDON = """
import { h } from "./dom.js";
import { observe } from "./time.js";
import { renderTrams } from "./board.js";
import { describe } from "./alerts.js";
import { nextCatchable, confidence } from "./hero.js";
import { inForceNow } from "./disruptions.js";
document.body.append(h("section", { id: "metro" }, h("h2", { id: "metro-heading" }, "Trams"),
  h("p", { id: "metro-walk" }), h("p", { id: "metro-status" }), h("div", { id: "metro-board" }),
  h("div", { id: "metro-info", hidden: true })),
  h("p", { id: "tfgm-credit", hidden: true }), h("p", { id: "tfl-credit", hidden: true }));
const at = (hm) => `2026-10-10T${hm}:00+01:00`;
const row = (id, time, dest, extra = {}) => ({
  id, line: "Central line", line_id: "central", kind: "tube", destination: dest, via: null, stop: "T",
  stop_name: "Bank", platform: "6", bound: "Eastbound", where: "Between Chancery Lane and St. Paul's",
  scheduled: time, scheduled_at: at(time), expected: time, expected_at: at(time), status: "on_time",
  status_text: "Live", status_spoken: "Live", live: true, replacement_bus: false, walk_min: 4,
  leave_at: at("07:0" + (Number(time[4]) - 4)), ...extra });
const snapshot = { metro: { label: "Underground", live: true, timetable: null,
  status: { last_success: at("07:00"), stale: false, error: null, note: null },
  stops: { T: { name: "Bank", code: "940GZZLUBNK", walk_min: 4 } },
  messages: [{ text: "Central line: Minor delays.", category: null, severity: "minor", kind: "service" },
             { text: "Bank: a lift is out of service.", category: null, severity: "normal", kind: "station" }],
  rows: [row("bbbbbbbbbbbbbbb1", "07:06", "Epping"),
         row("bbbbbbbbbbbbbbb2", "07:08", "Edgware", { line: "Northern line", line_id: "northern", platform: "4",
           bound: "Northbound", via: "via Bank", where: "" })] } };
observe(Date.parse(at("07:00")) + 30_000);  // 07:00:30, and a moment more as it runs
const rows = renderTrams(snapshot, { isOn: () => false });
const board = document.getElementById("metro-board");
const said = (el) => spoken(el).replace(/\\s+/g, " ").trim();
const body = elements(board).filter((el) => el.nodeName === "TR" && el.parentNode.nodeName === "TBODY");
const head = elements(board).filter((el) => el.nodeName === "TH" && el.getAttribute("scope") === "col");
const map = new Map(rows.map((r) => [r.id, { row: r, mode: "metro" }]));
const next = nextCatchable(map, Date.parse(at("07:01")));
const swatches = byClass(board, "line-swatch");
console.log(JSON.stringify({
  heading: document.getElementById("metro-heading").textContent,
  head: head.map(said), rows: body.map(said), walk: said(document.getElementById("metro-walk")),
  info: said(document.getElementById("metro-info")), infoHidden: document.getElementById("metro-info").hidden,
  credits: [document.getElementById("tfgm-credit").hidden, document.getElementById("tfl-credit").hidden],
  next: next.row.id, sure: confidence(next.row, next.mode),
  describe: describe(rows[1], "metro"),
  swatches: swatches.map((el) => el.style.getPropertyValue("--line")),
  inForce: inForceNow(snapshot, Date.parse(at("07:01"))).map((f) => f.text),
}));
"""


@needs_node
def test_london_s_rows_count_down_live_with_their_line_and_platform():
    found = run_js(LONDON)
    assert found["heading"] == "Underground"
    assert found["head"] == ["Due", "Destination", "Leave"]
    # Said: due in 5 minutes, live; the line and where to stand; where the train is.
    assert found["rows"][0].startswith("5 min, liveMore about the train due 07:06 to Epping")
    assert found["rows"][0].endswith("in 1 min at 07:02")
    assert "Central line, Eastbound, platform 6" in found["rows"][0]
    assert "Between Chancery Lane and St. Paul's" in found["rows"][0]
    assert "via Bank" in found["rows"][1] and "Northern line, Northbound, platform 4" in found["rows"][1]
    assert "sched." not in "".join(found["rows"])
    assert found["walk"] == "4 min walk to Bank."
    assert (found["info"], found["infoHidden"]) == ("Station information: Bank: a lift is out of service.", False)
    assert found["credits"] == [True, False]  # TfL's attribution, not TfGM's
    assert (found["next"], found["sure"]) == ("bbbbbbbbbbbbbbb1", "live")
    assert found["describe"] == "the 07:08 Northern line train to Edgware from Bank"
    assert found["swatches"] == ["#e32017", "#000000"]
    # The lines' status joins the disruption line; the station's lifts don't.
    assert found["inForce"] == ["Central line: Minor delays."]



# A wall tablet's boards in a container `height` px tall, a table a section, each row stacked below the
# last as the browser would lay it out: a row left out (hidden) takes no room. `sections` are lists of row
# heights. `rowsOf(i)` are section i's rows; `fit()` is fitKioskRows().
KIOSK_FIT = """
import { h } from "./dom.js";
import { fitKioskRows } from "./kiosk.js";
const sections = %s;
let height = %d;
const tables = sections.map((heights) => h("table", { class: "board" }, h("tbody", {},
  heights.map((tall) => {
    const tr = h("tr", { tall }, h("td", {}, h("button", { type: "button" }, "Open")));
    return tr;
  }))));
const boards = h("div", { class: "boards" }, tables);
document.body.append(boards);
boards.getBoundingClientRect = () => ({ top: 0, bottom: height });
tables.forEach((table, i) => {
  const rows = table.children[0].children;
  rows.forEach((tr, at) => {
    tr.getBoundingClientRect = () => {
      const above = rows.slice(0, at).filter((r) => !r.hasAttribute("hidden")).reduce((sum, r) => sum + sections[i][rows.indexOf(r)], 0);
      return { top: above, bottom: above + sections[i][at] };
    };
  });
});
const rowsOf = (i) => tables[i].children[0].children;
const shownRows = () => sections.map((_, i) => rowsOf(i).map((tr) => !tr.closest("[hidden]")));
"""


def _kiosk_fit(sections, height, check):
    return run_js(KIOSK_FIT % (json.dumps(sections), height) + check)


@needs_node
def test_a_wall_tablet_shows_only_the_whole_rows_that_fit():
    # Room for three and a half rows of four: three show, the fourth is left out, not cut.
    found = _kiosk_fit([[40, 40, 40, 40]], 140, """
        fitKioskRows();
        console.log(JSON.stringify(shownRows()));
    """)
    assert found == [[True, True, True, False]]


@needs_node
def test_a_wall_tablet_shows_all_four_rows_when_they_fit_and_none_when_none_do():
    found = _kiosk_fit([[40, 40, 40, 40]], 160, """
        fitKioskRows();
        const all = shownRows();
        height = 30;
        fitKioskRows();
        console.log(JSON.stringify([all, shownRows()]));
    """)
    assert found == [[[True] * 4], [[False] * 4]]


@needs_node
def test_a_taller_folded_row_costs_more_room_and_the_rows_after_it_go_with_it():
    # Heights 40, 80 (folded), 30, 30: 40 + 80 = 120 fits 130, and the 30 after would end at 150.
    found = _kiosk_fit([[40, 80, 30, 30]], 130, """
        fitKioskRows();
        console.log(JSON.stringify(shownRows()));
    """)
    assert found == [[True, True, False, False]]


@needs_node
def test_each_section_is_fitted_on_its_own_and_a_row_never_comes_back_after_a_gap():
    found = _kiosk_fit([[40, 40, 40, 40], [50, 50, 50, 50]], 120, """
        fitKioskRows();
        console.log(JSON.stringify(shownRows()));
    """)
    assert found == [[True, True, True, False], [True, True, False, False]]


@needs_node
def test_rows_are_measured_again_when_the_room_changes_and_come_back_when_it_grows():
    found = _kiosk_fit([[40, 40, 40, 40]], 100, """
        fitKioskRows();
        const small = shownRows();
        height = 200;
        fitKioskRows();
        console.log(JSON.stringify([small, shownRows()]));
    """)
    assert found == [[[True, True, False, False]], [[True] * 4]]


@needs_node
def test_a_row_left_out_is_hidden_from_screen_readers_and_holds_nothing_to_focus():
    found = _kiosk_fit([[40, 40, 40, 40]], 90, """
        fitKioskRows();
        const tr = rowsOf(0)[3];
        console.log(JSON.stringify([tr.hasAttribute("hidden"), tr.getAttribute("style"),
                                    elements(tr).some((el) => el.nodeName === "BUTTON" && !el.closest("[hidden]"))]));
    """)
    assert found == [True, None, False]


@needs_node
def test_rows_are_all_measured_before_any_is_hidden():
    # No read-write loop: every row is measured first, then the rows left out are hidden.
    found = _kiosk_fit([[40, 40, 40, 40]], 100, """
        const log = [];
        const set = (tr, at) => {
          const read = tr.getBoundingClientRect;
          tr.getBoundingClientRect = () => { log.push("read"); return read(); };
          const was = tr.setAttribute.bind(tr);
          tr.setAttribute = (n, v) => { if (n === "hidden") log.push("write"); was(n, v); };
        };
        rowsOf(0).forEach(set);
        fitKioskRows();
        const first = log.indexOf("write");
        console.log(JSON.stringify([log.slice(0, first).every((x) => x === "read"), log.slice(first).every((x) => x === "write")]));
    """)
    assert found == [True, True]


@needs_node
def test_a_late_snapshot_check_cannot_replace_a_newer_live_departure():
    versions = run_js("""
        import { connect } from "./api.js";
        let check, reply;
        const events = {};
        globalThis.window = globalThis;
        globalThis.EventSource = class { addEventListener(name, fn) { events[name] = fn; } };
        document.addEventListener = () => {};
        globalThis.setTimeout = (fn) => { check = fn; };
        globalThis.fetch = () => new Promise((resolve) => { reply = resolve; });
        const seen = [];
        const data = (version) => JSON.stringify({ version, generated_at: new Date().toISOString() });
        connect({ onSnapshot: (value) => seen.push(value.version), onState() {} });
        events.open();
        events.snapshot({ data: data(1) });
        const pending = check();
        events.snapshot({ data: data(3) });
        reply(Response.json(JSON.parse(data(2))));
        await pending;
        console.log(JSON.stringify(seen));
    """)
    assert versions == [1, 3]


@needs_node
def test_tabs_keep_each_others_reminders_even_before_storage_events_arrive():
    found = run_js("""
        const saved = new Map();
        globalThis.localStorage = {
          getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v),
          removeItem: (k) => saved.delete(k), key: (i) => [...saved.keys()][i], get length() { return saved.size; },
        };
        const first = await import("./alerts.js?first");
        const second = await import("./alerts.js?second");
        const a = "aaaaaaaaaaaaaaaa", b = "bbbbbbbbbbbbbbbb";
        first.toggle(a, {}, () => {});
        second.toggle(b, {}, () => {});
        const both = await import("./alerts.js?both");
        first.toggle(a, {}, () => {});
        const after = await import("./alerts.js?after");
        console.log(JSON.stringify([both.isOn(a), both.isOn(b), after.isOn(a), after.isOn(b)]));
    """)
    assert found == [True, True, False, True]


@needs_node
def test_old_reminders_survive_the_upgrade_and_other_tabs_changes_are_seen():
    found = run_js("""
        const a = "aaaaaaaaaaaaaaaa", b = "bbbbbbbbbbbbbbbb";
        const saved = new Map([["dashboard.alerts", JSON.stringify({ [a]: { expires: Date.now() + 60_000 } })]]);
        let notify;
        globalThis.window = { addEventListener(type, fn) { if (type === "storage") notify = fn; } };
        globalThis.localStorage = {
          getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v),
          removeItem: (k) => saved.delete(k), key: (i) => [...saved.keys()][i], get length() { return saved.size; },
        };
        const first = await import("./alerts.js?first");
        const second = await import("./alerts.js?second");
        let updates = 0;
        first.watchAlerts(() => { updates++; });
        const before = first.isOn(a);
        second.toggle(b, {}, () => {});
        notify({ key: [...saved.keys()].find((key) => key.endsWith(b)) });
        const added = first.isOn(b);
        const key = [...saved.keys()].find((key) => key.endsWith(a));
        second.toggle(a, {}, () => {});
        notify({ key });
        console.log(JSON.stringify([before, added, first.isOn(a), updates]));
    """)
    assert found == [True, True, False, 2]


@needs_node
def test_a_reconnected_stream_can_restart_lower_and_supersedes_pending_polls():
    found = run_js("""
        import { connect } from "./api.js";
        const timers = new Map(), streams = [], requests = [], seen = [], states = [];
        document.addEventListener = () => {};
        globalThis.window = globalThis;
        globalThis.EventSource = class {
          static CLOSED = 2;
          readyState = 2;
          constructor() { streams.push(this); }
          addEventListener(name, fn) { this[name] = fn; }
          close() {}
        };
        globalThis.setTimeout = (fn, ms) => { timers.set(ms, fn); return ms; };
        globalThis.clearTimeout = (ms) => timers.delete(ms);
        globalThis.fetch = () => new Promise((resolve, reject) => requests.push({ resolve, reject }));
        const data = (version) => ({ version, generated_at: new Date().toISOString() });
        connect({ onSnapshot: (value) => seen.push(value.version), onState: (s) => states.push(s) });
        for (const version of [100, 20]) {
          const stream = streams.at(-1);
          stream.open();
          stream.snapshot({ data: JSON.stringify(data(version)) });
          stream.error();
          timers.get(300000)();
        }
        streams.at(-1).open();
        streams.at(-1).snapshot({ data: JSON.stringify(data(21)) });
        requests[0].resolve(Response.json(data(101)));
        await new Promise(setImmediate);
        requests[1].reject(new Error("late"));
        await new Promise(setImmediate);
        console.log(JSON.stringify({seen, state: states.at(-1)}));
    """)
    assert found == {"seen": [100, 20, 21], "state": "live"}


@needs_node
@pytest.mark.parametrize("locks", [True, False])
def test_only_one_tab_fires_a_shared_reminder(locks):
    found = run_js("""
        import { h } from "./dom.js";
        const saved = new Map(), notifications = [], pending = [];
        globalThis.localStorage = {
          getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v),
          removeItem: (k) => saved.delete(k), key: (i) => [...saved.keys()][i], get length() { return saved.size; },
        };
        if (LOCKS) navigator.locks = { request: (key, fn) => {
          const turn = Promise.resolve().then(fn);
          pending.push(turn);
          return turn;
        } };
        globalThis.isSecureContext = true;
        globalThis.Notification = class {
          static permission = "granted";
          constructor(title) { notifications.push(title); }
        };
        const banner = h("div", { id: "alert-banner", role: "alert" });
        document.body.append(banner);
        const first = await import("./alerts.js?first");
        const row = { id: "0123456789abcdef", leave_at: new Date().toISOString(), scheduled: "07:12" };
        first.toggle(row.id, row, () => {});
        const second = await import("./alerts.js?second");
        const rows = new Map([[row.id, { row, mode: "train" }]]);
        first.tickAlerts(rows);
        second.tickAlerts(rows);
        await Promise.all(pending);
        console.log(JSON.stringify({notifications, requests: pending.length}));
    """.replace("LOCKS", json.dumps(locks)))
    assert found["notifications"] == ["Time to leave"]
    if locks:
        assert found["requests"] > 0


@needs_node
def test_lost_london_prediction_warns_once_only_after_a_successful_refresh():
    found = run_js("""
        import { h } from "./dom.js";
        import { tickAlerts, toggle } from "./alerts.js";
        const banner = h("div", { id: "alert-banner", role: "alert" });
        document.body.append(banner);
        const id = "0123456789abcdef";
        const row = { id, anonymous_prediction: true, scheduled: "10:08", destination: "Epping",
                      expected_at: new Date(Date.now() + 600000).toISOString() };
        toggle(id, row, () => {});
        const metro = { live: true, rows: [], status: { last_success: new Date().toISOString(), stale: true } };
        tickAlerts(new Map(), metro);
        const before = spoken(banner);
        metro.status.stale = false;
        tickAlerts(new Map(), metro);
        tickAlerts(new Map(), metro);
        console.log(JSON.stringify([before, spoken(banner)]));
    """)
    assert found[0] == ""
    assert found[1].count("Tracking lost") == 1 and "Epping" in found[1]


@needs_node
def test_reminder_list_keeps_original_time_when_revised_and_can_remove_missing_departures():
    found = run_js("""
        import { reminderList, removeReminder, toggle } from "./alerts.js";
        const id = "0123456789abcdef";
        const row = { id, scheduled: "08:00", line: "237", destination: "Glossop",
                      leave_at: "2032-07-08T07:55:00+01:00" };
        toggle(id, row, () => {}, "bus");
        row.leave_at = "2032-07-08T08:04:00+01:00";
        const rows = new Map([[id, {row, mode: "bus"}]]);
        const revised = reminderList(rows);
        row.status = "cancelled";
        const cancelled = reminderList(rows);
        const missing = reminderList(new Map());
        removeReminder(id);
        console.log(JSON.stringify([revised, cancelled, missing, reminderList(rows)]));
    """)
    revised, cancelled, missing, removed = found
    assert revised[0]["status"] == "Leave at 08:04 (was 07:55)"
    assert cancelled[0]["status"] == "Cancelled"
    assert "237 bus to Glossop" in missing[0]["name"]
    assert "unavailable" in missing[0]["status"]
    assert removed == []


@needs_node
def test_timetable_groups_booked_departures_by_stop_with_coverage_notes():
    found = run_js("""
        import { dayView } from "./timetable.js";
        const call = (stop, at) => ({stop, scheduled_at: "2026-04-02T" + at + ":00+01:00",
                                   line: "237", destination: "Hyde"});
        const data = {buses: {state: "partial", note: "Only the first 2,000 departures are listed.",
                              rows: [call("A", "06:00"), call("B", "06:05"), call("A", "07:00")]},
                      metro: {state: "outside", note: "Outside coverage."}};
        console.log(JSON.stringify(dayView(data, {buses: {stops: {A: {name: "Church"}}}}).map(spoken)));
    """)
    assert "Only the first" in found[0]
    assert "Church" in found[0] and "2 departures, 06:00 to 07:00" in found[0]
    assert "Stop B" in found[0] and "06:05" in found[0]
    assert "Outside coverage" in found[1]


PLANNER = """
import { options, usual, lastBuses, preference } from "./planner.js";
const day = "2026-10-09", tomorrow = "2026-10-10";
const at = (time, date = day) => date + "T" + time + ":00+01:00";
const ms = time => Date.parse(at(time));
const trip = n => n.toString(16).padStart(16, "0");
const bus = (id, time, walk, stop = "A") => ({ trip: trip(id), line: "237", destination: "Hyde",
  stop, scheduled_at: at(time), walk_min: walk, arrives_at: at("09:00") });
const train = (id, time, arrival) => ({ id: trip(id), scheduled_at: at(time), walk_min: 5, destination: "Hyde",
  arrives: arrival && { name: "Hyde", at_iso: at(arrival) } });
const plan = preference({ destination: "hyde", buffer: 3, days: [5], by: "09:00" });
"""


@needs_node
def test_last_catchable_bus_counts_the_vehicle_once_and_keeps_the_safe_leave_time():
    found = run_js(PLANNER + """
        const a = bus(1, "08:20", 10), b = bus(1, "08:23", 5, "B");
        const c = bus(2, "08:10", 5);
        const rows = options({ buses: { rows: [
          {...b, live: true, expected_at: at("08:40")}, {...c, live: true, expected_at: at("08:06")},
        ] } }, [{ buses: { rows: [a, b, c] } }]);
        const [group] = lastBuses(rows, day, tomorrow, ms("07:56"), 2);
        const [late] = lastBuses(rows, day, tomorrow, ms("08:17"), 2);
        console.log(JSON.stringify([group.trips.map(r => [r.row.stop, (r.leave - ms("08:00"))/60000]),
          late.trips, [...late.warnings]]));
    """)
    assert found[:2] == [[["B", 16], ["A", -1]], []]
    assert "Expected 08:40" in found[2][0]


@needs_node
def test_last_bus_includes_night_services_and_excludes_cancelled_untracked_and_unknown_walks():
    found = run_js(PLANNER + """
        const night = (n, time) => ({ ...bus(n, time, 10), scheduled_at: at(time, tomorrow) });
        const rows = options({ buses: { rows: [night(1,"00:20"), night(2,"03:00"),
          {...night(3,"02:50"), status:"cancelled"}, {...night(4,"02:00"), ghost:true},
          {...night(5,"01:30"), walk_min:null}] } }, []);
        const [group] = lastBuses(rows, day, tomorrow, ms("23:55"));
        console.log(JSON.stringify([group.trips.map(r => r.row.scheduled_at), [...group.warnings]]));
    """)
    assert found == [["2026-10-10T00:20:00+01:00"], ["Cancelled", "May not be running", "No walk time"]]


@needs_node
def test_usual_journey_ranks_express_and_alternative_and_separates_uncertain_services():
    found = run_js(PLANNER + """
        const rows = options({trains:{rows:[train(1,"08:15","08:59"), train(2,"08:35","08:54"),
          train(3,"08:45",null), train(4,"08:38","09:01"), {...train(5,"08:40","08:55"),status:"cancelled"},
          train(6,"08:07","08:47")]}, buses:{rows:[bus(9,"08:32",6)]}}, []);
        const result = usual(rows, plan, day, ms("08:00"));
        console.log(JSON.stringify([result.ranked.map(r => (r.leave - ms("08:00")) / 60000),
          result.uncertain.length, result.later.length, result.issues.map(i => i.warning),
          usual(rows,plan,tomorrow,ms("08:00"))]));
    """)
    assert found == [[27, 23, 7], 1, 1, ["Cancelled"], None]


@needs_node
def test_cancelled_call_at_the_filter_station_is_not_presented_as_a_journey():
    found = run_js(PLANNER + """
        const row = { ...train(7, "08:15", null), destination: "Glossop",
          calling_points: [{ name: "Hyde", crs: "HYT", cancelled: true }] };
        const rows = options({trains:{filter:"HYT",rows:[row]}}, []);
        const result = usual(rows, plan, day, ms("08:00"));
        console.log(JSON.stringify([result.ranked, result.issues.map(r => r.warning)]));
    """)
    assert found == [[], ["Cancelled"]]


@needs_node
def test_restarting_the_stream_with_the_same_version_updates_the_board():
    assert run_js("""
        import { connect } from "./api.js";
        const events = {}, seen = [];
        globalThis.window = globalThis;
        globalThis.EventSource = class { addEventListener(name, fn) { events[name] = fn; } };
        document.addEventListener = () => {};
        globalThis.setTimeout = () => {};
        connect({ onSnapshot: (data) => seen.push(data.title), onState() {} });
        for (const title of ["Before", "After"]) {
          events.open();
          events.snapshot({ data: JSON.stringify({ title, version: 1, generated_at: new Date().toISOString() }) });
        }
        console.log(JSON.stringify(seen));
    """) == ["Before", "After"]


@needs_node
def test_failed_poll_does_not_advertise_stale_data_as_updating():
    assert run_js("""
        import { connect } from "./api.js";
        globalThis.window = {};
        document.addEventListener = () => {};
        let poll;
        const states = [];
        globalThis.setTimeout = (fn, ms) => { if (ms === 30000) poll = fn; };
        const replies = [Response.json({ version: 1, generated_at: new Date().toISOString() }),
          new Response("", {status: 404}), Response.json({})];
        globalThis.fetch = async () => replies.shift();
        connect({ onSnapshot() {}, onState: state => states.push(state) });
        await new Promise(setImmediate);
        await poll();
        await poll();
        console.log(JSON.stringify(states));
    """) == ["connecting", "polling", "offline"]


@needs_node
def test_disconnected_journeys_use_only_the_saved_timetable():
    found = run_js(PLANNER + """
        const saved = bus(1, "08:00", 10);
        const snapshot = {trains:{rows:[train(2,"08:30","08:50")]}, buses:{rows:[
          {...saved, live:true, expected_at:at("08:06")}, bus(3, "08:15", 5)]}};
        const schedules = [{ buses: {rows:[saved]} }];
        const offline = options(snapshot, schedules, false);
        console.log(JSON.stringify(offline.map(r => [r.mode, r.live, r.row.expected_at, r.arrival])));
    """)
    assert found == [["bus", False, None, "2026-10-09T09:00:00+01:00"]]


@needs_node
def test_the_latest_live_arrival_applies_to_every_stop_even_if_another_call_is_timetable_only():
    found = run_js(PLANNER + """
        const a = bus(1,"08:20",10), b = bus(1,"08:25",3,"B"), c = bus(1,"08:27",2,"C");
        const calls = [a,b,c];
        const data = {buses:{rows:[
          {...a,live:true,arrives:{at_iso:at("09:15")}}, {...b,live:true,arrives:{at_iso:at("08:58")}}
        ]}};
        const rows = options(data, [{buses:{rows:calls}}]);
        const result = usual(rows, plan, day, ms("08:00"));
        console.log(JSON.stringify([result.ranked.length,result.later.length,
          rows.map(r => [r.arrival, r.conflict]),result.later[0]?.row.stop]));
    """)
    assert found == [0, 1, [["2026-10-09T09:15:00+01:00", True]] * 3, "C"]


@needs_node
def test_a_ghost_cannot_be_recommended_at_another_boarding_stop():
    result = run_js(PLANNER + """
        const a = bus(1,"08:20",10), b = bus(1,"08:25",3,"B");
        const rows = options({buses:{rows:[{...a,ghost:true}]}}, [{buses:{rows:[a,b]}}]);
        const [group] = lastBuses(rows, day, tomorrow, ms("07:56"));
        console.log(JSON.stringify([group.trips.length, [...group.warnings]]));
    """)
    assert result == [0, ["May not be running"]]


JOURNEYS_PAGE = PLANNER + """
        import { $, h } from "./dom.js";
        document.documentElement = h("html", {});
        document.addEventListener = () => {};
        globalThis.window = {};
        for (const id of ["journey-editor","travel-day","last-buffer","last-results","last-coverage",
          "day-status","day-results","timetable-form","journey-results","journey-status"]) {
          document.body.append(h("div", {id}));
        }
        document.body.append(h("select", {id:"look"}));
        Object.defineProperty($("last-buffer"),"validity",{value:{valid:true}});
        $("last-buffer").valueAsNumber = 0;
        globalThis.localStorage = {getItem: () => JSON.stringify([{...plan,name:"Work"}])};
        Date.now = () => ms("07:00");
        let poll, online = true;
        globalThis.setTimeout = (fn, ms) => { if (ms === 30000) poll = fn; };
        globalThis.setInterval = () => {};
        const saved = bus(1,"08:00",5);
        globalThis.fetch = async path => {
          if (!online) throw Error("offline");
          if (path === "/api/snapshot") return Response.json({version:1, generated_at:at("07:00"),
            trains:{rows:[train(2,"08:35","08:55")]},buses:{rows:[{...saved,live:true}]}});
          const date = path.split("/").at(-1);
          return Response.json({date,zone:"Europe/London",buses:{state:"ready",rows:date===day?[saved]:[]}});
        };
"""


@needs_node
def test_journeys_retries_an_interrupted_timetable_read_on_reconnection():
    found = run_js(JOURNEYS_PAGE + """
        const fetch = globalThis.fetch;
        let release;
        globalThis.fetch = path => path.includes("/timetable/") ?
          new Promise(resolve => { release = resolve; }) : fetch(path);
        await import("./journeys.js");
        await new Promise(setImmediate);
        online = false;
        await poll();
        release(new Response("", {status:503}));
        await new Promise(setImmediate);
        online = true;
        globalThis.fetch = fetch;
        await poll();
        await new Promise(setImmediate);
        console.log(JSON.stringify(spoken($("day-results"))));
    """)
    assert "Hyde" in found


@needs_node
def test_open_journeys_page_drops_live_choices_on_disconnect_and_restores_after_a_poll():
    found = run_js(JOURNEYS_PAGE + """
        await import("./journeys.js");
        await new Promise(setImmediate);
        const read = () => [spoken($("journey-results")), spoken($("journey-status"))];
        const first = read();
        online = false;
        await poll();
        const offline = read();
        online = true;
        await poll();
        console.log(JSON.stringify([first,offline,read()]));
    """)
    first, offline, recovered = found
    assert "08:35 train" in first[0] and "08:35 train" in recovered[0]
    assert "Live board" not in offline[0] and "train" not in offline[0]
    assert "Timetable only" in offline[0] and "unavailable" in offline[1]


@needs_node
def test_a_long_delay_keeps_the_reminder_available_without_resurrecting_a_removed_one():
    found = run_js("""
        let t = Date.now();
        Date.now = () => t;
        const saved = new Map();
        globalThis.localStorage = {getItem:k => saved.get(k) ?? null, setItem:(k,v)=>saved.set(k,v),
          removeItem:k=>saved.delete(k), get length(){return saved.size;},key:i=>[...saved.keys()][i]};
        const alerts = await import("./alerts.js");
        const id = "0123456789abcdef";
        const row = {id, leave_at:new Date(t + 600000).toISOString()};
        alerts.toggle(id,row,()=>{});
        const rows = new Map([[id,{row,mode:"train"}]]);
        row.leave_at = new Date(t + 7200000).toISOString();
        alerts.tickAlerts(rows);
        t += 5400000;
        const other = await import("./alerts.js?reload");
        const kept = other.isOn(id);
        other.removeReminder(id);
        row.leave_at = new Date(t + 10800000).toISOString();
        alerts.tickAlerts(rows);
        console.log(JSON.stringify([kept, saved.size]));
    """)
    assert found == [True, 0]


@needs_node
def test_area_map_mixes_train_reports_with_existing_buses():
    area = _fixture("dashboard_area.json")
    found = _area_map(json.dumps(area), """
        response.trains = [{headcode: "2G43", station: "Glossop", destination: "Manchester Piccadilly",
          lat: 53.44, lon: -1.95, timestamp: Date.now() / 1000 - 5}];
        await renderArea({ buses: {rows: []}, train_map: true });
        const list = spoken(document.getElementById("area-vehicles"));
        const before = buttons().length;
        response.trains = [];
        await renderArea({ buses: {rows: []}, train_map: true });
        console.log(JSON.stringify({before, list, after: buttons().length}));
    """)
    assert found["before"] == len(area["vehicles"]) + 1
    assert "2G43" in found["list"] and area["vehicles"][0]["line"] in found["list"]
    assert found["after"] == len(area["vehicles"])


@needs_node
def test_signal_on_board_and_sheet_expires_without_losing_headcode_or_darwin():
    found = run_js(_boards() + """
        import { trainJourney, trainSummary } from "./train.js";
        import { now } from "./time.js";
        const row = snapshot.trains.rows[0];
        const stamp = now() / 1000;
        row.signal = { headcode: "2G43", station: "Dinting", timestamp: stamp - 20 };
        const read = () => {
          renderTrains(snapshot, alerts);
          return { board: said(bodyRows("trains-board")[0]),
                   sheet: said(h("div", {}, trainSummary(row), trainJourney(row, "Glossop"))) };
        };
        const fresh = read();
        row.signal.timestamp = stamp - 300;
        const old = read();
        row.status = "cancelled";
        const cancelled = read();
        console.log(JSON.stringify({fresh, old, cancelled, where: row.position.where}));
    """)
    for place in ("board", "sheet"):
        assert "2G43" in found["fresh"][place] and "near dinting" in found["fresh"][place].lower()
        assert "2G43" in found["old"][place] and "near dinting" not in found["old"][place].lower()
        assert found["where"] in found["old"][place]
        assert "2G43" not in found["cancelled"][place]
