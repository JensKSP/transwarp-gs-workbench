"""Typeset the main board's silkscreen and SMD codes from the component catalog."""

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


# component_id -> (left, top, right, bottom) in the 2172 x 724 restoration.
# These boxes cover the generated lettering. The JPEG body and pin coordinates
# describe different locations, especially on the closely spaced resistor rows.
# Tall boxes read bottom-to-top, as on the original card.
FRONT_COMMON = {
    # Left bank, processor and the parts partly hidden by the cache board.
    1: (115, 254, 136, 270),
    100: (193, 264, 216, 281),
    101: (290, 164, 313, 182),
    102: (383, 165, 408, 182),
    103: (466, 165, 490, 183),
    104: (151, 271, 173, 288),
    105: (285, 271, 310, 289),
    106: (386, 271, 409, 289),
    107: (157, 391, 181, 407),
    108: (275, 391, 306, 407),
    109: (399, 391, 431, 407),
    110: (158, 509, 190, 525),
    111: (249, 509, 281, 525),
    112: (338, 508, 368, 525),
    113: (629, 176, 660, 193),
    114: (784, 165, 814, 183),
    115: (887, 165, 919, 183),
    117: (655, 405, 688, 423),
    118: (743, 406, 774, 424),
    # Upper and right banks.
    120: (1200, 149, 1218, 181),
    121: (1279, 181, 1296, 213),
    122: (1290, 96, 1320, 113),
    123: (1444, 163, 1463, 195),
    124: (1534, 150, 1550, 180),
    125: (1605, 149, 1622, 181),
    126: (1642, 96, 1675, 114),
    127: (1663, 264, 1697, 282),
    134: (1469, 270, 1501, 287),
    135: (1593, 305, 1628, 323),
    138: (1575, 510, 1608, 528),
    # Capacitors and LED.
    2: (74, 388, 91, 410),
    3: (74, 496, 91, 518),
    4: (74, 613, 93, 634),
    5: (246, 146, 268, 164),
    6: (325, 298, 342, 321),
    7: (325, 416, 342, 439),
    8: (430, 155, 453, 172),
    9: (489, 317, 505, 341),
    13: (1100, 154, 1118, 185),
    15: (1244, 96, 1275, 113),
    17: (1326, 97, 1357, 115),
    20: (1526, 98, 1560, 116),
    21: (1514, 344, 1532, 374),
    22: (1564, 563, 1596, 580),
    23: (1607, 97, 1640, 115),
    24: (1629, 266, 1647, 296),
    35: (50, 246, 82, 263),
    39: (584, 153, 617, 171),
    # Connectors and axial resistors.
    44: (838, 152, 862, 169),
    45: (1724, 280, 1745, 297),
    51: (517, 118, 539, 135),
    52: (518, 154, 540, 172),
    54: (1143, 97, 1167, 115),
    55: (1415, 98, 1439, 115),
    56: (1532, 398, 1556, 415),
    57: (1615, 519, 1633, 541),
    # Resistors around the bottom header. Keep adjacent rows separate.
    66: (467, 490, 498, 508),
    67: (484, 525, 513, 539),
    68: (484, 539, 513, 553),
    69: (484, 553, 513, 567),
    70: (484, 567, 513, 581),
    71: (421, 585, 450, 600),
    72: (421, 600, 450, 615),
    73: (421, 615, 450, 634),
    74: (526, 556, 558, 575),
    75: (578, 523, 610, 541),
    76: (618, 531, 646, 549),
    77: (618, 552, 646, 570),
    78: (742, 532, 771, 552),
    79: (723, 552, 753, 571),
}

# The oscillator end is shifted between the two restorations.
FRONT = {
    **FRONT_COMMON,
    128: (1869, 84, 1901, 102),
    129: (1873, 261, 1902, 278),
    130: (1937, 107, 1954, 138),
    131: (1971, 248, 2005, 265),
    25: (1725, 92, 1756, 110),
    26: (1895, 307, 1927, 324),
    29: (1921, 84, 1952, 101),
    30: (1912, 262, 1943, 279),
    31: (1962, 573, 1991, 589),
    32: (2103, 283, 2134, 300),
    33: (2118, 300, 2136, 325),
    34: (2031, 572, 2063, 589),
    58: (1693, 575, 1718, 590),
    59: (1754, 573, 1786, 589),
    60: (1846, 118, 1872, 135),
    61: (1892, 575, 1923, 592),
}

EXPOSED = {
    **FRONT_COMMON,
    116: (960, 365, 991, 383),
    119: (889, 531, 919, 548),
    128: (1877, 84, 1909, 101),
    129: (1879, 261, 1909, 278),
    130: (1945, 107, 1962, 138),
    131: (1978, 249, 2013, 265),
    133: (1376, 268, 1409, 286),
    162: (1399, 581, 1433, 597),
    10: (829, 437, 846, 467),
    11: (950, 287, 980, 305),
    12: (990, 465, 1007, 495),
    14: (1156, 614, 1188, 632),
    16: (1251, 489, 1269, 519),
    19: (1425, 259, 1443, 288),
    25: (1729, 92, 1761, 110),
    26: (1902, 307, 1932, 324),
    29: (1930, 83, 1961, 100),
    30: (1919, 261, 1950, 278),
    31: (1967, 574, 1995, 590),
    32: (2110, 284, 2141, 300),
    33: (2126, 300, 2143, 325),
    34: (2038, 573, 2070, 590),
    46: (1117, 355, 1143, 373),
    47: (1117, 478, 1142, 496),
    48: (878, 557, 901, 575),
    49: (1117, 544, 1142, 562),
    53: (808, 530, 830, 548),
    168: (1184, 245, 1209, 262),
    58: (1695, 574, 1719, 589),
    59: (1756, 573, 1787, 588),
    60: (1851, 118, 1879, 135),
    61: (1896, 575, 1927, 592),
}

BACK = {
    143: (2060, 255, 2094, 273),
    144: (1974, 153, 2006, 172),
    145: (1872, 161, 1906, 180),
    146: (1775, 266, 1809, 285),
    147: (2015, 272, 2048, 291),
    148: (1873, 272, 1908, 291),
    149: (2014, 395, 2046, 413),
    150: (1923, 395, 1957, 413),
    151: (2003, 516, 2036, 534),
    152: (1924, 516, 1957, 534),
    153: (1372, 157, 1406, 177),
    154: (1257, 154, 1291, 174),
    155: (1502, 410, 1536, 430),
    156: (1381, 395, 1416, 414),
    157: (1262, 411, 1298, 431),
    158: (247, 72, 281, 90),
    159: (165, 72, 197, 90),
    160: (248, 260, 283, 279),
    161: (170, 257, 204, 276),
    80: (1668, 425, 1698, 442),
    81: (1668, 442, 1698, 457),
    82: (1668, 457, 1698, 472),
    83: (1668, 472, 1698, 487),
    84: (1668, 487, 1698, 502),
    85: (1668, 502, 1698, 517),
    86: (1668, 517, 1698, 532),
    87: (1668, 532, 1698, 550),
    88: (1714, 577, 1747, 596),
    89: (1714, 627, 1747, 646),
}

LABEL_BOXES = {"front": FRONT, "front_exposed": EXPOSED, "back": BACK}

# The printed code goes on the dark ceramic between the two metal ends.
FRONT_RESISTORS = {
    66: (475, 511, 491, 523),
    67: (455, 526, 472, 538),
    68: (455, 541, 472, 553),
    69: (455, 556, 472, 568),
    70: (455, 570, 472, 582),
    71: (455, 586, 472, 598),
    72: (455, 601, 472, 613),
    73: (455, 616, 472, 628),
    74: (531, 541, 548, 553),
    75: (586, 546, 603, 558),
    76: (652, 535, 670, 547),
    77: (652, 556, 669, 568),
    78: (712, 535, 730, 547),
    79: (692, 556, 711, 568),
}

RESISTOR_BOXES = {
    "front": FRONT_RESISTORS,
    "front_exposed": {
        **FRONT_RESISTORS,
        74: (532, 541, 549, 553),
        75: (587, 545, 605, 557),
        76: (654, 535, 672, 547),
        77: (654, 555, 671, 567),
        78: (713, 535, 731, 547),
        79: (693, 555, 711, 567),
    },
    "back": {
        80: (1639, 429, 1656, 441),
        81: (1639, 444, 1656, 456),
        82: (1639, 459, 1656, 471),
        83: (1639, 474, 1656, 486),
        84: (1639, 489, 1656, 501),
        85: (1639, 505, 1656, 517),
        86: (1639, 520, 1656, 532),
        87: (1639, 535, 1656, 547),
        88: (1722, 598, 1740, 610),
        89: (1722, 615, 1740, 627),
    },
}

# Codes and mounting directions visible in the original photographs.
RESISTOR_CODES = {"75 ohm": "750", "47 ohm": "470"}
INVERTED_RESISTORS = {69, 73, 75, 76, 77, 78, 79, 80, 81, 83, 84, 87}

# Four-pixel digits leave a clear gap even on a 16-pixel resistor body.
# At this size the regular font blurs the 5 into a 6.
DIGITS = {
    "0": ("+##+", "#..#", "#..#", "#..#", "#..#", "#..#", "#..#", "+##+"),
    "4": ("..#.", ".+#.", ".##.", "+.#.", "#.#.", "####", "..#.", "..#."),
    "5": ("####", "#...", "#...", "###+", "...#", "...#", "...#", "###+"),
    "7": ("####", "...#", "..#+", "..#.", ".+#.", ".#+.", ".#..", ".#.."),
}


def resistor_patch(code: str, width: int, height: int) -> Image.Image:
    rows = [".".join(row) for row in zip(*(DIGITS[digit] for digit in code), strict=True)]
    mask = Image.new("L", (len(rows[0]), len(rows)))
    intensity = {".": 0, "+": 125, "#": 255}
    mask.putdata([intensity[cell] for row in rows for cell in row])
    patch = Image.new("RGB", (width, height), "#181615")
    x, y = (width - mask.width) // 2, (height - mask.height) // 2
    patch.paste("#fff9eb", (x, y, x + mask.width, y + mask.height), mask)
    return patch


def text_mask(label: str, size: tuple[int, int], stroke: int = 2) -> Image.Image:
    # Supersample Pillow's bundled font so builds need no system fonts.
    font = ImageFont.load_default(size=64)
    left, top, right, bottom = font.getbbox(label, stroke_width=stroke)
    mask = Image.new("L", (right - left, bottom - top))
    ImageDraw.Draw(mask).text((-left, -top), label, font=font, fill=255, stroke_width=stroke)
    return mask.crop(mask.getbbox()).resize(size, Image.Resampling.LANCZOS)


def clear_silkscreen(image: Image.Image, view: str) -> None:
    """Remove only old ink, before gold normalization changes the ink colors."""
    for box in LABEL_BOXES[view].values():
        patch = image.crop(box)
        red, _, blue = patch.split()
        # Unlike gold traces, white lettering (pale yellow on the back)
        # contains blue. Green solder mask has very little red.
        if view == "back":
            # Pale yellow type has an almost gold fringe. Include that fringe
            # while retaining the bright low-blue centers of crossing traces.
            ink = ImageChops.multiply(blue.point(lambda p: 255 if p > 6 else 0),
                                      red.point(lambda p: 255 if p > 36 else 0))
            copper = ImageChops.multiply(blue.point(lambda p: 255 if p <= 4 else 0),
                                         red.point(lambda p: 255 if p > 84 else 0))
            ink = ImageChops.subtract(ink.filter(ImageFilter.MaxFilter(3)), copper)
        else:
            ink = ImageChops.darker(red, blue).point(lambda p: 255 if p > 26 else 0)
        # Sample the surrounding solder mask through the thin strokes.
        # Leave the original runs, gaps and vias between letters untouched.
        bare = patch.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))
        image.paste(bare, box, ink)


def label_patch(label: str, width: int, height: int, *, back: bool) -> Image.Image:
    """Transparent silkscreen with a one-pixel keyline for bright traces."""
    if height > width:
        horizontal = label_patch(label, height, width, back=back)
        return horizontal.transpose(Image.Transpose.ROTATE_90)

    # Fit the ink itself with a narrow margin, even between resistor rows.
    ink = "#fff46b" if back else "#fffcf6"
    size = min(width - 3, 10 * len(label)), min(height - 3, 15 if back else 14)
    mask = text_mask(label, size)
    patch = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    x, y = (width - mask.width) // 2, (height - mask.height) // 2
    alpha = Image.new("L", patch.size)
    alpha.paste(mask, (x, y))
    patch.putalpha(alpha.filter(ImageFilter.MaxFilter(3)).point(lambda p: p * 0.62))
    patch.paste(ink, (x, y, x + mask.width, y + mask.height), mask)
    return patch


def paint_labels(image: Image.Image, view: str, components: dict) -> None:
    for component_id, box in LABEL_BOXES[view].items():
        left, top, right, bottom = box
        label = components[component_id]["refdes"]
        patch = label_patch(label, right - left, bottom - top, back=view == "back")
        image.paste(patch, box, patch)
    for component_id, box in RESISTOR_BOXES[view].items():
        left, top, right, bottom = box
        code = RESISTOR_CODES[components[component_id]["value_text"]]
        patch = resistor_patch(code, right - left, bottom - top)
        if component_id in INVERTED_RESISTORS:
            patch = patch.transpose(Image.Transpose.ROTATE_180)
        image.paste(patch, box)
