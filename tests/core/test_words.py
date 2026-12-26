import pytest

from twobells.core import words
from twobells.core.model import Departure, Status


@pytest.mark.parametrize("status, expected, said", [
    (Status.ON_TIME, None, "On time"),
    (Status.LATE, "17:54", "Exp 17:54"),
    (Status.LATE, None, "Delayed"),
    (Status.CANCELLED, None, "Cancelled"),
    (Status.UNKNOWN, None, "No report"),
])
def test_status_words_are_the_station_board_s(status, expected, said):
    assert words.status(Departure("train", "Northern", "Manchester Piccadilly", "17:47", expected, status)) == said


def test_expected_in_full_for_screen_readers():
    assert words.expected_spoken("17:54") == "Expected 17:54"


def test_leave_words():
    assert words.leave_by("17:40") == "Leave by 17:40"
    assert words.leave_in(4) == "Leave in 4 min"
    assert words.leave_in(685) == "Leave in 11 h 25 min"
    assert words.leave_in(0) == "Leave now"


@pytest.mark.parametrize("minutes, said", [
    (1, "1 min"), (59, "59 min"), (60, "1 h"), (61, "1 h 1 min"), (705, "11 h 45 min"), (1439, "23 h 59 min"),
    (1440, "1 d"), (1445, "1 d 5 min"), (1620, "1 d 3 h"), (3065, "2 d 3 h 5 min"),
])
def test_a_countdown_over_an_hour_is_split_into_days_hours_and_minutes(minutes, said):
    assert words.span(minutes) == said
    assert words.due_in(minutes) == said
    assert words.leave_in(minutes) == f"Leave in {said}"
