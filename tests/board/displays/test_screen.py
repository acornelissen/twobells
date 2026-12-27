import pytest
from PIL import Image

from tests.contrast import contrast
from twobells.board.displays.screen import SCREEN_RGB, ScreenDisplay, fit_note
from twobells.board.panel import HDMI_1280X400, HDMI_1920X440
from twobells.board.render import PILL_RGB


class FakeScreen:
    def __init__(self):
        self.frames = []

    def blit(self, image):
        self.frames.append(image)


def board_image(display, accent_at=(0, 0)):
    image = Image.new("P", display.panel.size, display.palette.black)
    image.putpixel(accent_at, display.palette.accent)
    return image


def test_screen_is_the_1280x400_panel_and_not_epaper():
    display = ScreenDisplay(screen=FakeScreen())
    assert display.panel == HDMI_1280X400
    assert not display.panel.epaper


def test_frames_reach_the_screen_in_screen_colours():
    screen = FakeScreen()
    display = ScreenDisplay(accent="yellow", screen=screen)
    display.show(board_image(display))
    [frame] = screen.frames
    assert frame.mode == "RGB"
    assert frame.getpixel((0, 0)) == SCREEN_RGB["yellow"]
    assert frame.getpixel((1, 0)) == SCREEN_RGB["black"]


def test_red_accent():
    screen = FakeScreen()
    display = ScreenDisplay(accent="red", screen=screen)
    display.show(board_image(display))
    assert screen.frames[0].getpixel((0, 0)) == SCREEN_RGB["red"]


def test_a_screen_also_shows_the_tft_looks_green_and_red():
    screen = FakeScreen()
    display = ScreenDisplay(accent="yellow", screen=screen)
    image = board_image(display)
    image.putpixel((1, 0), display.palette.green)
    image.putpixel((2, 0), display.palette.red)
    display.show(image)
    assert [screen.frames[0].getpixel((x, 0)) for x in range(3)] == [SCREEN_RGB["yellow"], PILL_RGB["green"],
                                                                      PILL_RGB["red"]]


def test_the_tft_looks_pills_keep_their_words_readable():
    hexes = {name: "#%02x%02x%02x" % rgb for name, rgb in {**SCREEN_RGB, **PILL_RGB}.items()}
    assert contrast(hexes["green"], hexes["black"]) >= 4.5  # On time
    assert contrast(hexes["yellow"], hexes["black"]) >= 4.5  # Exp 07:49
    assert contrast(hexes["red"], hexes["white"]) >= 4.5  # Cancelled


@pytest.mark.parametrize(
    "rotate, size, top_left_lands_at",
    [(90, (400, 1280), (399, 0)), (180, (1280, 400), (1279, 399)), (270, (400, 1280), (0, 1279))],
)
def test_rotation_turns_the_board_clockwise(rotate, size, top_left_lands_at):
    screen = FakeScreen()
    display = ScreenDisplay(rotate=rotate, screen=screen)
    display.show(board_image(display, accent_at=(0, 0)))
    [frame] = screen.frames
    assert frame.size == size
    assert frame.getpixel(top_left_lands_at) == SCREEN_RGB["yellow"]


@pytest.mark.parametrize(
    "rotate, size, top_left_lands_at",
    [(0, (1920, 440), (0, 0)), (90, (440, 1920), (439, 0)), (270, (440, 1920), (0, 1919))],
)
def test_the_11in3_bar_screen_draws_at_1920x440_and_turns_like_the_other(rotate, size, top_left_lands_at):
    screen = FakeScreen()
    display = ScreenDisplay(rotate=rotate, panel=HDMI_1920X440, screen=screen)
    assert display.panel == HDMI_1920X440
    display.show(board_image(display, accent_at=(0, 0)))
    [frame] = screen.frames
    assert frame.size == size
    assert frame.getpixel(top_left_lands_at) == SCREEN_RGB["yellow"]


def test_a_frame_that_fits_the_screen_needs_no_note():
    assert fit_note((1920, 440), (1920, 440)) is None


def test_a_screen_on_its_side_is_told_to_turn_the_board():
    note = fit_note((1920, 440), (440, 1920))
    assert "440x1920" in note and "rotate = 90" in note


def test_a_screen_at_another_resolution_is_told_its_mode():
    note = fit_note((1920, 440), (1920, 1080))
    assert "1920x1080" in note and "1920x440" in note and "video=" in note


def test_bad_settings_are_refused():
    with pytest.raises(ValueError, match="rotate"):
        ScreenDisplay(rotate=45, screen=FakeScreen())
    with pytest.raises(ValueError, match="accent"):
        ScreenDisplay(accent="green", screen=FakeScreen())


def test_pygame_screen_shows_a_frame_headless(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from twobells.board.displays.screen import PygameScreen

    screen = PygameScreen()
    try:
        frame = Image.new("RGB", (200, 100), SCREEN_RGB["yellow"])
        screen.blit(frame)
        surface = pygame.display.get_surface()
        width, height = surface.get_size()
        assert tuple(surface.get_at((width // 2, height // 2)))[:3] == SCREEN_RGB["yellow"]
    finally:
        pygame.display.quit()


@pytest.mark.parametrize("rotate, accent", [(0, "yellow"), (90, "red"), (180, "yellow"), (270, "red")])
def test_native_screen_blits_one_byte_per_pixel_for_boards_and_changes(monkeypatch, rotate, accent):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from twobells.board.panel import Panel

    panel = Panel.sized("test", 201, 100, epaper=False)
    display = ScreenDisplay(accent=accent, rotate=rotate, panel=panel)
    reference = FakeScreen()
    rgb = ScreenDisplay(accent=accent, rotate=rotate, panel=panel, screen=reference)
    sizes = []
    frombuffer = pygame.image.frombuffer

    def indexed(data, size, mode):
        assert mode == "P" and len(data) == size[0] * size[1]
        sizes.append(size)
        return frombuffer(data, size, mode)

    monkeypatch.setattr(pygame.image, "frombuffer", indexed)
    try:
        board = board_image(display)
        for index in range(7):
            board.putpixel((index, 0), index)
        display.show(board)
        changed = board.copy()
        changed.putpixel((12, 31), display.palette.accent)
        display.show(changed)
        rgb.show(changed)
        expected = reference.frames[0]
        assert sizes == [expected.size, (1, 1)]
        surface = pygame.display.get_surface()
        rect = pygame.Rect((0, 0), expected.size)
        rect.x = (surface.get_width() - expected.width) // 2
        rect.y = (surface.get_height() - expected.height) // 2
        assert pygame.image.tobytes(surface.subsurface(rect), "RGB") == expected.tobytes()
    finally:
        pygame.display.quit()


def test_without_pygame_the_error_says_how_to_install_it(monkeypatch):
    import builtins

    from twobells.board.displays.screen import PygameScreen

    real_import = builtins.__import__

    def no_pygame(name, *args, **kwargs):
        if name == "pygame":
            raise ModuleNotFoundError("No module named 'pygame'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pygame)
    with pytest.raises(RuntimeError, match="python3-pygame"):
        PygameScreen()


# Scrolling text: the whole board once a tick, then only the boxes that move.

from twobells.board.scroll import SCROLL_FRAME_S, SCROLL_PAUSE_S, Frame, Scroll  # noqa: E402


class PatchingScreen(FakeScreen):
    def __init__(self):
        super().__init__()
        self.patches = []
        self.updates = []  # each second's changes, put on the screen together

    def patch(self, image, at):
        self.patches.append((image, at))

    def update(self, parts):
        self.updates.append(parts)


def scrolling_frame(display, box=(100, 20, 140, 30)):
    """A board with one field scrolling in `box`, its text a slanting pattern
    that reads differently each way round, lit at its top left."""
    strip = Image.new("P", (80, box[3] - box[1]), display.palette.black)
    for x in range(strip.width):
        for y in range(strip.height):
            if (3 * x + y) % 7 == 0:
                strip.putpixel((x, y), display.palette.accent)
    return Frame(Image.new("P", display.panel.size, display.palette.black), (Scroll(box, strip, 4, "Long words"),))


def test_a_screen_shows_the_whole_board_then_moves_only_the_scrolling_box():
    screen = PatchingScreen()
    display = ScreenDisplay(accent="yellow", screen=screen)
    display.show_frame(scrolling_frame(display), 0)
    [whole] = screen.frames
    assert whole.getpixel((100, 20)) == SCREEN_RGB["yellow"]  # the text from its start
    assert display.scrolling
    display.scroll(1)
    assert screen.patches == []  # still holding at the start: nothing to update
    display.scroll(SCROLL_PAUSE_S + SCROLL_FRAME_S)
    [(patch, at)] = screen.patches
    assert at == (100, 20) and patch.size == (40, 10) and patch.mode == "RGB"
    assert patch.getpixel((0, 0)) == SCREEN_RGB["black"]  # moved a step left, out of the box
    assert len(screen.frames) == 1  # the rest of the board left alone


@pytest.mark.parametrize(
    "rotate, lands_at",
    [(0, (100, 20)), (90, (400 - 30, 100)), (180, (1280 - 140, 400 - 30)), (270, (20, 1280 - 140))],
)
def test_a_moving_box_lands_where_the_turned_board_has_it(rotate, lands_at):
    screen = PatchingScreen()
    display = ScreenDisplay(rotate=rotate, screen=screen)
    frame = scrolling_frame(display)
    display.show_frame(frame, 0)
    display.scroll(SCROLL_PAUSE_S + 5)
    [(patch, at)] = screen.patches
    # The patch is exactly what the whole board, turned the same way, has there.
    whole = FakeScreen()
    ScreenDisplay(rotate=rotate, screen=whole).show(frame.at(SCROLL_PAUSE_S + 5))
    expected = whole.frames[0].crop((*at, at[0] + patch.width, at[1] + patch.height))
    assert at == lands_at
    assert patch.tobytes() == expected.tobytes()


def test_a_still_board_stops_the_scrolling():
    screen = PatchingScreen()
    display = ScreenDisplay(screen=screen)
    display.show_frame(scrolling_frame(display), 0)
    display.show(board_image(display))
    assert not display.scrolling
    display.scroll(SCROLL_PAUSE_S + 5)
    assert screen.patches == []


def test_pygame_screen_updates_part_of_a_frame_headless(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from twobells.board.displays.screen import PygameScreen

    screen = PygameScreen()
    try:
        screen.blit(Image.new("RGB", (200, 100), SCREEN_RGB["black"]))
        screen.patch(Image.new("RGB", (10, 5), SCREEN_RGB["yellow"]), (50, 20))
        surface = pygame.display.get_surface()
        width, height = surface.get_size()
        left, top = (width - 200) // 2, (height - 100) // 2
        assert tuple(surface.get_at((left + 50, top + 20)))[:3] == SCREEN_RGB["yellow"]
        assert tuple(surface.get_at((left + 49, top + 20)))[:3] == SCREEN_RGB["black"]
        assert tuple(surface.get_at((left + 60, top + 20)))[:3] == SCREEN_RGB["black"]
    finally:
        pygame.display.quit()


# The split-flap look: a changed field's tiles turn over a frame at a time.

from twobells.board.flaps import FLAP_FRAME_S, FLAP_STEPS, flap_frames  # noqa: E402
from twobells.board.render import SCREEN_ONLY_RGB, SCREEN_PALETTE  # noqa: E402
from twobells.board.splitflap import split_flap_frame  # noqa: E402
from twobells.board.view import BoardView, Row, Section  # noqa: E402


def flap_board(time, clock="07:03:15"):
    trains = Section("Trains", (Row(time, "Hadfield", "On time"),), "No trains")
    return BoardView("GLO > MAN", (trains, Section("Buses", (), "No buses", mode="bus")), "07:03", clock)


@pytest.mark.parametrize("panel", [HDMI_1280X400, HDMI_1920X440], ids=lambda p: p.name)
def test_a_changed_time_turns_over_in_a_few_frames_then_the_screen_rests(panel):
    screen = PatchingScreen()
    display = ScreenDisplay(screen=screen, panel=panel)
    display.show_frame(split_flap_frame(flap_board("07:12"), SCREEN_PALETTE, panel), 100)
    assert not display.scrolling  # nothing to move: the loop sleeps until the next tick
    frame = split_flap_frame(flap_board("07:42", "07:03:16"), SCREEN_PALETTE, panel)
    display.show_frame(frame, 101)
    assert display.scrolling  # the loop draws frames between ticks while it turns
    k = 0
    while display.scrolling:
        k += 1
        display.scroll(101 + k * FLAP_FRAME_S)
    turns = flap_frames("07:12", "07:42")
    assert k == len(turns) - 1 and len(turns) <= FLAP_STEPS and k * FLAP_FRAME_S < 1
    [box] = {flap.box for flap in frame.flaps if flap.text == "07:42"}
    assert {at for _, at in screen.patches} == {box[:2]}  # only the time's tiles are drawn again
    # The last frame leaves the time just as the whole board draws it.
    whole = FakeScreen()
    ScreenDisplay(screen=whole, panel=panel).show_frame(frame, 101)
    last, at = screen.patches[-1]
    assert last.tobytes() == whole.frames[0].crop((*at, at[0] + last.width, at[1] + last.height)).tobytes()


def test_the_split_flap_looks_tiles_keep_their_letters_readable():
    tile = "#%02x%02x%02x" % SCREEN_ONLY_RGB["tile"]
    hexes = {name: "#%02x%02x%02x" % rgb for name, rgb in SCREEN_RGB.items()}
    assert contrast(hexes["white"], tile) >= 4.5  # the letters
    assert contrast(hexes["yellow"], tile) >= 4.5  # a late status
    assert contrast(hexes["black"], hexes["yellow"]) >= 4.5  # Cancelled, on amber tiles
    assert contrast(hexes["red"], tile) < 4.5  # why the look offers no red accent


def test_a_screen_shows_the_split_flap_looks_tiles():
    screen = FakeScreen()
    display = ScreenDisplay(screen=screen)
    image = board_image(display)
    image.putpixel((1, 0), display.palette.tile)
    display.show(image)
    assert screen.frames[0].getpixel((1, 0)) == SCREEN_ONLY_RGB["tile"]


# Each second, only the parts of the board that changed go to the screen.

from twobells.board.displays.screen import MOST_PUSHED, changed_boxes  # noqa: E402
from twobells.board.themes import THEMES  # noqa: E402


class CanvasScreen(PatchingScreen):
    """A screen keeping what it shows, as a real one does."""

    def blit(self, image):
        super().blit(image)
        self.canvas = image.copy()

    def patch(self, image, at):
        super().patch(image, at)
        self.canvas.paste(image, at)

    def update(self, parts):
        super().update(parts)
        for image, at in parts:
            self.canvas.paste(image, at)


def whole(frame, seconds, **display):
    """`frame` at `seconds` as the screen shows it drawn whole."""
    screen = FakeScreen()
    ScreenDisplay(screen=screen, **display).show_frame(frame, seconds)
    return screen.frames[0]


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
@pytest.mark.parametrize("look", ["sign", "flap"])
def test_a_new_second_puts_only_what_changed_on_the_screen(rotate, look):
    screen = CanvasScreen()
    display = ScreenDisplay(rotate=rotate, panel=HDMI_1920X440, screen=screen)
    draw = THEMES[look].frame
    display.show_frame(draw(flap_board("07:12"), SCREEN_PALETTE, HDMI_1920X440), 100)
    later = draw(flap_board("07:12", "07:03:16"), SCREEN_PALETTE, HDMI_1920X440)
    display.show_frame(later, 101)
    assert len(screen.frames) == 1  # the whole board only the once
    [parts] = screen.updates
    area = sum(image.width * image.height for image, _ in parts)
    assert 0 < area < 0.05 * 1920 * 440  # the clock's seconds, not the board
    # The screen shows just what drawing the whole board would.
    assert screen.canvas.tobytes() == whole(later, 101, rotate=rotate, panel=HDMI_1920X440).tobytes()


def test_a_board_mostly_changed_is_drawn_whole():
    screen = PatchingScreen()
    display = ScreenDisplay(screen=screen)
    display.show(board_image(display))
    changed = Image.new("P", display.panel.size, display.palette.accent)
    display.show(changed)
    assert len(screen.frames) == 2 and screen.updates == []
    assert screen.frames[1].getpixel((640, 200)) == SCREEN_RGB["yellow"]


def test_a_board_unchanged_puts_nothing_on_the_screen():
    screen = PatchingScreen()
    display = ScreenDisplay(screen=screen)
    display.show(board_image(display))
    display.show(board_image(display))
    assert len(screen.frames) == 1 and screen.updates == []


def test_text_scrolled_between_seconds_counts_as_on_the_screen():
    screen = CanvasScreen()
    display = ScreenDisplay(screen=screen)
    frame = scrolling_frame(display)
    display.show_frame(frame, 0)
    display.scroll(SCROLL_PAUSE_S + 1)
    assert screen.patches  # the text moved
    display.show_frame(frame, SCROLL_PAUSE_S + 1)  # the next second, where it has got to
    assert screen.updates == [] and len(screen.frames) == 1
    display.show_frame(frame, SCROLL_PAUSE_S + 2)
    assert screen.canvas.tobytes() == whole(Frame(frame.at(SCROLL_PAUSE_S + 2)), 0).tobytes()


def test_changes_are_found_band_by_band():
    old = Image.new("P", (200, 100), 0)
    new = old.copy()
    new.putpixel((10, 5), 1)
    new.putpixel((150, 30), 1)  # in the same band of rows: one box round both
    new.putpixel((60, 45), 1)  # in the next band: a box of its own
    assert changed_boxes(old, new, band=40) == [(10, 5, 151, 31), (60, 45, 61, 46)]
    assert changed_boxes(old, old.copy()) == []
    assert 0 < MOST_PUSHED <= 1


def test_pygame_screen_updates_several_parts_at_once_headless(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from twobells.board.displays.screen import PygameScreen

    screen = PygameScreen()
    try:
        screen.blit(Image.new("RGB", (200, 100), SCREEN_RGB["black"]))
        screen.update([(Image.new("RGB", (10, 5), SCREEN_RGB["yellow"]), (50, 20)),
                       (Image.new("RGB", (4, 4), SCREEN_RGB["red"]), (150, 80))])
        surface = pygame.display.get_surface()
        width, height = surface.get_size()
        left, top = (width - 200) // 2, (height - 100) // 2
        assert tuple(surface.get_at((left + 50, top + 20)))[:3] == SCREEN_RGB["yellow"]
        assert tuple(surface.get_at((left + 153, top + 83)))[:3] == SCREEN_RGB["red"]
        assert tuple(surface.get_at((left + 100, top + 50)))[:3] == SCREEN_RGB["black"]
    finally:
        pygame.display.quit()


def test_timings_say_how_much_of_the_board_went_to_the_screen(caplog):
    caplog.set_level("DEBUG", logger="twobells.timings")
    display = ScreenDisplay(screen=PatchingScreen())
    display.show(board_image(display))
    changed = board_image(display, accent_at=(5, 5))
    display.show(changed)
    [whole_board, bands] = caplog.records
    assert whole_board.args == () and "whole" in whole_board.msg
    assert bands.args[:2] == (1, 10)  # type: ignore[index] - one band of the 400 rows' 10 changed


def test_weather_moves_between_ticks_and_clears_without_trails():
    from dataclasses import replace

    screen = CanvasScreen()
    display = ScreenDisplay(screen=screen, panel=HDMI_1920X440)
    draw = THEMES["sign"].frame
    view = replace(flap_board("07:12"), weather_effect="rain", scroll=False)
    rain = draw(view, SCREEN_PALETTE, display.panel)
    display.show_frame(rain, 100)
    assert display.scrolling
    first = screen.canvas.tobytes()
    display.scroll(100.4)
    assert screen.canvas.tobytes() != first
    assert screen.canvas.tobytes() == whole(rain, 100.4, panel=display.panel).tobytes()
    clear = draw(replace(view, weather_effect=None), SCREEN_PALETTE, display.panel)
    display.show_frame(clear, 101)
    assert not display.scrolling
    assert screen.canvas.tobytes() == whole(clear, 101, panel=display.panel).tobytes()
