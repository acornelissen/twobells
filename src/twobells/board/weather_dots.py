"""Moving weather behind the sign, in LED dots before the lettering is masked."""

import math


def _shape(*rows: str) -> tuple[tuple[int, int], ...]:
    return tuple((x, y) for y, row in enumerate(rows) for x, bit in enumerate(row) if bit == "#")


_SUN = _shape(
    ".......#.......",
    ".......#.......",
    "..#.........#..",
    "...#..###..#...",
    "....##...##....",
    "....#.....#....",
    "...#.......#...",
    "##.#.......#.##",
    "...#.......#...",
    "....#.....#....",
    "....##...##....",
    "...#..###..#...",
    "..#.........#..",
    ".......#.......",
    ".......#.......",
)
_BIRD = _shape("##...##", "..#.#..", "...#...")
_STAR = _shape(".#.", "###", ".#.")
_CLOUD = _shape(
    "..........#####........",
    "........##.....#.......",
    ".......#........#......",
    "....###..........###...",
    "...#................#..",
    "..#..................#.",
    "..#..................#.",
    "...##################..",
)
_WISP = _shape(
    ".....####......",
    "....#....#.....",
    "..##......###..",
    ".#...........#.",
    "..###########..",
)
_BOLT = _shape(
    "...###.",
    "..###..",
    ".###...",
    ".######",
    "....##.",
    "...##..",
    "..##...",
    ".#.....",
)


_GUST = _shape(
    "...................###.",
    "..................#...#",
    "......................#",
    "....##################.",
    ".......................",
    "#################......",
    ".................#.....",
    ".............#...#.....",
    "..............###......",
)
_LEAVES = (
    _shape("...###", "..###.", ".###..", "#....."),
    _shape("....##", "####.."),
    _shape(".###..", "..###.", "....##"),
    _shape(".#.", ".##", ".##", ".#.", "#.."),
)


def _cloud_position(i: int, width: int, height: int, seconds: float) -> tuple[int, int]:
    level = i % 3
    return int(i * width / 7 + seconds * (1 + level)), 4 + level * height // 5 + i % 4


def weather_dots(effect: str, width: int, height: int, seconds: float, day: bool, *,
                 platform: bool = False, slant_rain: bool = False, strong_wind: bool = False) -> set[tuple[int, int]]:
    """Position every dot by the board's clock so missed frames don't slow the weather."""
    dots: set[tuple[int, int]] = set()

    def stamp(shape: tuple[tuple[int, int], ...], x: int, y: int) -> None:
        dots.update(((x + dx) % width, (y + dy) % height) for dx, dy in shape)

    if effect == "clear" and day:
        if not platform:
            stamp(_SUN, width * 3 // 4, 5)
        for dx, dy in ((0, 0), (11, 5), (23, 2)):
            stamp(_BIRD, int(seconds * 3) + dx, height // 4 + dy)
    elif effect == "clear":
        for i in range(40):
            x = int(i * 0.618034 * width + seconds / 2) % width
            y = int(i * 0.414214 * height) % height
            if i % 5 == 0:
                stamp(_STAR, x, y)
            else:
                dots.add((x, y))
    elif effect == "fog":
        for i in range(17):
            x = int(i * 0.618034 * width + seconds * (1 + i % 3))
            y = (i * 31 + 8) % height
            length = 14 + i * 13 % 31
            dots.update(((x + dx) % width, y) for dx in range(length))
            dots.update(((x + dx) % width, (y + 3) % height) for dx in range(-6, length // 2))
    elif effect in ("cloud", "storm"):
        # A bolt travels with its cloud throughout the storm.
        for i in range(7):
            # Keep clouds on the same level moving together so they never overlap.
            x, y = _cloud_position(i, width, height, seconds)
            stamp(_WISP if i % 2 else _CLOUD, x, y)
            if effect == "storm" and i % 2 == 0:
                stamp(_BOLT, x + 8, y + 9)

    if effect == "snow":
        for i in range(78):
            x = i * 0.618034 * width + seconds * 2 + 3 * math.sin(seconds + i)
            y = i * 0.414214 * height + seconds * (4 + i % 4)
            if i % 7 == 0:
                stamp(_STAR, int(x), int(y))
            else:
                dots.add((int(x) % width, int(y) % height))
    elif effect in ("rain", "storm"):
        # Keep each streak on its own path, including as it crosses the bottom edge.
        count, speed, slope, length = (104, 54, 0.45, 6) if slant_rain else (65, 34, 0, 4)
        for i in range(count):
            fall = int(i * 0.414214 * height + seconds * (speed + (i * 7) % 13))
            for dy in range(length + i % 2):
                lap, row = divmod(fall - dy, height)
                x = int((i * 0.618034 + lap * 0.271828) * width + slope * row)
                dots.add((x % width, row))
    if strong_wind:
        # Gusts overtake the leaves, which rise, fall and turn as they travel.
        for i in range(5):
            x = int(i * width / 5 + seconds * 42 + 12 * math.sin(seconds + i))
            y = 4 + i * (height - 12) // 5
            stamp(_GUST, x, y)
    if strong_wind and effect not in ("rain", "storm"):
        for i in range(9):
            x = int(i * width * 0.618034 + seconds * (23 + i))
            y = int((i + 0.5) * height / 9 + 5 * math.sin(seconds * 2 + i))
            stamp(_LEAVES[(int(seconds * 4) + i) % len(_LEAVES)], x, y)
    return dots
