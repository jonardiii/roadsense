"""The writing on evidence photos and on the live feed, in one clear style.

As traffic enforcement cameras do, the facts of a violation go in a data strip added UNDER the picture, so nothing
in the picture is ever covered: the violation, what was measured, the date and time, the place, and the plate. On
the picture itself there are only small labels, as Apple writes them over a photo or a video: rounded capsules of
dark, see-through glass with white text (which camera, and the vehicle's type at its box).

The text is set in Inter (in detector/fonts, under the SIL Open Font License), a typeface drawn for screens and close
to Apple's own. Without it (or without Pillow), Segoe UI or DejaVu Sans is used, and failing those OpenCV's letters.
"""
import functools
import os
from datetime import datetime

import cv2
import numpy as np

# Apple's system colours (dark appearance), as OpenCV's blue-green-red
ORANGE = (10, 159, 255)        # #FF9F0A
RED = (58, 69, 255)            # #FF453A
YELLOW = (10, 214, 255)        # #FFD60A
GREEN = (75, 215, 48)          # #30D74B
WHITE = (255, 255, 255)
LABEL = (30, 28, 28)           # #1C1C1E, text on a light capsule
SECONDARY = (147, 142, 142)    # #8E8E93
STRIP = (22, 20, 19)           # #131416, the data strip
HAIRLINE = (60, 56, 56)
GLASS_SECONDARY = (214, 209, 209)   # white at about 80%: the second line on glass

_HERE = os.path.dirname(os.path.abspath(__file__))
_FONTS = {
    "regular": [os.path.join(_HERE, "fonts", "Inter-Regular.otf"), r"C:\Windows\Fonts\segoeui.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"],
    "semibold": [os.path.join(_HERE, "fonts", "Inter-SemiBold.otf"), r"C:\Windows\Fonts\seguisb.ttf",
                 r"C:\Windows\Fonts\segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "DejaVuSans-Bold.ttf"],
}


@functools.lru_cache(maxsize=64)
def font(weight, px):
    """A Pillow font of that weight and pixel size, or None (then OpenCV's letters are used)."""
    try:
        from PIL import ImageFont
    except ImportError:
        return None
    for path in _FONTS.get(weight, _FONTS["regular"]):
        try:
            return ImageFont.truetype(path, max(6, int(px)))
        except OSError:
            continue
    return None


def _rgb(bgr):
    return (int(bgr[2]), int(bgr[1]), int(bgr[0]))


def _text_size(text, weight, px):
    f = font(weight, px)
    if f is None:
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, px / 30.0, max(1, int(px / 14)))
        return w, h
    x0, y0, x1, y1 = f.getbbox(text)
    return x1 - x0, int(px * 0.74)          # (cap height: the same for every word, so labels line up)


@functools.lru_cache(maxsize=512)
def _capsule(text, px, fg, bg, alpha, weight):
    """A rounded label as a picture with transparency (blue-green-red-alpha): `bg` at `alpha`, text opaque."""
    tw, cap = _text_size(text, weight, px)
    padx, pady = int(px * 0.62), int(px * 0.42)
    w, h = tw + 2 * padx, cap + 2 * pady
    f = font(weight, px)
    if f is None:
        out = np.zeros((h, w, 4), np.uint8)
        out[..., :3] = bg
        out[..., 3] = int(255 * alpha)
        cv2.putText(out, text, (padx, pady + cap), cv2.FONT_HERSHEY_SIMPLEX, px / 30.0, (*fg, 255),
                    max(1, int(px / 14)), cv2.LINE_AA)
        return out
    from PIL import Image, ImageDraw
    k = 3                                                    # drawn large and scaled down: smooth round ends
    big = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=h * k // 2,
                                          fill=(*_rgb(bg), int(255 * alpha)))
    shape = big.resize((w, h), Image.LANCZOS)
    draw = ImageDraw.Draw(shape)
    x0, y0, _, _ = f.getbbox(text)
    # the text's cap height sits in the middle of the capsule
    top = f.getbbox("H")[1]
    draw.text((padx - x0, pady - top), text, font=f, fill=(*_rgb(fg), 255))
    rgba = np.asarray(shape)
    return np.ascontiguousarray(rgba[..., [2, 1, 0, 3]])


def _blend(img, patch, x, y):
    """Lay a blue-green-red-alpha patch on the picture at (x, y), cut to the picture's edges."""
    h, w = patch.shape[:2]
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x0 >= x1 or y0 >= y1:
        return
    p = patch[y0 - y:y1 - y, x0 - x:x1 - x]
    a = p[..., 3:4].astype(np.float32) / 255.0
    roi = img[y0:y1, x0:x1]
    roi[:] = (p[..., :3] * a + roi * (1.0 - a)).astype(np.uint8)


def tag(img, text, x, y, px=None, fg=WHITE, bg=(0, 0, 0), alpha=0.55, weight="semibold", anchor="tl"):
    """A capsule label drawn on the picture (in place). anchor: where (x, y) is on the capsule: "tl" top left,
    "tr" top right, "bl" bottom left. Returns its (x, y, width, height)."""
    px = int(px or max(14, img.shape[1] / 90))
    patch = _capsule(str(text), px, tuple(int(v) for v in fg), tuple(int(v) for v in bg), float(alpha), weight)
    h, w = patch.shape[:2]
    if anchor[1] == "r":
        x -= w
    if anchor[0] == "b":
        y -= h
    _blend(img, patch, int(x), int(y))
    return int(x), int(y), w, h


@functools.lru_cache(maxsize=64)
def _glass_parts(text, px, weight):
    """What a glass pill is made of, worked out once per name and size: its shape (0..1), its rim highlight
    (0..1), the text's coverage and its soft halo (0..1 each), the drop shadow (0..1, larger than the pill) and the
    lens: where each point of the glass looks through to (remap maps on the picture around it). Only the glass
    itself, which shows the picture behind it, is made on every frame (glass_tag)."""
    from PIL import Image, ImageDraw, ImageFilter
    tw, cap = _text_size(text, weight, px)
    padx, pady = int(px * 0.78), int(px * 0.52)
    w, h = tw + 2 * padx, cap + 2 * pady
    k = 4                                                    # drawn large and scaled down: smooth round ends

    def capsule(width=0):
        big = Image.new("L", (w * k, h * k), 0)
        d = ImageDraw.Draw(big)
        if width:
            d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=h * k // 2, outline=255, width=width * k)
        else:
            d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=h * k // 2, fill=255)
        return np.asarray(big.resize((w, h), Image.LANCZOS)).astype(np.float32) / 255.0
    shape = capsule()
    ring = capsule(max(1, int(round(h / 30))))
    # The rim catches the light as Apple's glass does: brightest where it faces the light (top left), a softer
    # reflection on the far side (bottom right), faint elsewhere. White only: glass has no colour of its own.
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy, half = (w - 1) / 2.0, (h - 1) / 2.0, h / 2.0
    dx = np.clip(xs - cx, -(cx - half), cx - half)           # the round ends' centres: the rim's own direction
    nx, ny = (xs - cx) - dx, ys - cy
    norm = np.maximum(np.hypot(nx, ny), 1e-3)
    facing = (-nx - ny) / (norm * np.sqrt(2.0))              # 1 where the rim faces the top left
    rim = ring * (0.18 + 0.82 * np.clip(facing, 0, 1) ** 2 + 0.38 * np.clip(-facing, 0, 1) ** 2)
    # the lens: near its rim the glass bends the picture, showing a little of what lies just outside it, pressed
    # into the edge (strongest at the rim, nothing a third of the way in)
    inside = cv2.distanceTransform((shape > 0.5).astype(np.uint8), cv2.DIST_L2, 3)
    depth = max(2.0, h * 0.34)
    bend = np.clip(1.0 - inside / depth, 0, 1) ** 2 * (h * 0.42)
    map_x = (xs + nx / norm * bend).astype(np.float32)
    map_y = (ys + ny / norm * bend).astype(np.float32)
    # the text and a soft halo around it (dark under light text, light under dark text: chosen per frame)
    f = font(weight, px)
    txt = Image.new("L", (w, h), 0)
    halo = Image.new("L", (w, h), 0)
    if f is not None:
        top = f.getbbox("H")[1]
        x0 = f.getbbox(text)[0]
        ImageDraw.Draw(txt).text((padx - x0, pady - top), text, font=f, fill=255)
        ImageDraw.Draw(halo).text((padx - x0, pady - top), text, font=f, fill=255)
        halo = halo.filter(ImageFilter.GaussianBlur(max(1.0, px / 9)))
    text_a = np.asarray(txt).astype(np.float32) / 255.0
    halo_a = np.asarray(halo).astype(np.float32) / 255.0 * 0.5
    # the drop shadow: soft and close, so the glass floats just above the picture
    s_pad = max(4, h // 3)
    drop = np.zeros((h + 2 * s_pad, w + 2 * s_pad), np.float32)
    off = max(1, h // 14)
    drop[s_pad + off:s_pad + off + h, s_pad:s_pad + w] = shape
    drop = cv2.GaussianBlur(drop, (0, 0), max(1.0, h / 7)) * 0.26
    return w, h, shape, rim, text_a, halo_a, drop, s_pad, map_x, map_y


# How each pill last looked ("light" or "dark" glass), so a name on the live feed does not flicker between the two
# when the picture behind it is in between: it turns light above LIGHT_ABOVE and dark again below DARK_BELOW.
_LOOK = {}
_LUMA = np.array([[0.0722, 0.7152, 0.2126]], np.float32)
LIGHT_ABOVE, DARK_BELOW = 165.0, 125.0
INK = (30, 28, 28)                     # #1C1C1E, Apple's label colour, on light glass


def glass_tag(img, text, x, y, px=None, weight="semibold", anchor="tl"):
    """A Liquid Glass pill with the camera's name, drawn on the picture (in place), as Apple's glass behaves over
    video. It is made from the picture behind it on every frame: lensed at its rim, softly frosted, its colours a
    little deeper. Over a bright picture the glass is light and the name dark; over a dark one the glass is dim and
    the name white (as Apple's glass flips between light and dark with what is under it), with a margin so it does
    not flicker. A white rim catches the light from the top left. anchor as for tag. Returns (x, y, w, h)."""
    px = int(px or max(14, img.shape[1] / 90))
    w, h, shape, rim, text_a, halo_a, drop, s_pad, map_x, map_y = _glass_parts(str(text), px, weight)
    if anchor[1] == "r":
        x -= w
    if anchor[0] == "b":
        y -= h
    x, y = int(x), int(y)
    H, W = img.shape[:2]
    if x < 0 or y < 0 or x + w > W or y + h > H:              # (would be cut off: a plain capsule instead)
        return tag(img, text, x, y, px=px, weight=weight)
    # what is behind the glass, and a margin around it (the lens shows a little of what lies just outside)
    m = h
    gx0, gy0, gx1, gy1 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
    around = img[gy0:gy1, gx0:gx1]
    small = cv2.resize(around, (max(2, around.shape[1] // 4), max(2, around.shape[0] // 4)), interpolation=cv2.INTER_AREA)
    frosted = cv2.resize(cv2.GaussianBlur(small, (0, 0), 1.1), (around.shape[1], around.shape[0]),
                         interpolation=cv2.INTER_LINEAR)
    g = cv2.remap(frosted, map_x + (x - gx0), map_y + (y - gy0), cv2.INTER_LINEAR,
                  borderMode=cv2.BORDER_REFLECT).astype(np.float32)
    # (blue, green, red) weights; OpenCV, not NumPy's "@": that goes through the maths library's threads, one per
    # core, called twice for every picture of the live feed
    lum = cv2.transform(g, _LUMA).reshape(g.shape[:2])
    level = float((lum * shape).sum() / max(shape.sum(), 1.0))
    key = (str(text), px, x, y, W, H)
    look = _LOOK.get(key, "light" if level >= (LIGHT_ABOVE + DARK_BELOW) / 2 else "dark")
    if look == "dark" and level > LIGHT_ABOVE:
        look = "light"
    elif look == "light" and level < DARK_BELOW:
        look = "dark"
    _LOOK[key] = look
    if len(_LOOK) > 256:
        _LOOK.clear()
    grey = lum[..., None]
    g = grey + (g - grey) * 1.25                              # glass deepens the colours behind it a little
    sheen = np.clip(1 - np.linspace(0, 1, h, dtype=np.float32) / 0.5, 0, 1)[:, None, None]
    if look == "light":
        g = g * 0.62 + 255.0 * 0.38 + sheen * 14.0            # light glass: the picture, brightened
        ink, halo = np.array(INK, np.float32), 255.0
    else:
        g = g * 0.5 + 8.0 + sheen * 18.0                      # dim glass: the picture, darkened
        ink, halo = np.array(WHITE, np.float32), 0.0
    # its shadow first, then the glass, its rim, the halo and the name
    sx0, sy0, sx1, sy1 = max(0, x - s_pad), max(0, y - s_pad), min(W, x + w + s_pad), min(H, y + h + s_pad)
    dm = drop[sy0 - (y - s_pad):sy1 - (y - s_pad), sx0 - (x - s_pad):sx1 - (x - s_pad)][..., None]
    roi = img[sy0:sy1, sx0:sx1]
    roi[:] = (roi * (1 - dm)).astype(np.uint8)
    roi = img[y:y + h, x:x + w]
    a = shape[..., None]
    out = roi * (1 - a) + np.clip(g, 0, 255) * a
    ra = (rim * (0.85 if look == "dark" else 0.95))[..., None]
    out = out * (1 - ra) + 255.0 * ra
    ha = halo_a[..., None]
    out = out * (1 - ha) + halo * ha
    ta = text_a[..., None]
    out = out * (1 - ta) + ink * ta
    roi[:] = np.clip(out, 0, 255).astype(np.uint8)
    return x, y, w, h


def glass_size(text, px, weight="semibold"):
    w, h = _glass_parts(str(text), int(px), weight)[:2]
    return w, h


def tag_size(text, px, weight="semibold"):
    tw, cap = _text_size(text, weight, px)
    return tw + 2 * int(px * 0.62), cap + 2 * int(px * 0.42)


def margin(img):
    return max(8, int(round(img.shape[1] * 0.012)))


def camera_tag(img, name, corner="tl"):
    """The camera's name in a top corner, as on the live feed (MAIN_CAMERA, PLATE_CAMERA)."""
    m = margin(img)
    px = max(13, int(img.shape[1] / 88))
    if corner == "tr":
        return glass_tag(img, name, img.shape[1] - m, m, px=px, anchor="tr")
    return glass_tag(img, name, m, m, px=px)


def box_tag(img, box, text, colour, dark_text=False):
    """A vehicle's label at its box: a capsule in the box's colour just above it (inside the top edge when the box
    starts at the top of the picture)."""
    x1, y1 = int(box[0]), int(box[1])
    px = max(14, int(img.shape[1] / 80))
    w, h = tag_size(text, px)
    gap = max(4, px // 4)
    y = y1 - h - gap if y1 - h - gap >= 0 else y1 + gap
    x = min(max(0, x1), max(0, img.shape[1] - w))
    return tag(img, text, x, y, px=px, fg=LABEL if dark_text else WHITE, bg=colour, alpha=0.92)


def plate_text(plate, conf):
    """'ABC 1234 · 82%': the plate with a space between its letters and digits, and how sure the reading is."""
    p = str(plate or "")
    for i in range(1, len(p)):
        if p[i - 1].isalpha() != p[i].isalpha():
            p = p[:i] + " " + p[i:]
            break
    return p + (f" \u00b7 {conf:.0%}" if conf is not None else "")


def plate_tag(img, plate_box, plate, conf, scale_of=None):
    """A plate boxed in yellow on the picture, with its reading and how sure it is in a yellow capsule under it
    (above it when there is no room). `scale_of`: the picture whose width sets the size (default: img)."""
    W = (scale_of if scale_of is not None else img).shape[1]
    x1, y1, x2, y2 = (int(v) for v in plate_box)
    cv2.rectangle(img, (x1, y1), (x2, y2), YELLOW, max(2, W // 800), cv2.LINE_AA)
    px = max(14, int(W / 80))
    text = plate_text(plate, conf)
    _, th = tag_size(text, px)
    below = y2 + 6 + th <= img.shape[0]
    return tag(img, text, x1, y2 + 6 if below else y1 - 6, px=px, fg=LABEL, bg=YELLOW, alpha=0.95,
               anchor="tl" if below else "bl")


def plate_under(img, vehicle_box, plate, conf):
    """A plate read by the plate camera, shown on the speed camera's picture: its reading and how sure it is in the
    same yellow capsule, just under the vehicle (inside its bottom edge when the vehicle reaches the bottom of the
    picture), lined up with the vehicle's own label above it. Not boxed: where the plate is on this picture is not
    known."""
    x1, y2 = int(vehicle_box[0]), int(vehicle_box[3])
    px = max(14, int(img.shape[1] / 80))
    text = plate_text(plate, conf)
    w, h = tag_size(text, px)
    gap = max(4, px // 4)
    x = min(max(0, x1), max(0, img.shape[1] - w))
    if y2 + gap + h <= img.shape[0]:
        return tag(img, text, x, y2 + gap, px=px, fg=LABEL, bg=YELLOW, alpha=0.95)
    return tag(img, text, x, y2 - gap, px=px, fg=LABEL, bg=YELLOW, alpha=0.95, anchor="bl")


@functools.lru_cache(maxsize=32)
def _round_mask(w, h, r):
    """A rounded-rectangle mask (0..1) of that size, smooth at the corners."""
    try:
        from PIL import Image, ImageDraw
        k = 3
        big = Image.new("L", (w * k, h * k), 0)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=r * k, fill=255)
        return np.asarray(big.resize((w, h), Image.LANCZOS), np.float32)[..., None] / 255.0
    except ImportError:
        m = np.zeros((h, w), np.uint8)
        cv2.rectangle(m, (r, 0), (w - r - 1, h - 1), 255, -1)
        cv2.rectangle(m, (0, r), (w - 1, h - r - 1), 255, -1)
        for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
            cv2.circle(m, (cx, cy), r, 255, -1, cv2.LINE_AA)
        return m.astype(np.float32)[..., None] / 255.0


def picture_in_picture(base, small, x, y, label=None, radius=None):
    """`small` laid on a copy of `base` at (x, y) with rounded corners and a thin light border, as a picture in
    picture, with its camera's name in a capsule. Only the four corners are blended, so this stays cheap enough for
    every frame of the live feed. Returns the copy."""
    out = base.copy()
    h, w = small.shape[:2]
    H, W = out.shape[:2]
    x, y = int(x), int(y)
    if x < 0 or y < 0 or x + w > W or y + h > H:
        return out
    b = max(2, W // 900)
    r = int(radius if radius is not None else max(6, min(w, h) * 0.06))
    if x - b >= 0 and y - b >= 0 and x + w + b <= W and y + h + b <= H:   # the border: white at 85%, rounded
        roi = out[y - b:y + h + b, x - b:x + w + b]
        m = _round_mask(w + 2 * b, h + 2 * b, r + b) * 0.85
        roi[:] = (255 * m + roi * (1 - m)).astype(np.uint8)
    under = out[y:y + h, x:x + w].copy()          # the border and the picture under the corners
    out[y:y + h, x:x + w] = small
    if r > 0:
        m = _round_mask(w, h, r)
        roi = out[y:y + h, x:x + w]
        for cy, cx in ((0, 0), (0, w - r), (h - r, 0), (h - r, w - r)):
            cm = m[cy:cy + r, cx:cx + r]
            roi[cy:cy + r, cx:cx + r] = (roi[cy:cy + r, cx:cx + r] * cm + under[cy:cy + r, cx:cx + r] * (1 - cm)).astype(np.uint8)
    if label:
        inset = max(6, int(r * 0.6))
        glass_tag(out, label, x + inset, y + inset, px=max(12, int(W / 96)))
    return out


# The cameras' names on the live feed, the clips and the photos: the C246D's two lenses, named as Apple names an
# iPhone's (the wide one finds the vehicles, measures their speed and reads near plates; the telephoto one reads plates)
MAIN_CAMERA = "WIDE CAMERA"
PLATE_CAMERA = "TELEPHOTO CAMERA"

STACK_BG = (16, 15, 13)        # #0D0F10, the live player's own black, so the tiles sit on it seamlessly


def fill_tile(picture, w, h, max_up=2.0):
    """`picture` made exactly w x h. The same shape: simply resized. Another shape (a close-up of one vehicle):
    shown whole, at most `max_up` times enlarged so it does not turn soft, on a deeply blurred and dimmed copy of
    itself, as FaceTime fills a tile around a picture of another shape."""
    ph, pw = picture.shape[:2]
    if abs(pw / float(ph) - w / float(h)) < 0.02:
        if (pw, ph) == (w, h):
            return picture
        # linear, not area: down to 1600 from 2304 it looks the same and is about seven times quicker, which counts
        # on every frame of the live feed; area only when shrinking more than twofold, where linear would shimmer
        fast = cv2.INTER_LINEAR if pw < 2 * w else cv2.INTER_AREA
        return cv2.resize(picture, (w, h), interpolation=fast)
    cover = max(w / float(pw), h / float(ph))
    bg = cv2.resize(picture, (max(2, int(pw * cover / 16)), max(2, int(ph * cover / 16))), interpolation=cv2.INTER_AREA)
    bg = cv2.GaussianBlur(bg, (0, 0), 3)
    bg = cv2.resize(bg, (int(pw * cover) + 2, int(ph * cover) + 2), interpolation=cv2.INTER_LINEAR)
    oy, ox = (bg.shape[0] - h) // 2, (bg.shape[1] - w) // 2
    out = (bg[oy:oy + h, ox:ox + w] * 0.45).astype(np.uint8)
    k = min(w / float(pw), h / float(ph), max_up)
    fw, fh = max(2, int(pw * k)), max(2, int(ph * k))
    front = cv2.resize(picture, (fw, fh), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    x, y = (w - fw) // 2, (h - fh) // 2
    out[y:y + fh, x:x + fw] = front
    return out


@functools.lru_cache(maxsize=8)
def _corner_masks(r):
    """The four r x r corner masks of a rounded tile (top left, top right, bottom left, bottom right)."""
    m = _round_mask(2 * r + 2, 2 * r + 2, r)
    return m[:r, :r], m[:r, -r:], m[-r:, :r], m[-r:, -r:]


@functools.lru_cache(maxsize=4)
def _canvas(h, w, bg):
    blank = np.empty((h, w, 3), np.uint8)
    blank[:] = bg
    return blank


def _round_corners(out, x, y, w, h, r, bg):
    """Round the corners of the tile at (x, y) onto the plain background colour. Only the four corners are touched,
    so this costs next to nothing on every frame of the live feed."""
    if r <= 0:
        return
    colour = np.array(bg, np.float32)
    for (cy, cx), cm in zip(((y, x), (y, x + w - r), (y + h - r, x), (y + h - r, x + w - r)), _corner_masks(r)):
        roi = out[cy:cy + r, cx:cx + r]
        roi[:] = (roi * cm + colour * (1 - cm)).astype(np.uint8)


def stack(top, bottom, width, top_label=None, bottom_label=None, top_note=None, bg=STACK_BG):
    """Two cameras as FaceTime shows two people: the same size, one above the other, as rounded tiles with a small
    gap on black, each named in a capsule, and nothing of either picture covered. `top` may be None (the plate
    camera has no picture yet): its tile then says so, and the picture keeps its size, which a live stream needs.
    `width` is each tile's width; the tiles take the bottom picture's shape."""
    bh, bw = bottom.shape[:2]
    tw = int(width) // 2 * 2
    th = int(round(tw * bh / float(bw))) // 2 * 2
    gap = max(8, tw // 90) // 2 * 2
    W, H = tw + 2 * gap, 2 * th + 3 * gap
    out = _canvas(H, W, tuple(bg)).copy()   # a new picture each time: the live stream keeps the frames it is given
    r = max(8, int(tw * 0.022))
    # larger than on one picture: each tile shows at about half the height there, so the names would be tiny
    px = max(14, int(W / 58))
    inset = max(8, int(r * 0.7))
    if top is None:
        tile = np.empty((th, tw, 3), np.uint8)
        tile[:] = (30, 28, 28)
        top_note = top_note or "connecting\u2026"
    else:
        tile = fill_tile(top, tw, th)
    if top_note:
        if top is not None:
            tile = (tile * 0.45).astype(np.uint8)
        text = top_note[:1].upper() + top_note[1:]
        nw, nh = tag_size(text, px)
        tag(tile, text, (tw - nw) // 2, (th - nh) // 2, px=px)
    for y, pic, label in ((gap, tile, top_label), (2 * gap + th, fill_tile(bottom, tw, th), bottom_label)):
        out[y:y + th, gap:gap + tw] = pic
        _round_corners(out, gap, y, tw, th, r, bg)
        if label:
            glass_tag(out, label, gap + inset, y + inset, px=px)
    return out


def side_by_side(left, right, width, left_label=None, right_label=None, right_note=None, bg=STACK_BG):
    """Two cameras side by side, half the picture each, as FaceTime on a Mac shows two people: the same size, as
    rounded tiles with a small gap on black, each named in a capsule, and nothing of either picture covered. So the
    plate camera is as large as the wide one (in a corner of the wide picture it was small), and the picture stays
    wide, as the website's player is. `right` may be None (the plate camera has no picture yet): its tile then says
    so, and the picture keeps its size, which a live stream needs. `width` is each tile's width; the tiles take the
    left picture's shape. (The same pixels as one 2304 x 1296 picture, at 1600 a tile: no more work, no more memory.)"""
    lh, lw = left.shape[:2]
    tw = int(width) // 2 * 2
    th = int(round(tw * lh / float(lw))) // 2 * 2
    gap = max(8, tw // 90) // 2 * 2
    W, H = 2 * tw + 3 * gap, th + 2 * gap
    out = _canvas(H, W, tuple(bg)).copy()   # a new picture each time: the live stream keeps the frames it is given
    r = max(8, int(tw * 0.022))
    # each tile shows at about half the width of the whole picture, so the names are a third larger on it than on
    # a "stack" tile: on the Live Feed they then read as large as on the one wide picture before
    px = max(14, int((tw + 2 * gap) / 44))
    inset = max(8, int(r * 0.7))
    if right is None:
        tile = np.empty((th, tw, 3), np.uint8)
        tile[:] = (30, 28, 28)
        right_note = right_note or "connecting…"
    else:
        tile = fill_tile(right, tw, th)
    if right_note:
        if right is not None:
            tile = (tile * 0.45).astype(np.uint8)
        text = right_note[:1].upper() + right_note[1:]
        nw, nh = tag_size(text, px)
        tag(tile, text, (tw - nw) // 2, (th - nh) // 2, px=px)
    for x, pic, label in ((gap, fill_tile(left, tw, th), left_label), (2 * gap + tw, tile, right_label)):
        out[gap:gap + th, x:x + tw] = pic
        _round_corners(out, x, gap, tw, th, r, bg)
        if label:
            glass_tag(out, label, x + inset, gap + inset, px=px)
    return out


def when(ts):
    """'Wed, 9 Dec 2026 · 3:21:07 PM' (the computer's own time zone)."""
    d = datetime.fromtimestamp(ts)
    hour = d.hour % 12 or 12
    return f"{d:%a}, {d.day} {d:%b %Y} \u00b7 {hour}:{d:%M:%S} {'AM' if d.hour < 12 else 'PM'}"


def glass(img, sh):
    """A band of Liquid Glass under the picture: the bottom of the picture carried on underneath, mirrored, deeply
    blurred and dimmed so white text reads on it, lit a little from above, with a bright rim along its top edge,
    the way Apple's glass takes its colour from what is behind it."""
    H, W = img.shape[:2]
    band = cv2.flip(img[max(0, H - 2 * sh):H], 0)              # the picture going on under the glass
    tiny = cv2.resize(band, (max(2, W // 10), max(2, sh // 10)), interpolation=cv2.INTER_AREA)
    tiny = cv2.GaussianBlur(tiny, (0, 0), sigmaX=max(1.5, W / 10 / 70), sigmaY=max(1.0, sh / 10 / 3))
    g = cv2.resize(tiny, (W, sh), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    hsv = cv2.cvtColor(np.clip(g, 0, 255).astype(np.uint8), cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[..., 1] = np.clip(hsv[..., 1] * 1.35, 0, 255)            # glass deepens the colours behind it
    g = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR).astype(np.float32)
    g = g * 0.52 + np.array(STRIP, np.float32) * 0.22            # dimmed, so white text reads on any picture
    level = float(g.mean())
    if level > 95.0:                                             # over a bright picture, darker glass (as Apple's
        g *= 95.0 / level                                        # adapts), so the white text always reads
    light = np.linspace(1.18, 0.88, sh, dtype=np.float32)[:, None, None]   # lit from above
    g *= light
    sheen = np.clip(1.0 - np.arange(sh, dtype=np.float32) / (sh * 0.35), 0, 1)[:, None, None] * 26.0
    g += sheen                                                   # the soft glow just under the top edge
    rim = max(1, sh // 70)
    g[:rim] = g[:rim] * 0.45 + 255 * 0.55                        # the bright rim of the glass
    g[rim:rim + rim] = g[rim:rim + rim] * 0.8 + 255 * 0.2
    return np.clip(g, 0, 255).astype(np.uint8)


def data_strip(img, kind, colour, headline, meta, plate=None, plate_note="Plate", dark_kind_text=False):
    """The picture with the violation's data strip added under it (a new picture; the picture is not covered).

    kind      the violation, in capitals ("SPEEDING", "HONKING"), on a capsule of `colour`
    headline  what was measured ("52.4 km/h · limit 30")
    meta      date and time, place, and the like, in grey on the line below
    plate     the plate, large on the right (with `plate_note` over it: "Plate", "Plate unclear")
    """
    H, W = img.shape[:2]
    sh = max(84, int(round(W * 0.068)))
    pad = int(sh * 0.22)
    strip = glass(img, sh)
    f_kind, f_head, f_meta = font("semibold", sh * 0.19), font("semibold", sh * 0.27), font("regular", sh * 0.19)
    f_plate, f_note = font("semibold", sh * 0.33), font("regular", sh * 0.17)
    if None in (f_kind, f_head, f_meta, f_plate, f_note):
        return _strip_plain(img, strip, kind, colour, headline, meta, plate, plate_note, pad)
    from PIL import Image, ImageDraw
    canvas = Image.fromarray(strip[..., ::-1].copy())
    d = ImageDraw.Draw(canvas)

    def cap_top(f):
        return f.getbbox("H")[1]

    def cap_h(f):
        b = f.getbbox("H")
        return b[3] - b[1]

    right = W - pad
    if plate:                                                     # the plate, right-aligned, its note above it
        pw = d.textlength(plate, font=f_plate)
        nw = d.textlength(plate_note, font=f_note)
        block = max(pw, nw)
        line1 = int(sh * 0.22)
        d.text((right - nw, line1 - cap_top(f_note)), plate_note, font=f_note, fill=_rgb(GLASS_SECONDARY))
        d.text((right - pw, int(sh * 0.48) - cap_top(f_plate)), plate, font=f_plate, fill=(255, 255, 255))
        right -= int(block + pad * 1.4)
    # line 1: the kind on its capsule, then the headline
    y_mid = int(sh * 0.36)
    kw = d.textlength(kind, font=f_kind)
    kh = cap_h(f_kind)
    cpx, cpy = int(sh * 0.11), int(sh * 0.07)
    box = (pad, y_mid - kh // 2 - cpy, pad + kw + 2 * cpx, y_mid + kh - kh // 2 + cpy)
    d.rounded_rectangle(box, radius=(box[3] - box[1]) // 2, fill=_rgb(colour))
    d.text((pad + cpx, y_mid - kh // 2 - cap_top(f_kind)), kind,
           font=f_kind, fill=_rgb(LABEL if dark_kind_text else WHITE))
    hx = box[2] + int(sh * 0.16)
    head = _fit(d, headline, f_head, right - hx, "semibold", sh * 0.27)
    hf = font("semibold", head[1])
    d.text((hx, y_mid - cap_h(hf) // 2 - cap_top(hf)), head[0], font=hf, fill=(255, 255, 255))
    # line 2: date, time and place
    meta_t, mpx = _fit(d, meta, f_meta, right - pad, "regular", sh * 0.19)
    mf = font("regular", mpx)
    d.text((pad, int(sh * 0.70) - cap_h(mf) // 2 - cap_top(mf)), meta_t, font=mf, fill=_rgb(GLASS_SECONDARY))
    strip = np.asarray(canvas)[..., ::-1]
    return np.vstack([img, strip])


def _fit(d, text, f, width, weight, px):
    """The text at the largest size up to `px` that fits `width` (down to 70%), cut short with an ellipsis after."""
    size = px
    while size > px * 0.7 and d.textlength(text, font=font(weight, size)) > width:
        size -= 1
    f = font(weight, size)
    if d.textlength(text, font=f) <= width:
        return text, size
    while text and d.textlength(text + "\u2026", font=f) > width:
        text = text[:-1]
    return text.rstrip(" \u00b7") + "\u2026", size


def _strip_plain(img, strip, kind, colour, headline, meta, plate, plate_note, pad):
    """The strip in OpenCV's letters (no Pillow or no font found)."""
    sh, W = strip.shape[:2]
    s = sh / 110.0
    (kw, kh), _ = cv2.getTextSize(kind, cv2.FONT_HERSHEY_SIMPLEX, 0.6 * s, 2)
    cv2.rectangle(strip, (pad, int(sh * 0.2)), (pad + kw + 16, int(sh * 0.2) + kh + 14), colour, -1)
    cv2.putText(strip, kind, (pad + 8, int(sh * 0.2) + kh + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * s, WHITE, 2, cv2.LINE_AA)
    cv2.putText(strip, headline, (pad + kw + 32, int(sh * 0.2) + kh + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * s, WHITE, 2,
                cv2.LINE_AA)
    cv2.putText(strip, meta, (pad, int(sh * 0.8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * s, SECONDARY, 1, cv2.LINE_AA)
    if plate:
        (pw, _), _ = cv2.getTextSize(plate, cv2.FONT_HERSHEY_SIMPLEX, 0.9 * s, 2)
        cv2.putText(strip, plate, (W - pad - pw, int(sh * 0.62)), cv2.FONT_HERSHEY_SIMPLEX, 0.9 * s, WHITE, 2,
                    cv2.LINE_AA)
    return np.vstack([img, strip])
