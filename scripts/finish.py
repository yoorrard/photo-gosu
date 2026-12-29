"""Conservative horizon estimation and scene-specific print controls."""

import cv2 as cv
import numpy as np


def geometry(image, radial=0.0, perspective=(0.0, 0.0)):
    """Inverse central projection with normalized corner radius. No extrapolated pixels."""
    p, q = perspective
    h, w = image.shape[:2]
    if not (radial or p or q):
        return image, (0, 0, w, h)
    if min(w, h) < 24 or max(w, h) >= 32767:
        raise ValueError("Image dimensions out of remap range")
    if not (-0.1 <= radial <= 0.1 and abs(p) <= 0.09 and abs(q) <= 0.09):
        raise ValueError("Invalid projection")
    cx, cy = (w - 1) / 2, (h - 1) / 2

    def coords(dx, dy):
        z = 1 + p * dx / cx + q * dy / cy
        factor = (1 + radial * (dx * dx + dy * dy) / ((cx * cx + cy * cy) * z * z)) / z
        return cx + dx * factor, cy + dy * factor

    # Keep a central, aspect-preserving region with the cubic footprint in bounds.
    def valid(k):
        xs = np.arange(k, w - k, dtype=np.float32) - cx
        margin = int(np.ceil(k * h / w))
        ys = np.arange(margin, h - margin, dtype=np.float32) - cy
        if min(len(xs), len(ys)) < 2:
            return False
        for xx, yy in ((xs, ys[0]), (xs, ys[-1]), (xs[0], ys), (xs[-1], ys)):
            x, y = coords(xx, yy)
            if (
                x.min() < 1.02
                or x.max() > w - 2.02
                or y.min() < 1.02
                or y.max() > h - 2.02
            ):
                return False
        return True

    low, high = 0, int(np.ceil(w * 0.24))
    if not valid(high):
        raise ValueError("Insufficient picture area")
    while high - low > 1:
        mid = (low + high) // 2
        if valid(mid):
            high = mid
        else:
            low = mid
    a, b = high, int(np.ceil(high * h / w))
    out = np.empty((h - 2 * b, w - 2 * a, 3), dtype=image.dtype)
    dx = np.arange(a, w - a, dtype="float32")[None, :] - cx
    for i in range(0, len(out), 256):
        dy = np.arange(i + b, min(i + b + 256, h - b), dtype="float32")[:, None] - cy
        x, y = coords(dx, dy)
        if x.min() < 1 or x.max() > w - 2 or y.min() < 1 or y.max() > h - 2:
            raise ValueError("Unsafe border")
        out[i : i + 256] = cv.remap(
            image, x.astype("float32"), y.astype("float32"), cv.INTER_CUBIC
        )
    return np.clip(out, 0, 1), (a, b, w - a, h - b)


def separate(tone, a, b, L, C, hue, face, bands, gate):
    # Always key from the source, including across the 0/360 seam. Average overlaps.
    weight, turn, sat, change = 0.0, 0.0, 0.0, 0.0
    for center, width, rotation, gain, shift in bands:
        amount = 1 - gate(abs((hue - center + 180) % 360 - 180), 0, width)
        weight += amount
        turn += amount * rotation
        sat += amount * (gain - 1)
        change += amount * shift
    mask = (
        gate(C, 0.006, 0.045)
        * gate(L, 0.05, 0.24)
        * (1 - gate(L, 0.88, 0.99))
        * (1 - 0.94 * face)
        / np.maximum(1, weight)
    )
    angle = np.deg2rad(mask * turn)
    u, v = np.cos(angle) * (1 + mask * sat), np.sin(angle) * (1 + mask * sat)
    return tone + mask * change, a * u - b * v, b * u + a * v


def bounds(shape, angle):
    h, w = shape[:2]
    if not angle:
        return (0, 0, w, h)
    t = np.radians(abs(angle))
    radius = 1 / (np.cos(t) + np.sin(t) * max(w / h, h / w))
    x, y = (
        int(np.ceil((1 - radius) * w / 2)) + 1,
        int(np.ceil((1 - radius) * h / 2)) + 1,
    )
    if 2 * x >= w or 2 * y >= h:
        raise ValueError("Too small for leveling")
    return (x, y, w - x, h - y)


def level(image, angle):
    if not angle:
        return image
    h, w = image.shape[:2]
    x, y, x2, y2 = bounds(image.shape, angle)
    mat = cv.getRotationMatrix2D(((w - 1) / 2, (h - 1) / 2), angle, 1)
    mat[:, 2] -= [x, y]
    return np.clip(
        cv.warpAffine(
            image,
            mat,
            (x2 - x, y2 - y),
            flags=cv.INTER_CUBIC,
            borderMode=cv.BORDER_REFLECT_101,
        ),
        0,
        1,
    )


def estimate(L, scene):
    # Use a dominant horizon for water, or consensus across separated orthogonal lines.
    h, w = L.shape
    if min(h, w) < 100 or scene not in (
        "water",
        "city",
        "building",
        "interior",
        "street",
        "mountain",
        "twilight",
    ):
        return 0.0
    gray = np.rint(L * 255).astype("uint8")
    lines = cv.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return 0.0
    votes = []
    for x, y, u, v in lines[:, 0]:
        dx, dy = u - x, v - y
        horizontal = abs(dx) > abs(dy)
        length = float(np.hypot(dx, dy) / (w if horizontal else h))
        if length < 0.125:
            continue
        slope = (float(np.degrees(np.arctan2(dy, dx))) + 45) % 90 - 45
        if abs(slope) > 6:
            continue
        pos = float((v + y) / (2 * h) if horizontal else (u + x) / (2 * w))
        if 0.07 < pos < 0.93:
            votes.append((slope, length, pos, horizontal))
    if not votes:
        return 0.0
    votes = np.array(votes)
    diff = abs(votes[:, 0, None] - votes[None, :, 0])
    k = np.argmax((diff < 0.65) @ votes[:, 1])
    good = votes[diff[k] < 0.65]
    if good[:, 1].sum() < 0.69 * votes[:, 1].sum():
        return 0.0
    if scene in ("water", "twilight", "mountain"):
        if not np.any(
            (good[:, 3] > 0) & (good[:, 1] > 0.48) & (abs(good[:, 2] - 0.5) < 0.30)
        ):
            return 0.0
    elif len(good) < 4 or np.ptp(good[:, 2]) < 0.27 or len(set(good[:, 3])) < 2:
        return 0.0
    angle = round(float(np.average(good[:, 0], weights=good[:, 1])), 2)
    if not 0.4 <= abs(angle) <= 3.25:
        return 0.0
    x, y, _, _ = bounds(L.shape, angle)
    return angle if (1 - 2 * x / w) * (1 - 2 * y / h) > 0.88 else 0.0


def risk(before, after):
    """Deltas beyond tolerances, not a score for artistic value."""

    def signals(image):
        peak = image.max(2)
        gray = cv.cvtColor(image, cv.COLOR_RGB2GRAY)
        base = cv.GaussianBlur(gray, (0, 0), 1.2)
        quiet = np.abs(base - cv.GaussianBlur(base, (0, 0), 4.0)) < 0.009
        return peak, np.abs(gray - base), quiet

    a, src, flat = signals(before)
    b, dst, _ = signals(after)
    mask = flat & (a > 0.055) & (a < 0.94)
    extra = 0.0
    if mask.sum() > max(100, 0.08 * a.size):
        extra = max(
            0.0, float(np.median(dst[mask]) - 1.35 * np.median(src[mask])) - 0.002
        )
    return (
        max(0.0, float(np.mean(b < 0.008) - np.mean(a < 0.008)) - 0.003),
        max(0.0, float(np.mean(b > 0.996) - np.mean(a > 0.996)) - 0.003),
        extra,
    )


def retains_subject(L, C, frame):
    """Veto an auto crop that loses most of the scene's structure or colour."""
    if not frame:
        return True
    h, w = L.shape
    left, top, right, bottom = (round(q * d) for q, d in zip(frame, (w, h, w, h)))
    area = (right - left) * (bottom - top) / L.size
    if area < 0.33 or min(right - left, bottom - top) < 24:
        return False

    def evidence(t):
        # Bound isolated specks and compression edges. Check broad forms too.
        base = cv.GaussianBlur(t, (0, 0), 1.1)
        return np.minimum(
            0.14, abs(base - cv.GaussianBlur(base, (0, 0), max(3, min(w, h) / 28)))
        )

    weight = evidence(L) + 1.65 * evidence(C)
    mass = float(weight.sum())
    if mass < 0.001 * L.size:
        return area >= 0.65
    kept = float(weight[top:bottom, left:right].sum()) / mass
    return kept >= max(0.32, 0.78 * area)


def drift(src, dst):
    """Measure excessive shifts in midtones, directional colour and bright detail."""
    L, a, b = cv.split(src)
    Y, u, v = cv.split(dst)
    valid = (L > 0.12) & (L < 0.91)
    if valid.sum() < 80:
        return 0.0
    chroma = np.hypot(a, b)
    distance = np.hypot(u - a, v - b)
    shift = float(np.percentile(distance[valid], 85)) / 0.028
    strong = (chroma > 0.05) & valid
    if strong.sum() > max(40, 0.035 * L.size):
        cross = abs(u * b - v * a) / np.maximum(0.05, chroma)
        shift = max(shift, float(np.percentile(cross[strong], 80)) / 0.016)
    bright = (L > 0.66) & (L < 0.9)
    if bright.sum() > max(40, 0.04 * L.size):
        shift = max(shift, float(np.median((Y - L)[bright])) / 0.045)
    return max(shift, abs(float(np.median((Y - L)[valid]))) / 0.052)


def attention(L, C):
    """Find a broad concentration of distinctive shapes, discounting frame edges."""
    h, w = L.shape
    y, x = np.mgrid[:h, :w].astype(np.float32)
    x = (x + 0.5) / w
    y = (y + 0.5) / h
    # Use a coarse image so texture and grain do not win over large forms.
    size = (max(8, round(w * 72 / max(h, w))), max(8, round(h * 72 / max(h, w))))

    def small(a):
        return cv.resize(a, size, interpolation=cv.INTER_AREA)

    a, b = small(L), small(C)

    def structure(t):
        return abs(cv.GaussianBlur(t, (0, 0), 0.9) - cv.GaussianBlur(t, (0, 0), 5))

    weight = structure(a) + 1.45 * structure(b)
    weight = cv.resize(cv.GaussianBlur(weight, (0, 0), 2.2), (w, h))
    weight *= np.maximum(0, 16 * x * (1 - x) * y * (1 - y)) ** 0.42
    peak = float(weight.max())
    if peak < 0.027:
        return (0.5, 0.5), 0.0
    mask = np.maximum(weight / peak - 0.54, 0) ** 2
    cx, cy = float(np.average(x, weights=mask)), float(np.average(y, weights=mask))
    spread = float(np.average((x - cx) ** 2 + (y - cy) ** 2, weights=mask))
    return (cx, cy), float(np.clip((0.068 - spread) / 0.052, 0, 1))


def refine(tone, L, a, b, mid, x, y, face, protect, s, gate):
    # All masks act on unaltered lightness to avoid blocking small tonal intervals.
    toe = gate(tone, 0.075, 0.29) * (1 - gate(tone, 0.31, 0.68))
    window = gate(L, 0.075, 0.32) * (1 - gate(L, 0.74, 0.97))
    tone += s.relief * toe * (1 - 0.83 * face)
    tone += s.contrast * (L - 0.49) * 4 * L * (1 - L) * (1 - 0.7 * face)
    tone += s.clarity * mid * window * (1 - 0.77 * protect)
    if s.vignette:
        cx, cy = s.anchor
        dist = ((x - cx) / max(0.4, cx, 1 - cx)) ** 2 + (
            (y - cy) / max(0.4, cy, 1 - cy)
        ) ** 2
        fall = (
            gate(dist, 0.2, 1.86)
            * gate(tone, 0.10, 0.32)
            * (1 - gate(tone, 0.85, 1.0))
            * (1 - face)
        )
        tone *= np.exp2(-s.vignette / 3 * fall)
    return tone
