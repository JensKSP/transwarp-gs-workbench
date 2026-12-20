"""Reproduce the package printing visible in the TransWarp GS photographs."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageStat

from tools.build_photo_labels import text_mask
from webapp.app import GAL_DOWNLOADS_BY_REFDES

# component_id -> area of the PNG containing the old printing, inside the
# bevel and leads. U1 has id 1, U2 through U64 have ids 100 through 162.
COMMON = {
    1: (103, 189, 128, 248),
    100: (185, 190, 210, 255),
    101: (286, 189, 311, 257),
    102: (388, 189, 413, 249),
    103: (466, 189, 491, 249),
    104: (136, 293, 189, 387),
    105: (243, 293, 296, 387),
    106: (371, 292, 423, 387),
    107: (136, 411, 189, 505),
    108: (243, 411, 296, 505),
    109: (371, 413, 423, 503),
    110: (136, 530, 189, 624),
    111: (243, 530, 296, 624),
    112: (348, 531, 400, 622),
    113: (553, 246, 672, 329),
    114: (771, 189, 824, 280),
    115: (877, 189, 930, 280),
    117: (642, 431, 695, 526),
    118: (749, 431, 802, 526),
    120: (1156, 137, 1182, 208),
    121: (1236, 138, 1261, 206),
    122: (1316, 138, 1341, 201),
    123: (1402, 138, 1428, 201),
    124: (1487, 138, 1513, 201),
    125: (1564, 138, 1590, 201),
    126: (1651, 126, 1842, 163),
    127: (1651, 205, 1842, 242),
    134: (1469, 294, 1494, 363),
    135: (1569, 341, 1635, 380),
    138: (1584, 433, 1610, 497),
}
IC_BOXES = {
    "front_exposed": {
        **COMMON,
        116: (877, 326, 931, 418),
        119: (878, 432, 931, 526),
        128: (1900, 106, 1926, 165),
        129: (1900, 184, 1926, 252),
        130: (1982, 106, 2007, 165),
        131: (1982, 184, 2007, 243),
        133: (1376, 293, 1402, 355),
        136: (1676, 337, 1894, 382),
        137: (1948, 337, 2127, 382),
        139: (1677, 415, 1895, 461),
        140: (1948, 420, 2127, 466),
        141: (1677, 495, 1895, 541),
        142: (1948, 496, 2127, 541),
        162: (1344, 404, 1505, 556),
    },
    "front": {
        **COMMON,
        # Only the edges of U16, U17 and U20 are visible under the cache.
        114: (771, 189, 824, 223),
        115: (877, 189, 930, 223),
        118: (749, 431, 770, 526),
        128: (1892, 106, 1918, 165),
        129: (1892, 184, 1918, 252),
        130: (1974, 106, 1999, 165),
        131: (1974, 184, 1999, 243),
        136: (1675, 338, 1893, 383),
        137: (1943, 338, 2122, 383),
        139: (1675, 416, 1893, 460),
        140: (1943, 420, 2122, 465),
        141: (1675, 495, 1893, 540),
        142: (1943, 496, 2122, 541),
        40: (866, 425, 1039, 511),
        90: (1171, 431, 1358, 506),
        91: (866, 285, 1039, 371),
        92: (1181, 285, 1354, 371),
    },
    "back": {
        143: (2065, 188, 2089, 249),
        144: (1983, 188, 2009, 261),
        145: (1880, 188, 1906, 249),
        146: (1781, 188, 1806, 249),
        147: (2006, 296, 2061, 393),
        148: (1899, 296, 1954, 393),
        149: (2006, 416, 2061, 512),
        150: (1899, 416, 1954, 512),
        151: (2006, 536, 2061, 635),
        152: (1899, 536, 1954, 635),
        153: (1369, 184, 1422, 282),
        154: (1261, 184, 1311, 282),
        155: (1498, 436, 1554, 537),
        156: (1386, 436, 1441, 537),
        157: (1262, 437, 1315, 537),
        158: (252, 98, 278, 160),
        159: (170, 98, 196, 160),
        160: (252, 178, 278, 243),
        161: (170, 178, 196, 249),
    },
    "cache_board": {
        40: (236, 510, 611, 652),
        90: (852, 474, 1349, 690),
        91: (232, 203, 607, 345),
        92: (917, 203, 1292, 345),
    },
}

# One clear impression of each mark from the original JPEGs. The last two
# numbers are the background and ink luminance, reversed for dark printing.
# Keep the handwritten ROM revision and the ambiguous CPU lot code as pixels.
PHOTO_INK = {
    "front_exposed": {
        "WDC": ((1737, 660, 1831, 718), 0, 112, 163),
        "CPU lot": ((1710, 758, 1873, 796), 0, 113, 161),
        "Xilinx": ((4030, 1341, 4372, 1439), 180, 110, 160),
        "Signetics": ((2649, 481, 2727, 536), 90, 104, 139),
        "Lattice": ((5119, 1147, 5174, 1212), 0, 108, 158),
        "U16 lot": ((2318, 484, 2363, 644), 90, 44, 75),
    },
    "back": {
        "Philips": ((4441, 1216, 4525, 1282), 90, 132, 167),
        "Fairchild": ((3774, 496, 3811, 537), 90, 81, 106),
        "U55 lot": ((4088, 542, 4127, 678), 90, 125, 161),
    },
    "front": {
        "IDT": ((3804, 726, 3847, 904), 180, 140, 180),
        "dt": ((3719, 837, 3793, 904), 180, 140, 180),
        "ROM label": ((3513, 1153, 4008, 1361), 0, 226, 159),
    },
    "cache_board": {
        "Motorola": ((1970, 439, 2042, 510), 180, 132, 197),
        "Atmel": ((1738, 982, 1861, 1042), 180, 102, 94),
    },
}


def read_ink(main: Path, cache: Path) -> dict[str, Image.Image]:
    masks = {}
    for view, regions in PHOTO_INK.items():
        path = (cache if view == "cache_board" else main) / f"{view}.jpg"
        with Image.open(path) as photo:
            for name, (box, angle, paper, ink) in regions.items():
                sample = photo.crop(box).convert("L").rotate(angle, expand=True)
                if name == "Atmel":  # A very faint engraving on rough plastic.
                    sample = sample.filter(ImageFilter.MedianFilter(5)).filter(ImageFilter.GaussianBlur(1))
                masks[name] = sample.point([(p - paper) * 255 / (ink - paper) for p in range(256)])
    return masks


# Markings on the individual packages. The catalog describes a generic card.
# This photographed assembly uses different logic families in three positions.
PHOTO_PARTS = {116: "74F373D", 129: "AC157", 159: "74F30D"}
MOTOROLA = {
    100: "X715", 109: "XXEH830", 112: "XXEH830", 121: "X851", 123: "X715",
    130: "X806", 144: "X826", 160: "X808", 161: "X746",
}
RCA = {119: "827", 122: "845", 129: "836", 158: "832"}
SIGNETICS = {
    1: "8837", 101: "8809", 102: "8749", 103: "8821", 120: "8829",
    124: "8821", 125: "8841", 128: "8749", 131: "8749", 133: "8749",
    134: "8809", 138: "8837", 143: "8749", 145: "8837", 146: "8837",
}
SIGNETICS_WIDE = {
    115: ("KFH9754", "8837KD"), 116: ("ACG4076", "8741KE"),
    153: ("U55 lot", "8837KD"), 157: ("0986C22", "8845KD"),
}
PHILIPS = {104, 105, 107, 108, 110, 111, 117, 118, 147, 148, 149, 150, 151, 152, 155, 156}
RAM = {40, 91, 92}
PAPER_GALS = {126, 127}  # U28 and U29
# AE's laser marks on ReActiveMicro's TWGS-Board-1.jpg. The revision
# belongs to the photographed part and can differ from the Set 2 download.
ENGRAVED_REVISIONS = {"GAL3": "B", "GAL4": "A", "GAL5": "A", "GAL6": "A", "GAL7": "A", "GAL8": "A"}


def gal_program(component: dict) -> str:
    """Resolve the AE marking by board position, checking the GAL number and type."""
    ref = component["refdes"]
    gal = GAL_DOWNLOADS_BY_REFDES[ref]
    number, program = gal["name"].split()
    if component["family_or_type"] != gal["family"] or number != component["value_text"].split()[0]:
        raise ValueError(f"GAL label disagrees with catalog for {ref}")
    if component["component_id"] in PAPER_GALS:
        return program
    return f"TWGS{number.removeprefix('GAL')}{ENGRAVED_REVISIONS[number]}-I"


def package_text(component: dict, view: str) -> str:
    """Select the fitted variant and use the manufacturer's short package spelling."""
    cid = component["component_id"]
    value = component["value_text"]
    family = component["family_or_type"]
    if cid in PHOTO_PARTS:
        return PHOTO_PARTS[cid]
    if cid in RAM or cid == 90:
        installed, separate = value.split()[0].split("/")
        if view == "cache_board":
            return separate + ("WP45" if cid in RAM else "")
        return installed.removeprefix("IDT") if cid in RAM else "ROM label"
    if cid in PAPER_GALS:
        return gal_program(component)
    if cid == 142:
        return family + "A-15LP"
    if family.startswith("GAL"):
        return family + "-25LP"
    if cid == 113:
        return family.removesuffix("S") + "PL-"
    if cid == 162:
        return family + "-50"
    if cid == 120:
        return value.removesuffix("D") + "AD"
    if cid in MOTOROLA:
        return value.removeprefix("74")
    if cid in RCA:
        return value.removeprefix("74").removesuffix("DW").removesuffix("D")
    if cid in (114, 154):
        return value.removesuffix("DW")
    if cid in SIGNETICS_WIDE:
        return value.removesuffix("W")
    return value


def gal_sticker(face: Image.Image, program: str) -> None:
    # Dot-matrix lettering distinguishes the digit 1 from the final capital I.
    letters = {
        "T": (31, 4, 4, 4, 4, 4, 4), "W": (17, 17, 17, 21, 21, 21, 10),
        "G": (14, 17, 16, 23, 17, 17, 14), "S": (15, 16, 16, 14, 1, 1, 30),
        "1": (4, 12, 4, 4, 4, 4, 14), "2": (14, 17, 1, 2, 4, 8, 31),
        "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30),
        ".": (0, 0, 0, 0, 0, 0, 4), "I": (14, 4, 4, 4, 4, 4, 14),
    }
    draw = ImageDraw.Draw(face)
    draw.rounded_rectangle((0, 0, face.width - 1, face.height - 1), radius=7, fill="#fcfbf7")
    for i, char in enumerate(program):
        for j, bits in enumerate(letters[char]):
            for k in range(5):
                if bits & (16 >> k):
                    x, y = 16 + 20 * i + 3 * k, 8 + 3 * j
                    draw.rounded_rectangle((x, y, x + 2, y + 2), 1, fill="#211e1a")


def print_face(face: Image.Image, component: dict, view: str, masks: dict) -> None:
    """Lay out the printing on an upright chip before rotating it into place."""
    cid = component["component_id"]
    part = package_text(component, view)
    w, h = face.size

    def stamp(mark, x, y, width, height, ink="#edece5"):
        if mark in masks:
            mask = masks[mark].resize((width, height), Image.Resampling.LANCZOS)
        else:
            mask = text_mask(mark, (width, height), stroke=1)
        face.paste(ink, (x, y, x + width, y + height), mask)

    if cid in SIGNETICS:
        stamp("Signetics", 3, 2, 8, 10)
        stamp(part, 13, 2, w - 16, 10)
        stamp(SIGNETICS[cid], w - 32, 14, 29, 9)
    elif cid in MOTOROLA:
        if cid in (109, 112):
            stamp(part, 18, 8, 60, 13)
            stamp("Motorola", 8, 24, 19, 19)
            stamp(MOTOROLA[cid], 30, 28, 54, 11)
        else:
            stamp(part, 11, 2, w - 20, 10)
            stamp("Motorola", 10, 13, 11, 11)
            stamp(MOTOROLA[cid], 24, 14, 29, 9)
    elif cid in RCA:
        large = cid == 119
        stamp(part, 6, 8 if large else 2, w - 22, 14 if large else 10)
        stamp("RCA H " + RCA[cid], 6, 29 if large else 14, w - 10, 12 if large else 9)
    elif cid in PHILIPS or cid in SIGNETICS_WIDE:
        if cid in PHILIPS:
            stamp("Philips", 3, 7, 24, 31)
            lot, date = "KFR1224", "8841KD"
        else:
            stamp("Signetics", 4, 7, 20, 28)
            lot, date = SIGNETICS_WIDE[cid]
        stamp(part, 29, 6, w - 32, 11)
        stamp(lot, 29, 21, 52, 11)
        stamp(date, 29, 36, 45, 11)
    elif cid == 106:
        stamp("RS", 6, 8, 16, 11)
        stamp("8827", 57, 8, 32, 11)
        stamp(part, 6, 28, w - 11, 13)
    elif cid == 113:
        stamp("WDC", 37, 6, 45, 27)
        stamp(part, 5, 39, 109, 15)
        stamp("CPU lot", 19, 58, 81, 19)
    elif cid in (114, 154):
        stamp("Fairchild", 6, 9, 17, 16)
        stamp(part, 27, 10, 57, 14)
        stamp("U16 lot" if cid == 114 else "SC8835 Y", 7, 29, 76, 15)
    elif cid in PAPER_GALS:
        gal_sticker(face, part)
    elif cid == 135:
        stamp(part, 6, 5, 55, 12)
        stamp("852", 33, 22, 28, 11)
    elif component["family_or_type"].startswith("GAL"):
        # Leave the lower right of the package for AE's taller, narrow type.
        # Keep the original lots except on U44, legible only in TWGS-Board-1.
        wide = "20V8" in part
        x = 28 if wide else 20
        lot = "883516" if wide else ("891718" if cid == 142 else "884503")
        stamp("Lattice", x - 19, 11, 16, 22)
        stamp("LATTICE", x, 2, 50, 11)
        stamp(part, x, 16, 92 if cid == 142 else 89, 11)
        stamp(lot, x, 30, 45, 11)
        program = gal_program(component)
        # Follow the spacing in the reference, including the inset on GAL4.
        pitch = 8 if wide else 7
        start = w - 7 * pitch - (24 if cid == 139 else 11)
        for i, char in enumerate(program):
            height = 2 if char == "-" else 14
            width = 2 if char == "I" else 6
            stamp(char, start + pitch * i, 32 - height // 2, width, height, ink="#e4dfd1")
    elif cid == 159:
        stamp(part, 5, 2, 52, 10)
        stamp("Signetics", 4, 14, 8, 10)
        stamp("KK8709", 15, 14, 42, 9)
    elif cid == 162:
        stamp("Xilinx", 15, 15, 131, 38)
        stamp(part, 17, 61, 119, 18)
        stamp("PC68C", 42, 87, 67, 17)
        stamp("A1776A8846", 17, 112, 132, 17)
    elif cid in RAM and view == "front":
        stamp("IDT", 34, 9, 17, 68)
        stamp("dt", 56, 9, 27, 24)
        stamp(part, 94, 15, 44, 15)
        stamp("S45P", 56, 37, 44, 14)
        stamp("8836M" if cid == 92 else "8847M", 56, 57, 55, 14)
    elif cid in RAM:
        stamp("Motorola", 20, 27, 46, 46)
        stamp(part, 82, 34, 270, 30)
        stamp("BQQAB8925", 82, 81, 220, 29)
    elif cid == 90 and view == "front":
        stamp(part, 4, 0, 179, 75, ink="#28241c")
    elif cid == 90:
        stamp("Atmel", 184, 28, 129, 63, ink="#bebbb3")
        stamp(part, 136, 117, 225, 31, ink="#bebbb3")
    else:
        raise ValueError(f"Missing package layout for {component['refdes']}")


def clear_print(image: Image.Image, view: str, cid: int, box: tuple) -> Image.Image:
    """Keep local shading and molded details outside the old lettering."""
    face = image.crop(box)
    if cid == 90:
        if view == "front":
            # Cream paper around the handwritten label.
            return face.crop((0, 0, 5, face.height)).resize(face.size)
        # The generated sticker covers the whole EPROM. Sample the plastic
        # from a clean strip on the identical package directly above it.
        return image.crop((852, 321, 1349, 387)).resize(face.size)
    if cid == 127:
        return face  # The new label covers the old sticker.
    # Feather the local plastic color over the printing and its shadow.
    ink = face.convert("L").point(lambda p: 255 if p > 104 else 0)
    ink = ink.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(1.4))
    plastic = tuple(ImageStat.Stat(face).median)
    face.paste(plastic, (0, 0, *face.size), ink)
    return face


def paint_ics(image: Image.Image, view: str, components: dict, masks: dict) -> None:
    for cid, box in IC_BOXES[view].items():
        left, top, right, bottom = box
        # Work in the full package frame even where the daughterboard occludes
        # the printing. Clip the result before pasting to preserve the board.
        full = COMMON.get(cid, box)
        w, h = full[2] - left, full[3] - top
        face = Image.new("RGB", (w, h))
        face.paste(clear_print(image, view, cid, box))
        angle = 180 if cid in RAM or cid == 162 or (cid == 90 and view == "cache_board") else 0
        if h > w:
            angle = 90
        face = face.rotate(angle, expand=True)
        print_face(face, components[cid], view, masks)
        result = face.rotate(-angle, expand=True).crop((0, 0, right - left, bottom - top))
        image.paste(result, box)
