"""In-memory board previews for a signed-in settings page.

Draw only sample departures. No source, reset code, hardware or state file is
consulted. The PNG lives briefly under a random same-origin address and can
only be read by the session that made it.
"""

from __future__ import annotations

import html
import io
import secrets
import threading
import time

from ..board.config import Settings
from ..board.names import DISPLAY_PANELS
from ..board.render import SCREEN_PALETTE, Palette
from ..board.view import build_view
from ..core.model import Departure, Status, Strip, shift, strip_key
from ..core.walk import WalkTimes
from ..settings.schema import BOARD_DEFAULTS

# The board's renderers share cached fonts, so draw one image at a time.
_DRAW = threading.Lock()
_KEEP = 4
_LIFETIME = 300
_SAMPLES = {
    "train": ("Northern", "Manchester Piccadilly", "07:12"),
    "bus": ("341", "Hyde", "07:20"),
    "metro": ("Blue", "Altrincham", "07:16"),
}


def _rows(mode: str, count: int) -> list[Departure]:
    service, destination, first = _SAMPLES[mode]
    rows = []
    for i in range(count):
        due = shift(first, 12 * i)
        status = (Status.ON_TIME, Status.LATE, Status.CANCELLED)[i % 3]
        rows.append(Departure(mode, service, destination, due, shift(due, 4) if status == Status.LATE else None,
                              status, platform="1" if mode != "bus" else None, stop="A" if mode != "train" else None,
                              calling_at="Dinting, Hadfield, Manchester Piccadilly" if mode == "train" else None))
    return rows


def _png(settings: Settings, data: dict) -> tuple[bytes, str]:
    board = settings.board
    panel = DISPLAY_PANELS[settings.display]
    # Before setup, show a sample train section so the look can still be tried.
    departures = {}
    for mode in board.modes or ("train",):
        count = data.get(mode, {}).get("rows", BOARD_DEFAULTS[mode]["rows"])
        departures[mode] = _rows(mode, min(count, 6))
    strips = {strip_key(rows[0]): Strip("2 stops away", 5, 3, 1) for rows in departures.values() if rows}
    view = build_view(
        "Sample departures", departures, "07:03", set(), WalkTimes(5, {"A": 8}, {"A": 6}),
        board.theme.wording, clock=None if panel.epaper else "07:03:15",
        strips=strips, stop_names={"A": "Henry Street"}, rain="Rain likely", show=board.show,
        scroll=board.scrolling, leave=board.leave, empty_state=board.empty_state,
    )
    palette = Palette(white=0, black=1, accent=2) if panel.epaper else SCREEN_PALETTE
    image = board.theme.render(view, palette.with_preview(settings.accent), panel)
    output = io.BytesIO()
    image.save(output, format="PNG")
    limits = board.theme.row_limits(view, panel)
    counts = []
    for section in view.sections:
        total = len(section.rows)
        visible = min(total, limits[section.mode])
        counts.append(f"{section.label} {visible} of {total} shown ({total - visible} hidden).")
    return output.getvalue(), " ".join(counts)


class Previews:
    """A bounded store of recent preview images, never of settings or keys."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self._images: dict[tuple[str, str], tuple[float, bytes]] = {}
        self._lock = threading.Lock()

    def board(self, csrf: str, settings: Settings, data: dict) -> str:
        panel = DISPLAY_PANELS[settings.display]
        with _DRAW:
            image, counts = _png(settings, data)
        path = self.prefix + secrets.token_hex(16) + ".png"
        with self._lock:
            if len(self._images) >= _KEEP:
                del self._images[next(iter(self._images))]
            self._images[csrf, path] = time.monotonic() + _LIFETIME, image
        label = html.escape(settings.board.theme.label)
        return (f'<figure class="board-preview"><img src="{html.escape(path)}" width="{panel.width}" '
                f'height="{panel.height}" alt="Sample departures in the {label} look">'
                f'<figcaption>{label}, {panel.width} × {panel.height} pixels. '
                f'Sample departures and walk times, shown upright. {html.escape(counts)}</figcaption></figure>')

    def read(self, csrf: str, path: str) -> bytes | None:
        with self._lock:
            expires, image = self._images.get((csrf, path), (0, None))
            return image if expires > time.monotonic() else None
