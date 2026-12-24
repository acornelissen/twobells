"""The quiet platform on the dot-matrix board, in LED dots."""

from PIL import Image, ImageDraw

PLATFORM_HEIGHT = 52


def draw_platform(draw: ImageDraw.ImageDraw, width: int, top: int, ink: int) -> None:
    """Keep the station at full size, bringing the furniture in on the pHAT."""
    # A mask lets us cut the crescent out and clear the clock face in any palette.
    scene = Image.new("1", (width, PLATFORM_HEIGHT))
    pen = ImageDraw.Draw(scene)
    centre = width // 2
    span = min(175, centre - 6)
    pen.line((centre - span, 51, centre + span, 51), 1)

    for dx, y in ((-134, 24), (-103, 6), (-86, 20), (-28, 9), (86, 6), (111, 21), (148, 11), (-145, 7), (55, 20)):
        if abs(dx) < span:
            x = centre + dx
            pen.line((x - 1, y, x + 1, y), 1)
            pen.line((x, y - 1, x, y + 1), 1)
    pen.ellipse((centre - 67, 0, centre - 49, 18), 1)
    pen.ellipse((centre - 60, -3, centre - 45, 13), 0)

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
    pen.line((centre - 5, 18, centre, 22, centre + 6, 17), 1)
    draw.bitmap((0, top), scene, fill=ink)
