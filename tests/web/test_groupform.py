"""One form for any settings pages: what every page of the settings site
shares (the board's pages together are tested in test_groupform_board, the
dashboard's in test_groupform_dashboard)."""

import re
import stat
import tomllib

import pytest

from twobells.board.config import load_config
from twobells.dashboard.config import load_dashboard
from twobells.settings.installs import Install, install_named
from twobells.settings.store import Store
from twobells.web.groupform import GroupForm

ENV = {"RDM_API_KEY": "rail-key-1234567", "BODS_API_KEY": "bods-key-7654321"}

CONFIG = """
title = "Glossop"
[train]
crs = "GLO"
[bus]
source = "bods"
operators = ["BNML"]
[bus.stops]
A = "1000DGHS0900"
[weather]
lat = 53.44
lon = -1.95
"""
# An install that offers both views, as a Pi will.
BOTH = Install("both", ("board", "dashboard"), ("board",), None)
# Every page a board's settings have, and a dashboard's: the forms below show them all at once.
BOARD_PAGES = ("trains_buses", "board", "general")
DASHBOARD_PAGES = ("trains_buses", "dashboard", "general")


@pytest.fixture
def store(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(CONFIG)
    folder = tmp_path / "store"
    folder.mkdir()
    return Store.open(config, state_dir=folder, environ={})


def saved(store):
    return tomllib.loads(store.settings_file.read_text())


def board_form(store, load_secrets):
    """A board's settings pages as one form, on a Pi."""
    return GroupForm(store, BOARD_PAGES, "/settings/board", load_secrets, install=install_named("pi"), noun="board")


def dashboard_form(store, load_secrets):
    """A dashboard's settings pages as one form, on a desktop."""
    return GroupForm(store, DASHBOARD_PAGES, "/settings", load_secrets, install=install_named("desktop"),
                     noun="dashboard")


def form_for(store, pages, install=BOTH, env=ENV):
    return GroupForm(store, pages, "/settings", lambda: dict(env), install=install, noun="board")


def fields_of(page_or_form):
    """What a browser would submit for the form as rendered: unticked boxes aren't sent."""
    page = page_or_form if isinstance(page_or_form, str) else page_or_form.render("tok")
    values = dict(re.findall(r'<input id="([\w-]+)" name="[\w-]+" type="text" value="([^"]*)"', page))
    values |= dict(re.findall(r'<textarea id="(\w+)"[^>]*>([^<]*)</textarea>', page))
    for name, options in re.findall(r'<select id="(\w+)"[^>]*>(.*?)</select>', page):
        values[name] = re.search(r'<option value="([^"]*)" selected', options).group(1)
    values |= dict(re.findall(r'<input type="radio" id="[\w-]+" name="(\w+)" value="([^"]*)" checked', page))
    values |= dict.fromkeys(re.findall(r'<input id="([\w-]+)" name="[\w-]+" type="checkbox" value="on" checked', page), "on")
    return values


# A save of one view's pages leaves the other's alone


def test_saving_the_board_s_settings_keeps_the_dashboard_s(store):
    store.make()
    store.settings_file.write_text('[dashboard]\ntrain_rows = 4\nhistory_days = 30\n')
    form = board_form(store, lambda: dict(ENV))
    assert form.save(fields_of(form) | {"theme": "plain", "accent": ""}) == {}
    written = saved(store)
    assert written["dashboard"] == {"train_rows": 4, "history_days": 30}
    assert written["theme"] == "plain"


def test_saving_the_dashboard_s_settings_keeps_the_board_s(store):
    store.make()
    store.settings_file.write_text('theme = "plain"\ntext_size = 14\n[train]\nrows = 2\nwindows = ["Mon-Fri 07:00-08:00"]\n')
    form = dashboard_form(store, lambda: dict(ENV))
    assert form.save(fields_of(form) | {"dashboard_train_rows": "12"}) == {}
    written = saved(store)
    assert (written["theme"], written["text_size"]) == ("plain", 14)
    assert written["train"]["rows"] == 2 and written["train"]["windows"] == ["Mon-Fri 07:00-08:00"]
    assert written["dashboard"]["train_rows"] == 12


def test_a_form_shows_only_its_own_view_s_fields(store):
    board = board_form(store, lambda: dict(ENV)).render("tok")
    dashboard = dashboard_form(store, lambda: dict(ENV)).render("tok")
    assert 'id="board_train_rows"' in board and 'id="dashboard_train_rows"' not in board
    assert 'id="dashboard_train_rows"' in dashboard and 'id="board_train_rows"' not in dashboard
    for page in (board, dashboard):
        assert 'id="title"' in page and 'id="timezone"' in page and 'id="train_crs"' in page


# The views


def test_the_views_are_checkboxes_in_a_fieldset_of_their_own(store):
    page = form_for(store, ("general",)).render("tok")
    views = page[page.index('<legend><h2 id="section-views">Views</h2></legend>'):]
    views = views[:views.index("</fieldset>")]
    for name, label in (("view_board", "The board"), ("view_dashboard", "The dashboard")):
        assert re.search(rf'<input id="{name}" name="{name}" type="checkbox" value="on"', views)
        assert f'<label for="{name}">{label}</label>' in views
    # On by the install's default until saved.
    assert fields_of(page).get("view_board") == "on" and "view_dashboard" not in fields_of(page)


def test_the_views_ticked_are_saved_and_shown(store):
    form = form_for(store, ("trains_buses", "general"))
    assert form.save(fields_of(form) | {"view_dashboard": "on"}) == {}
    assert saved(store)["app"] == {"views": ["board", "dashboard"]}
    shown = fields_of(form)
    assert (shown.get("view_board"), shown.get("view_dashboard")) == ("on", "on")
    unticked = {name: value for name, value in fields_of(form).items() if name != "view_board"}
    assert form.save(unticked) == {}
    assert saved(store)["app"] == {"views": ["dashboard"]}
    assert "view_board" not in fields_of(form)


def test_at_least_one_view_must_be_on(store):
    form = form_for(store, ("general",))
    fields = {name: value for name, value in fields_of(form).items() if not name.startswith("view_")}
    errors = form.save(fields)
    assert set(errors) == {"view_board"} and "at least one view" in errors["view_board"]
    assert not store.settings_file.exists()
    page = form.render("tok", errors=errors, values=fields)
    assert '<a href="#view_board">Views – The board: Pick at least one view' in page
    assert re.search(r'id="view_board"[^>]*aria-describedby="view_board-hint view_board-error"[^>]*aria-invalid="true"',
                     page)


def test_a_refused_save_shows_the_view_boxes_as_sent(store):
    # An unticked box isn't sent, so the page drawn again after a refused save
    # must not tick it back from what is saved.
    form = form_for(store, ("general",))
    fields = {name: value for name, value in fields_of(form).items() if not name.startswith("view_")}
    errors = form.save(fields)
    assert errors
    shown = fields_of(form.render("tok", errors=errors, values=fields))
    assert "view_board" not in shown and "view_dashboard" not in shown
    sent = fields | {"view_dashboard": "on", "timezone": "Not/AZone"}
    errors = form.save(sent)
    assert "timezone" in errors
    shown = fields_of(form.render("tok", errors=errors, values=sent))
    assert shown.get("view_dashboard") == "on" and "view_board" not in shown


def test_a_view_box_sending_anything_but_on_is_refused(store):
    form = form_for(store, ("general",))
    errors = form.save(fields_of(form) | {"view_dashboard": "yes"})
    assert set(errors) == {"view_dashboard"}


def test_with_one_view_offered_there_is_no_choice_and_none_is_saved(store):
    board_only = Install("board only", ("board",), ("board",), None)
    for form in (form_for(store, ("general",), board_only), dashboard_form(store, lambda: dict(ENV))):
        page = form.render("tok")
        assert 'id="section-views"' not in page and 'name="view_' not in page
        assert form.save(fields_of(page)) == {}
        assert "app" not in saved(store)


# A save must leave every view that is on able to load


def test_a_save_that_would_break_the_other_view_is_refused(store):
    # Buses from TransportAPI: the dashboard shows none and loads, but the board needs TransportAPI's keys.
    store.config_path.write_text(CONFIG.replace('source = "bods"', 'source = "transportapi"'))
    store.make()
    store.settings_file.write_text('[app]\nviews = ["board", "dashboard"]\n')
    dashboard = form_for(store, ("trains_buses", "general"))
    errors = dashboard.save(fields_of(dashboard) | {"title": "Home"})
    assert set(errors) == {"_form"} and "TAPI_APP_ID" in errors["_form"]
    assert saved(store) == {"app": {"views": ["board", "dashboard"]}}  # not saved
    # With the board off, the same change saves: only the dashboard has to load.
    assert dashboard.save(fields_of(dashboard) | {"title": "Home", "view_board": ""}) == {}
    assert saved(store)["title"] == "Home" and saved(store)["app"] == {"views": ["dashboard"]}


def test_turning_a_view_on_checks_that_it_loads(store):
    store.make()
    store.settings_file.write_text('[app]\nviews = ["board"]\n')
    form = form_for(store, ("general",), env={"RDM_API_KEY": "rail-key-1234567", "BODS_API_KEY": "bods"})
    assert form.save(fields_of(form) | {"view_dashboard": "on", "kb_incidents_url": "x"}) == {}  # not this form's
    store.settings_file.write_text('[app]\nviews = ["board"]\n')
    form = form_for(store, ("general",), env={**ENV, "RDM_DETAILS_API_KEY": "bad key"})
    errors = form.save(fields_of(form) | {"view_dashboard": "on"})
    assert "RDM_DETAILS_API_KEY" in errors["_form"]
    assert saved(store) == {"app": {"views": ["board"]}}


def test_the_dashboard_s_form_says_when_its_buses_can_t_be_shown(store):
    store.config_path.write_text(CONFIG.replace('source = "bods"', 'source = "transportapi"'))
    page = dashboard_form(store, lambda: dict(ENV)).render("tok")
    departures = page[page.index('<h2 id="section-departures">'):page.index('<h2 id="section-quiet-hours">')]
    assert "only from the free BODS timetable" in departures
    assert "only from the free BODS timetable" not in board_form(store, lambda: dict(ENV)).render("tok")


# Every setting a field shows round-trips


def test_text_sizes_from_9_to_16_are_offered_and_kept(store):
    form = board_form(store, lambda: dict(ENV))
    page = form.render("tok")
    select = re.search(r'<select id="text_size"[^>]*>(.*?)</select>', page).group(1)
    assert re.findall(r'value="(\d+)"', select) == [str(size) for size in range(9, 17)]
    for size in (9, 16):
        store.config_path.write_text(f'theme = "plain"\ntext_size = {size}\n' + CONFIG)  # the plain look's
        store.settings_file.unlink(missing_ok=True)
        assert fields_of(form)["text_size"] == str(size)
        assert form.save(fields_of(form)) == {}
        assert saved(store)["text_size"] == size
        assert load_config(store, ENV).board.theme.text_size == size


def test_a_time_zone_is_saved_and_used(store):
    form = dashboard_form(store, lambda: dict(ENV))
    assert fields_of(form)["timezone"] == "Europe/London"  # the default, shown
    assert set(form.save(fields_of(form) | {"timezone": "Mars/Olympus"})) == {"timezone"}
    assert form.save(fields_of(form) | {"timezone": "Europe/Dublin"}) == {}
    assert load_dashboard(store, ENV, lock=False).timezone == "Europe/Dublin"
    assert load_config(store, ENV).timezone == "Europe/Dublin"


def window_rows(fields, name):
    """A windows field's rows as sent, the empty ones left out: (days ticked, from, to)."""
    found, row = [], 1
    while f"{name}-{row}-from" in fields:
        days = " ".join(day for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
                        if fields.get(f"{name}-{row}-{day}") == "on")
        times = fields[f"{name}-{row}-from"], fields[f"{name}-{row}-to"]
        if days or any(times):
            found.append((days, *times))
        row += 1
    return found


def test_defaults_are_shown_where_the_settings_say_nothing(store):
    board = fields_of(board_form(store, lambda: dict(ENV)))
    weekdays = "mon tue wed thu fri"
    assert window_rows(board, "train_windows") == [(weekdays, "06:30", "09:30"), (weekdays, "16:30", "19:30")]
    assert (board["board_bus_rows"], board["bus_interval_minutes"]) == ("3", "2")  # bods: checked often
    assert window_rows(board, "bus_windows") == [(f"{weekdays} sat sun", "06:00", "23:00")]
    dashboard = fields_of(dashboard_form(store, lambda: dict(ENV)))
    assert dashboard["dashboard_train_rows"] == "10"
    assert window_rows(dashboard, "quiet_windows") == [(f"{weekdays} sat sun", "01:00", "05:00")]


# A broken settings.toml


@pytest.mark.parametrize("make", [
    lambda store: board_form(store, lambda: dict(ENV)),
    lambda store: dashboard_form(store, lambda: dict(ENV)),
])
def test_a_broken_settings_file_is_replaced_and_kept_aside(store, make):
    store.make()
    store.settings_file.write_bytes(b"title = \n\xff")
    form = make(store)
    page = form.render("tok")
    assert "saved settings file is broken" in page and "settings.toml.broken" in page
    assert form.save(fields_of(page) | {"title": "Fixed"}) == {}
    assert saved(store)["title"] == "Fixed"
    kept = store.folder / "settings.toml.broken"
    assert kept.read_bytes() == b"title = \n\xff"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert "broken" not in form.render("tok")


def test_a_broken_file_is_not_replaced_when_the_save_is_refused(store):
    store.make()
    store.settings_file.write_text("title = \n")
    form = board_form(store, lambda: {})  # no keys: the board won't load
    assert "_form" in form.save(fields_of(form))
    assert store.settings_file.read_text() == "title = \n"
    assert not (store.folder / "settings.toml.broken").exists()


def test_a_config_toml_that_can_t_be_read_is_said_and_nothing_saved(store):
    store.config_path.write_text("this is [not toml")
    form = dashboard_form(store, lambda: dict(ENV))
    page = form.render("tok")
    assert "The settings can't be read" in page and "config.toml" in page
    assert "_form" in form.save({"title": "Home"})
    assert not store.settings_file.exists()


def test_every_control_has_a_label_and_every_group_a_legend(store):
    store.make()
    store.settings_file.write_text('[app]\nviews = ["board", "dashboard"]\n')
    page = form_for(store, ("trains_buses", "board", "dashboard", "general")).render("tok")
    ids = set(re.findall(r'<(?:input|select|textarea)[^>]* id="([\w-]+)"', page))
    assert {"theme", "theme-1", "text_size", "title", "timezone", "train_windows-1-mon", "quiet_windows-3-to"} <= ids
    assert ids <= set(re.findall(r'<label for="([\w-]+)"', page))
    assert page.count("<fieldset") == len(re.findall(r"<legend[ >]", page)) == page.count("</fieldset>")


def test_a_label_its_section_heading_already_shows_is_said_but_not_shown_again(store):
    page = form_for(store, ("trains_buses",)).render("tok")
    assert '<h2 id="section-title">Title</h2>' in page
    assert '<label for="title" class="vh">Title</label>' in page  # still the box's name
    assert '<label for="train_crs">Station code</label>' in page


def test_two_choices_or_a_few_short_ones_sit_side_by_side(store):
    from importlib.resources import files

    page = form_for(store, ("trains_buses", "board", "general")).render("tok")

    def options(name):
        return re.search(rf'<div class="([\w ]+)"><div class="option"><input type="radio" id="{name}" ', page).group(1)

    for name in ("train_enabled", "theme", "rotate"):  # On and Off; two looks; 0° and 180° on e-paper
        assert options(name) == "options inline", name
    for name in ("accent", "bank_holidays"):  # three or four long choices stay one to a line
        assert options(name) == "options", name
    css = files("twobells.web").joinpath("web.css").read_text()
    assert re.search(r"\.options\.inline \{[^}]*display: flex;[^}]*flex-wrap: wrap", css)
    # Each choice is a 44px target on a touch screen.
    coarse = css[css.index("@media (pointer: coarse)"):]
    assert re.search(r"\.option \{ min-height: 2\.75rem;", coarse)


@pytest.mark.parametrize("pages", [("general", "screen"), ("overview",), ("general", "keys")])
def test_unknown_pages_the_overview_and_the_keys_page_are_refused(store, pages):
    with pytest.raises(ValueError, match=pages[-1]):
        form_for(store, pages)


# What a save says it changed


def test_a_save_says_what_it_changed_in_words(store):
    form = board_form(store, lambda: dict(ENV))
    changed = []
    fields = fields_of(form) | {"title": "Home", "theme": "plain", "accent": "", "min_redraw_minutes": "5",
                                "bus_enabled": "false", "bank_holidays": "scotland"}
    assert form.save(fields, changed) == {}
    assert changed == [
        "Title",  # free text: named, not quoted
        "Show buses, On to Off",
        "Look, Station board (amber dot matrix) to Plain (black on white)",
        "Redraw at most every, 2 minutes to 5 minutes",
        "Bank holidays, Like Sundays, for England and Wales to Like Sundays, for Scotland",
    ]
    again = []
    assert form.save(fields_of(form), again) == {} and again == []


def test_nothing_is_said_changed_when_a_save_is_refused(store):
    form = board_form(store, lambda: dict(ENV))
    changed = []
    assert form.save(fields_of(form) | {"title": "Home", "min_redraw_minutes": "0"}, changed) != {}
    assert changed == []


def test_a_refused_save_marks_each_field_drawn_as_typed_but_not_saved(store):
    # The page drawn again shows what was typed, so the settings script can't
    # tell it from what is saved: the fields that differ say so.
    form = board_form(store, lambda: dict(ENV))
    sent = fields_of(form) | {"title": "Home", "min_redraw_minutes": "0", "view_dashboard": "on"}
    errors = form.save(sent)
    assert "min_redraw_minutes" in errors
    page = form.render("tok", errors=errors, values=sent)
    marked = set(re.findall(r'<(?:div|fieldset) class="field[^"]*" data-unsaved>.*?(?:id|for)="(\w+)"', page))
    assert marked == {"title", "min_redraw_minutes", "view_dashboard"}
    assert "data-unsaved" not in form.render("tok")


def test_a_section_switched_off_says_so_on_every_page_that_has_it(store):
    store.config_path.write_text(CONFIG.replace('operators = ["BNML"]', 'operators = ["BNML"]\nenabled = false'))
    page = board_form(store, lambda: dict(ENV)).render("tok")
    off = re.findall(r'<h2 id="(section-[\w-]+)">[^<]+</h2> <span class="pill pill-neutral"><svg[^>]*><path[^>]*/></svg> Off<',
                     page)
    assert off == ["section-buses", "section-buses"]  # on Trains and buses, and the board's own section


def test_bad_display_type_does_not_block_the_board_settings(store):
    store.config_path.write_text('display = []\n' + CONFIG)
    assert "Save changes" in board_form(store, lambda: dict(ENV)).render("token")
