"""The quiet platform on the dot-matrix board, in LED dots."""

import math

from PIL import Image, ImageDraw

PLATFORM_HEIGHT = 52


DEFAULT_DAYLIGHT = (7 * 60, 19 * 60)


def _sky(pen: ImageDraw.ImageDraw, centre: int, span: int, minutes: int, daylight: tuple[int, int] | None,
         show_birds: bool) -> None:
    rise, sunset = daylight or DEFAULT_DAYLIGHT
    if rise <= minutes < sunset:
        # Low sun at either end of the day. Keep the rays clear of the canopy.
        progress = (minutes - rise) / (sunset - rise)
        x = centre + (-58 if progress < 0.5 else 58)
        y = 10 + round(5 * abs(2 * progress - 1))
        pen.ellipse((x - 5, y - 5, x + 5, y + 5), 1)
        for angle in range(0, 360, 45):
            dx, dy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            pen.line([(x + round(r * dx), y + round(r * dy)) for r in (8, 10)], 1)
        if not show_birds:
            return
        for dx, y in ((39, 11), (50, 6), (65, 15)):
            x = centre + (dx if progress < 0.5 else -dx)
            pen.line((x - 4, y, x - 2, y, x, y + 2, x + 2, y, x + 4, y), 1)
        return

    for dx, y in ((-134, 24), (-103, 6), (-86, 20), (-28, 9), (86, 6), (111, 21), (148, 11), (-145, 7), (55, 20)):
        if abs(dx) < span:
            x = centre + dx
            pen.line((x - 1, y, x + 1, y), 1)
            pen.line((x, y - 1, x, y + 1), 1)
    pen.ellipse((centre - 67, 0, centre - 49, 18), 1)
    pen.ellipse((centre - 60, -3, centre - 45, 13), 0)


def draw_platform(draw: ImageDraw.ImageDraw, width: int, top: int, ink: int, time: str,
                  daylight: tuple[int, int] | None = None, *, show_birds: bool = True) -> None:
    """Keep the station at full size, bringing the furniture in on the pHAT."""
    # A mask lets us cut the crescent out and clear the clock face in any palette.
    scene = Image.new("1", (width, PLATFORM_HEIGHT))
    pen = ImageDraw.Draw(scene)
    centre = width // 2
    span = min(175, centre - 6)
    pen.line((centre - span, 51, centre + span, 51), 1)

    hour, minute = map(int, time.split(":")[:2])
    _sky(pen, centre, span, hour * 60 + minute, daylight, show_birds)

    for x in (centre - min(130, span - 5), centre + min(110, span - 14)):
        pen.line((x, 50, x, 27, x + 2, 25, x + 9, 25), 1)
        pen.rectangle((x + 5, 26, x + 12, 27), 1)
    for x in (centre - min(100, span - 12), centre + min(73, span - 40)):
        pen.rectangle((x, 42, x + 20, 45), outline=1)
        pen.line((x - 2, 47, x + 22, 47), 1)
        for leg in (x + 2, x + 18):
            pen.line((leg, 47, leg, 50), 1)

    # Canopy, ticket office and the clock above the door.
    for x in (centre - 41, centre + 41):
        pen.rectangle((x, 28, x + 2, 51), outline=1)
        pen.line((x - 10, 28, x, 38, x + 10, 28), 1)
    pen.line((centre - 60, 28, centre + 62, 28), 1)
    pen.line((centre - 57, 26, centre + 59, 26), 1)
    pen.rectangle((centre - 26, 29, centre + 27, 51), outline=1)
    for x in (centre - 22, centre + 10):
        pen.rectangle((x, 34, x + 13, 44), outline=1)
        pen.line((x + 6, 34, x + 6, 44), 1)
        pen.line((x, 38, x + 13, 38), 1)
    pen.rectangle((centre - 5, 34, centre + 6, 51), outline=1)
    pen.rectangle((centre - 3, 36, centre + 4, 44), outline=1)
    pen.ellipse((centre - 10, 12, centre + 10, 32), 0, 1)
    for degrees, length in (((hour % 12) * 30 + minute / 2, 5), (minute * 6, 8)):
        angle = math.radians(degrees)
        tip = centre + round(length * math.sin(angle)), 22 - round(length * math.cos(angle))
        pen.line([(centre, 22), tip], 1)
    draw.bitmap((0, top), scene, fill=ink)
