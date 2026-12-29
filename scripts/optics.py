"""Opt-in composition and bounded non-generative enlargement."""

import cv2 as cv
import numpy as np

RATIOS = ("full", "auto", "4:5", "1:1", "3:2", "16:9", "9:16")


def box(image, ratio, faces, confirmed=()):
    """Maximal crop. Prefer an intact face, retained visual detail and quiet cut lines."""
    h, w = image.shape[:2]
    if ratio == "full":
        return (0, 0, w, h)
    if ratio == "auto":
        return finish_box(image, faces)
    rw, rh = map(int, ratio.split(":"))
    k = min(w // rw, h // rh)
    if not k:
        raise ValueError("사진이 지정 비율보다 작습니다.")
    cw, ch = k * rw, k * rh
    f = min(1, 420 / max(h, w))
    iw, ih = max(1, round(w * f)), max(1, round(h * f))
    thumb = cv.resize(image, (iw, ih), interpolation=cv.INTER_AREA)
    L = cv.cvtColor(thumb, cv.COLOR_RGB2GRAY)
    edge = np.abs(L - cv.GaussianBlur(L, (0, 0), 1.5))
    # Downweight repetitive fine textures. Favor distinct subjects with
    # local low-frequency contrast over uniformly busy backgrounds.
    yy, xx = np.ogrid[:ih, :iw]
    prior = np.exp(-2.8 * ((xx / iw - 0.5) ** 2 + (yy / ih - 0.5) ** 2))
    distinct = np.abs(cv.GaussianBlur(L, (0, 0), 2) - cv.GaussianBlur(L, (0, 0), 15))
    mass = (
        0.35 * np.minimum(edge, 0.08)
        + 0.7 * distinct
        + 0.025 * np.ptp(thumb, 2)
        + 0.002
    ) * prior
    mass += 0.13 * prior * np.clip((L - 0.80) * 5, 0, 1)
    horizontal = (w - cw) / w > (h - ch) / h
    profile = mass.mean(axis=0 if horizontal else 1)
    n = len(profile)
    width = cw / w if horizontal else ch / h
    total = profile.sum()
    best = None
    for offset in np.linspace(0, 1 - width, 65):
        left = round(offset * w) if horizontal else (w - cw) // 2
        top = (h - ch) // 2 if horizontal else round(offset * h)
        bounds = (left, top, left + cw, top + ch)
        score = 0.0
        for x, y, bw, bh in faces:
            if (
                left > max(0, (x - 0.60 * bw) * w)
                or top > max(0, (y - 0.69 * bh) * h)
                or left + cw < min(w, (x + 0.60 * bw) * w)
                or top + ch < min(h, (y + 0.61 * bh) * h)
            ):
                break
            u = (x * w - left) / cw
            v = (y * h - top) / ch
            score -= 0.20 * min(abs(u - t) for t in (1 / 3, 0.5, 2 / 3)) + 0.18 * abs(
                v - 0.4
            )
        else:
            lo, hi = round(n * offset), round(n * (offset + width))
            cut = (profile[min(n - 1, lo)] if lo > 0 else 0) + (
                profile[hi - 1] if hi < n else 0
            )
            score += float(
                profile[lo:hi].sum() / total
                - 0.008 * cut / profile.mean()
                - 0.12 * abs(offset + width / 2 - 0.5)
            )
            if best is None or score > best[0]:
                best = (score, bounds)
    if best is None:
        raise ValueError("얼굴 후보가 잘립니다. 원본 전체 또는 다른 비율을 선택하세요.")
    return best[1]


def section(image, bounds):
    x, y, x2, y2 = bounds
    return image[y:y2, x:x2]


def _interpolants(image, w, h, start, stop):
    """Four surrounding samples bound a wider Lanczos reconstruction in each channel."""
    sh, sw = image.shape[:2]
    x = (np.arange(w, dtype=np.float32) + 0.5) * (sw / w) - 0.5
    y = (np.arange(start, stop, dtype=np.float32) + 0.5) * (sh / h) - 0.5
    xi = np.floor(x).astype("int32")
    yi = np.floor(y).astype("int32")
    a, b = np.clip(xi, 0, sw - 1), np.clip(xi + 1, 0, sw - 1)
    c, d = np.clip(yi, 0, sh - 1)[:, None], np.clip(yi + 1, 0, sh - 1)[:, None]
    lo = np.minimum(image[c, a], image[c, b])
    hi = np.maximum(image[c, a], image[c, b])
    for xx in (a, b):
        np.minimum(lo, image[d, xx], out=lo)
        np.maximum(hi, image[d, xx], out=hi)
    X, Y = np.meshgrid(x, y)
    wide = cv.remap(image, X, Y, cv.INTER_LANCZOS4, borderMode=cv.BORDER_REPLICATE)
    soft = cv.remap(image, X, Y, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)
    np.clip(wide, lo, hi, out=wide)
    contrast = np.max(hi - lo, axis=2)
    if sh * 2 == h and sw * 2 == w and (stop - start) % 2 == 0:
        # Compensate the measured downsampling error over each 2x2 cell.
        # Smoothly distribute it to neighbors, retaining the original local bounds.
        src = image[start // 2 : stop // 2]
        residual = src - cv.resize(wide, (sw, len(src)), interpolation=cv.INTER_AREA)
        correction = cv.resize(
            residual, (w, stop - start), interpolation=cv.INTER_CUBIC
        )
        wide += 0.92 * correction
        np.clip(wide, lo, hi, out=wide)
    return soft, wide, contrast


def calibrate(image):
    # Estimate a bounded mixing coefficient from a downsample of this image.
    # No external images, learned weights, inference service or added texture.
    h, w = image.shape[:2]
    if min(h, w) < 20:
        return (0.74, 0.87)
    f = min(1, 460 / max(w, h))
    w, h = max(2, int(w * f) // 2 * 2), max(2, int(h * f) // 2 * 2)
    original = cv.resize(image, (w, h), interpolation=cv.INTER_AREA)
    reduced = cv.resize(original, (w // 2, h // 2), interpolation=cv.INTER_AREA)
    base, wide, edge = _interpolants(reduced, w, h, 0, h)

    def estimate(mask):
        a = (wide - base)[mask]
        b = (original - base)[mask]
        return float(np.clip((a * b).sum() / ((a * a).sum() + 1e-7), 0.18, 1))

    return estimate(edge < 0.07), estimate(edge >= 0.07)


def enlarge(image, scale):
    if scale == 1:
        return image, None
    h, w = [round(k * scale) for k in image.shape[:2]]
    if w * h > 72000000 or max(w, h) >= 32767:
        raise ValueError("확대 결과가 너무 큽니다. 작은 배율로 선택하세요.")
    smooth, edges = calibrate(image)
    out = np.empty((h, w, 3), np.float32)
    for start in range(0, h, 128):
        stop = min(start + 128, h)
        i, j = max(0, start - 6), min(h, stop + 6)
        base, wide, contrast = _interpolants(image, w, h, i, j)
        weight = smooth + (edges - smooth) * np.clip((contrast - 0.035) / 0.08, 0, 1)
        out[start:stop] = (base + (wide - base) * weight[..., None])[
            start - i : stop - i
        ]
    return out, [smooth, edges]


def finish_box(image, faces):
    """Conservative straight-edge trims. Leave room around faces and salient subjects."""
    h, w = image.shape[:2]
    full = (0, 0, w, h)
    if min(h, w) < 96:
        return full
    scale = min(1, 440 / max(w, h))
    a = cv.resize(
        image,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv.INTER_AREA,
    )
    if min(a.shape[:2]) < 48:
        return full
    gray = cv.cvtColor(a, cv.COLOR_RGB2GRAY)
    detail = np.minimum(abs(gray - cv.GaussianBlur(gray, (0, 0), 1.6)), 0.10)
    shape = np.minimum(abs(gray - cv.GaussianBlur(gray, (0, 0), 9)), 0.25)
    chroma = np.ptp(a, axis=2)
    sal = 0.55 * detail + 0.32 * shape + 0.035 * chroma
    # Look for a small bright interruption on the outer edge, followed by a quiet gap.
    distractor = np.maximum(gray - np.median(gray) - 0.24, 0) + 0.7 * detail
    best = 0.026
    winner = full
    for side in range(4):
        mass = np.rot90(sal, side)
        distract = np.rot90(distractor, side)
        n = mass.shape[0]
        edge = max(2, round(0.014 * n))
        outer = distract[:edge].mean(0)
        frequency = (outer > 0.09).mean()
        # An unbalanced band of featureless headroom can also be
        # distracting. Require a clear buffer between the cut and subject.
        texture = np.rot90(detail, side)
        profile = texture.mean(1)
        center = float(np.average((np.arange(n) + 0.5) / n, weights=profile + 1e-6))
        empty = (
            center > 0.61
            and detail.mean() > 0.006
            and profile[:edge].mean() < detail.mean() * 0.29
        )
        bright = 0.023 <= frequency <= 0.44
        if not (empty or bright):
            continue
        for prop in (0.035, 0.055, 0.075, 0.095):
            cut = max(edge + 1, round(prop * n))
            new = distract[cut : cut + edge].mean(0)
            if mass[:cut].sum() > sal.sum() * 0.105:
                continue
            buffer = cut + round(0.065 * n)
            quiet = (
                empty
                and profile[:buffer].max() < detail.mean() * 0.45
                and np.percentile(texture[:buffer], 99.5) < 0.045
            )
            if not quiet and (not bright or new.mean() >= outer.mean() * 0.53):
                continue
            loss = float(mass[cut : cut + edge].mean())
            # Fine edges mark actual cut lines. The broad saliency blur can
            # extend into an otherwise quiet gap on small photographs.
            if np.rot90(detail, side)[cut : cut + edge].mean() > detail.mean() * 1.08:
                continue
            dx, dy = round(prop * w), round(prop * h)
            candidate = (
                (0, dy, w, h),
                (0, 0, w - dx, h),
                (0, 0, w, h - dy),
                (dx, 0, w, h),
            )[side]
            left, t, r, b = candidate
            if any(
                (left > 0 and (x - 0.85 * bw) * w < left)
                or (t > 0 and (y - 1.05 * bh) * h < t)
                or (r < w and (x + 0.85 * bw) * w > r)
                or (b < h and (y + bh) * h > b)
                for x, y, bw, bh in faces
            ):
                continue
            score = float(outer.mean() - new.mean()) - 0.24 * prop - 0.42 * loss
            if quiet:
                score = max(score, 0.023 + prop * 0.21 - 0.42 * loss)
            if score > best:
                best, winner = score, candidate
    return winner
