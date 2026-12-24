"""Names for the codes in the settings, from local data only: the bundled
station list, and the bus timetable in the store for the stops. The
settings site never connects out (a Pi's can't), so these are all it has.

The timetable can be megabytes, and the pages that name stops are drawn
on every visit, so what they need of it (when it was built, what for, and
the names of your stops) is kept, until the file changes. It is read
without its journeys, which a Pi's small web server hasn't the memory to
hold.
"""

from __future__ import annotations

import threading
from functools import cache
from pathlib import Path

from ..core.places import bundled_stations
from ..timetable import build as timetable
from ..timetable.model import Journey, Schedule

# The longest name shown, as the wizard's (setup/api.py).
NAME_LENGTH = 80

_lock = threading.Lock()
# An empty set means every call ends here, passes or only sets down.
# An absent code has no calls. None means there were too many to tell.
Boarding = dict[str, set[str] | None]
_kept: tuple[tuple[str, int, int], frozenset[str], Schedule | None, Boarding] | None = None


@cache
def _stations() -> dict[str, str]:
    """Each station's name by its code, from the bundled list."""
    return {code: name for name, code, _, _ in bundled_stations()}


def station_name(code: str) -> str | None:
    """The name of the station with `code` (upper case), or None if the bundled list hasn't it."""
    try:
        return _stations().get(code)
    except (OSError, ValueError):  # the list is part of the package; the pages can do without
        return None


def station(code: str) -> str:
    """A station code with its name, like "Glossop (GLO)", or the code alone."""
    name = station_name(code)
    return f"{name} ({code})" if name else code


def coverage(folder: Path | str, watch: frozenset[str]) -> tuple[Schedule | None, Boarding]:
    """Keep one slim timetable and the boardable destinations at just
    the requested stops. Neither names nor filter changes require a second
    pass. The lock also keeps concurrent readers within the Pi's memory."""
    global _kept
    path = Path(folder) / timetable.FILE_NAME
    boarding: Boarding = {}

    def visit(journey: Journey) -> None:
        if journey.inbound_only:
            return
        for i, call in enumerate(journey.calls):
            if call.atco not in watch:
                continue
            destinations = boarding.setdefault(call.atco, set())
            if destinations is None or i == len(journey.calls) - 1 or i in journey.non_boarding:
                continue
            if len(destinations) >= 128 or not isinstance(journey.destination, str) or len(journey.destination) > 80:
                boarding[call.atco] = None
            else:
                destinations.add(journey.destination)

    if len(watch) > 32:
        watch = frozenset()  # still show names, but omit the diagnostic
    with _lock:
        try:
            found = path.stat()
        except OSError:
            return None, {}
        key = (str(path), found.st_mtime_ns, found.st_size)
        if _kept is not None and _kept[0] == key and watch <= _kept[1]:
            return _kept[2], _kept[3]
        slim = timetable.load(folder, journeys=False, visit=visit if watch else None, keep_stops=True)
        if slim is None:
            boarding.clear()
        _kept = (key, watch, slim, boarding)
        return slim, boarding


def schedule(folder: Path | str) -> Schedule | None:
    """The saved timetable without journeys or roads, or None if unreadable."""
    return coverage(folder, frozenset())[0]


def stop_names(folder: Path | str) -> dict[str, str]:
    """{ATCO code: name} of the stops in the bus timetable; empty without one."""
    found = schedule(folder)
    if found is None:
        return {}
    return {atco: str(place.name)[:NAME_LENGTH] for atco, place in found.positions.items() if place.name}
