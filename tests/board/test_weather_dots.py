import pytest

from twobells.board.weather_dots import weather_dots

EFFECTS = ("clear", "cloud", "fog", "rain", "snow", "storm")


@pytest.mark.parametrize("width,height", [(480, 110), (426, 133)])
@pytest.mark.parametrize("effect", EFFECTS)
def test_weather_is_sparse_moves_and_replays_at_the_same_time(width, height, effect):
    for day in (True, False):
        frames = []
        for seconds in (0, 1 / 15, 8, 86399.9):
            dots = weather_dots(effect, width, height, seconds, day)
            assert 0 < len(dots) < width * height // 50
            assert all(0 <= x < width and 0 <= y < height for x, y in dots)
            frames.append(dots)
        assert frames[0] != frames[2]
        assert frames[1] == weather_dots(effect, width, height, 1 / 15, day)


def test_clear_sky_changes_at_night():
    assert weather_dots("clear", 480, 110, 0, True) != weather_dots("clear", 480, 110, 0, False)


def test_a_storm_moves_without_flashing_the_board():
    counts = [len(weather_dots("storm", 480, 110, frame / 15, True)) for frame in range(150)]
    assert max(counts) < min(counts) * 1.1


def test_unknown_conditions_leave_the_background_blank():
    assert not weather_dots("unknown", 480, 110, 0, True)


@pytest.mark.parametrize("effect", EFFECTS)
@pytest.mark.parametrize("width,height", [(480, 110), (426, 133)])
def test_strong_wind_moves_across_the_existing_weather(effect, width, height):
    gusts = []
    for seconds in (0, 1, 86399.9):
        normal = weather_dots(effect, width, height, seconds, True)
        windy = weather_dots(effect, width, height, seconds, True, strong_wind=True)
        assert normal < windy
        assert all(0 <= x < width and 0 <= y < height for x, y in windy)
        gusts.append(windy - normal)
    assert gusts[0] != gusts[1]


@pytest.mark.parametrize("effect", ["rain", "storm"])
def test_wind_changes_vertical_streaks_to_longer_diagonal_streaks(effect):
    calm = weather_dots(effect, 480, 110, 0, True)
    windy = weather_dots(effect, 480, 110, 0, True, slant_rain=True)
    assert {(0, 0), (0, 1), (0, 2), (0, 3)} <= weather_dots(effect, 480, 110, 0.1, True)
    assert {(0, 0), (0, 1), (0, 2), (1, 3), (1, 4), (2, 5)} <= weather_dots(
        effect, 480, 110, 0.1, True, slant_rain=True)
    assert len(windy) > len(calm)


@pytest.mark.parametrize("effect", ["rain", "storm"])
def test_wet_wind_keeps_the_gusts_but_drops_the_leaves(effect):
    for second in (0, 1, 12):
        wet = weather_dots(effect, 480, 110, second, True, slant_rain=True)
        windy = weather_dots(effect, 480, 110, second, True, slant_rain=True, strong_wind=True)
        # Only the five gust bands should gain dots when wind is added to rain.
        bands = [range(4 + i * 98 // 5, 13 + i * 98 // 5) for i in range(5)]
        extra = windy - wet
        assert all(any(y in band for band in bands) for _, y in extra)
        assert all(any(y in band for _, y in extra) for band in bands)
