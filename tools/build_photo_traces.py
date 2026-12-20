"""Normalize existing trace ink on the three main board restorations."""

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from tools import back_traces, front_traces as paths

# Match the highlights on the separate cache board. Only the centers are
# opaque. Retain the subpixel edges of the original one- and two-pixel runs.
TRACE_GOLD = (255, 210, 26)

C4 = (189, 154, 227, 178)
C8 = (467, 308, 490, 342)
CAPACITORS = (C4, (322, 340, 345, 372), (323, 461, 346, 493), C8)
C10 = (830, 486, 852, 520)

# Areas with the same yellow/green range as the routing. Exclude the gold
# contacts, header pins, capacitors, resistor bands and printed legends.
FRONT_HARDWARE = (
    (1529, 594, 2070, 665), (627, 73, 1101, 150), (495, 578, 911, 632),
    (914, 578, 945, 606), (426, 139, 472, 158),
    (492, 96, 581, 118), (492, 136, 580, 156),
    (581, 69, 627, 151), (72, 312, 96, 612),
    *CAPACITORS, (876, 291, 941, 319),
    (517, 195, 707, 382),
    (1112, 113, 1196, 134), (1117, 136, 1141, 201), (1199, 110, 1277, 136),
    (1313, 110, 1382, 136), (1363, 149, 1385, 184),
    (1384, 114, 1469, 136), (1516, 118, 1566, 150), (1618, 129, 1642, 167), (1618, 208, 1642, 249),
    (1775, 92, 1817, 111), (1961, 78, 2031, 104),
    (2033, 78, 2143, 187), (2055, 187, 2143, 231), (1953, 262, 2029, 285), (1980, 285, 2085, 325),
    (2070, 262, 2130, 321), (1422, 289, 1446, 361), (1528, 325, 1553, 391),
    (1555, 397, 1641, 418), (1632, 481, 1650, 536), (1560, 545, 1600, 565),
    (1649, 554, 1932, 583), (1969, 553, 2093, 581), (1901, 339, 1931, 540),
)
EXCLUDE = {
    "front": FRONT_HARDWARE + (
        (1849, 152, 1869, 204),
        (1106, 214, 1314, 224), (1150, 419, 1375, 517),
        (772, 302, 799, 347), (772, 440, 799, 486), (1093, 374, 1117, 415),
        (1412, 305, 1436, 346), (1412, 443, 1436, 485),
        (1420, 501, 1442, 563), (1313, 599, 1408, 629),
    ),
    "front_exposed": FRONT_HARDWARE + (
        (1856, 152, 1876, 204),
        (1106, 214, 1314, 242),
        C10, (759, 542, 854, 577), (1002, 437, 1026, 499),
        (1030, 309, 1241, 358), (1030, 430, 1241, 482), (1030, 564, 1241, 615),
        (1080, 613, 1155, 637), (1266, 474, 1292, 535),
    ),
    "back": (
        (110, 608, 650, 672), (1194, 584, 1218, 609), (1243, 609, 1278, 640),
        (1726, 273, 1786, 411), (1421, 163, 1473, 189), (1070, 242, 1119, 276),
        (902, 298, 940, 318), (902, 350, 940, 369), (905, 81, 944, 102),
        (351, 210, 416, 237), (246, 577, 288, 602),
    ),
}


def trace_mask(image: Image.Image, view: str) -> Image.Image:
    # Gold mixed with the green solder mask retains red, even on dim runs.
    # Subtracting blue rejects white text, solder, and the neutral IC faces.
    red, green, blue = image.split()
    signal = ImageChops.subtract(ImageChops.darker(red, green), blue)
    signal = ImageChops.multiply(signal, blue.point(lambda p: (55 - p) * 8))
    for box in EXCLUDE[view]:
        signal.paste(0, box)
    # Use local contrast so a dim run can reach full opacity without turning
    # the fringes of brighter runs into additional copper.
    peak = signal.filter(ImageFilter.MaxFilter(3))
    floor = peak.point(lambda p: 255 if p < 51 else 8 + 0.30 * p)
    return ImageChops.subtract(signal, floor).point(lambda p: 6 * (p - 5))


def paint_traces(image: Image.Image, view: str) -> None:
    image.paste(TRACE_GOLD, (0, 0, *image.size), trace_mask(image, view))
    if view == "back":
        redraw_u58_u57(image)
        redraw_details(image, view, back_traces.detail_areas())
    else:
        redraw_front(image, view)
        redraw_details(image, view, paths.detail_areas(view))


def trace_coverage(tracks: Image.Image, size: tuple[int, int]) -> Image.Image:
    return tracks.resize(size, Image.Resampling.LANCZOS).point(lambda p: 255 if p > 223 else p)


def redraw_u58_u57(image: Image.Image) -> None:
    """Rebuild the interleaved runs visible between the two rear HCT573s."""
    box = (1446, 442, 1495, 529)
    gap = image.crop(box)
    red, _, blue = gap.split()
    # Keep the silver leads and the via above the first run. Sample the local
    # solder mask through the old broken strokes, retaining the package shadows.
    board = blue.point(lambda p: (60 - p) * 12)
    old = ImageChops.subtract(red, blue).point(lambda p: (p - 12) * 12)
    bare = gap.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    gap.paste(bare, mask=ImageChops.darker(old, board))

    # In back.jpg the pitch is half the pin pitch. Alternate runs start
    # between U58's pads and reach a U57 pad, or leave U58's pad and pass
    # between the pads on U57. The end pairs of leads are outside this bus.
    tracks = Image.new("L", (gap.width * 4, gap.height * 4))
    draw = ImageDraw.Draw(tracks)
    for row in range(16):
        y = 444.5 + 5.075 * row  # 10.15 pixels between successive leads in back.png
        left, right = (1459, 1494) if row % 2 else (1446, 1480)
        run = ((left, y), (1462, y), (1467, y + 5), (right, y + 5))
        points = [((px - box[0]) * 4 + 2, round((py - box[1]) * 4) + 2) for px, py in run]
        draw.line(points, fill=255, width=7, joint="curve")
    coverage = ImageChops.darker(trace_coverage(tracks, gap.size), board)
    gap.paste(TRACE_GOLD, (0, 0, *gap.size), coverage)
    image.paste(gap, box)


def redraw_front(image: Image.Image, view: str) -> None:
    """Replace the distorted top runs with centerlines measured on the scan."""
    width, height = image.width, 340
    scale = 4
    tracks = Image.new("L", (width * scale, height * scale))
    draw = ImageDraw.Draw(tracks)

    def point(x, y):
        # The oscillator end is slightly further left with the cache installed.
        if view == "front":
            x -= min(8, max(0, (x - 1610) / 35))
        return round(x * scale) + 2, y * scale + 2

    for bank in (paths.LEFT, paths.DECODERS, paths.HEADER, paths.UPPER, paths.MIDDLE, paths.RIGHT):
        for run in bank:
            draw.line([point(*p) for p in run], fill=255, width=7, joint="curve")
    for bank in (paths.LEFT_VIAS, paths.DECODERS_VIAS, paths.HEADER_VIAS,
                 paths.UPPER_VIAS, paths.MIDDLE_VIAS, paths.RIGHT_VIAS):
        for via in bank:
            draw.circle(point(*via), 14, fill=255)
            draw.circle(point(*via), 6, fill=0)

    # Clip at package edges. The cache board hides U18 and the three headers.
    top = image.crop((0, 0, width, height))
    red, green, blue = top.split()
    board = ImageChops.subtract(green, blue).point(lambda p: (p - 12) * 24)
    board = ImageChops.lighter(board, blue.point(lambda p: (24 - p) * 18))
    board = ImageChops.darker(board, blue.point(lambda p: (100 - p) * 8))
    region = Image.new("L", top.size)
    clip = ImageDraw.Draw(region)
    clip.polygon(((43, 182), (565, 80), (2144, 83), (2144, 320), (1499, 320),
                  (1499, 289), (1375, 289), (1375, 309), (1026, 309), (1026, 325), (945, 325), (945, 298),
                  (711, 298), (711, 289), (530, 289), (530, 321), (462, 321),
                  (462, 290), (127, 290), (127, 298), (98, 298), (98, 302),
                  (92, 302), (92, 298), (43, 298)), fill=255)
    for box in EXCLUDE[view]:
        if box == C4:
            x1, y1, x2, y2 = box
            clip.rounded_rectangle((x1, y1, x2 - 1, y2 - 1), radius=10, fill=0)
        else:
            region.paste(0, box)
    # The upper runs pass between the rounded shoulders of R4, C15, C17
    # and R6. The wider color exclusions include their solder pads below.
    region.paste(255, (1112, 110, 1469, 118))
    for box in ((1129, 113, 1177, 118), (1239, 110, 1274, 118),
                (1327, 110, 1363, 118), (1401, 114, 1450, 118)):
        region.paste(0, box)
    offset = 0 if view == "front_exposed" else 7
    # Keep the entire run along the rim of C35, including the step at U6.
    clip.polygon(((90, 299), (110, 291), (127, 289), (127, 298), (98, 302),
                  (98, 339), (90, 339)), fill=255)
    clip.ellipse((51, 261, 93, 303), fill=0)
    for box in ((1640, 113, 1851 - offset, 184), (1640, 190, 1851 - offset, 263),
                (1748 - offset, 280, 1958 - offset, 303), (2043 - offset, 227, 2130, 264)):
        region.paste(0, box)
    if view == "front":
        region.paste(0, (768, 224, 1451, height))
    # Silkscreen shadows in open routing used to punch holes in the copper,
    # especially on the second line above R4. Only the hardware outlines
    # clip these paths. The lettering is printed afterwards.
    for box in ((1101, 85, 1775, 114), (637, 151, 1100, 181), (435, 117, 580, 136)):
        board.paste(255, box)
    # Dark shadows are common around raised parts. Mask the silver leads
    # independently, so the paths reach the lead and resume on its far side.
    for box in ((93, 282, 127, 339), (138, 152, 244, 184),
                (1265, 120, 1316, 207), (1352, 133, 1398, 205),
                (1855 - offset, 124, 1898 - offset, 258),
                (1934 - offset, 168, 1986 - offset, 258)):
        board.paste(blue.crop(box).point(lambda p: (74 - p) * 13), box)
    board = ImageChops.darker(board, region)

    # Suppress the old yellow strokes and their anti-aliased fringes before
    # applying the new gold. Preserve the solder, white legends and shadows.
    old = ImageChops.subtract(red, blue).point(lambda p: (p - 15) * 12)
    old = old.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1))
    top.paste("#005715", (0, 0, width, height), ImageChops.darker(old, board))
    tracks = trace_coverage(tracks, top.size)
    top.paste(TRACE_GOLD, (0, 0, width, height), ImageChops.darker(tracks, board))
    image.paste(top)


def redraw_details(image: Image.Image, view: str, areas) -> None:
    """Render the measured runs even where the photograph falls into shadow."""
    for box, runs, vias in areas:
        area = image.crop(box)
        tracks = Image.new("L", (4 * area.width, 4 * area.height))
        draw = ImageDraw.Draw(tracks)

        def point(x, y, box=box):
            return round((x - box[0]) * 4) + 2, round((y - box[1]) * 4) + 2

        for run in runs:
            draw.line([point(*p) for p in run], fill=255, width=7, joint="curve")
        for via in vias:
            draw.circle(point(*via), 14, fill=255)
            draw.circle(point(*via), 6, fill=0)

        # Preserve solder and printed legends. In the narrow spaces between
        # leads, even black pixels may be shadows over a known gold run.
        red, _, blue = area.split()
        board = blue.point(lambda p: (66 - p) * 14)
        exclusions = back_traces.PACKAGES if view == "back" else EXCLUDE[view]
        for bounds in exclusions:
            x1, y1, x2, y2 = bounds
            x1, x2 = x1 - box[0], x2 - box[0]
            y1, y2 = y1 - box[1], y2 - box[1]
            if bounds in CAPACITORS or bounds == C10:
                ImageDraw.Draw(board).rounded_rectangle((x1, y1, x2 - 1, y2 - 1), radius=7, fill=0)
            else:
                board.paste(0, (x1, y1, x2, y2))
        if view == "front":
            board.paste(0, (768 - box[0], 224 - box[1], 1451 - box[0], 596 - box[1]))

        old = ImageChops.subtract(red, blue).point(lambda p: (p - 12) * 12)
        # A via ring is wider than a trace. Use a larger window to remove
        # the previous ring without leaving a second rim beside the new one.
        window = 9 if vias else 5
        bare = area.filter(ImageFilter.MinFilter(window)).filter(ImageFilter.MaxFilter(window))
        area.paste(bare, mask=ImageChops.darker(old, board))
        coverage = ImageChops.darker(trace_coverage(tracks, area.size), board)
        area.paste(TRACE_GOLD, (0, 0, *area.size), coverage)
        image.paste(area, box)
