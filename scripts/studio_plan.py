"""Scene-adaptive print decisions without a learned classifier."""

import cv2 as cv
import framecraft as f
import numpy as np


def guide(image, plan, points):
    """Honor user-specified centers without inferring anyone's identity."""
    if not points:
        return plan
    if len(points) > 2 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in points):
        raise ValueError("Choose one or two points inside the frame")
    im = f.small(image, 480)
    L = f.lab(im)[:, :, 0]
    h, w = L.shape
    yy, xx = np.ogrid[:h, :w]
    accents = []
    for x, y in points:
        d = np.hypot(xx - x * (w - 1), yy - y * (h - 1)) / min(w, h)
        core = L[d < 0.105]
        around = L[(d > 0.14) & (d < 0.38)]
        if not core.size or not around.size:
            continue
        delta = float(np.median(around) - np.median(core))
        # A bright subject needs relief around it rather than more white.
        light = float(np.clip(0.125 + 0.65 * delta, 0.025, 0.29)) * float(
            np.clip((0.92 - np.percentile(core, 83)) / 0.30, 0, 1)
        )
        accents.extend([(x, y, 0.51, 0.09), (x, y, 0.245, light)])
    center = tuple(float(t) for t in np.mean(points, axis=0))
    return f.replace(
        plan,
        strength=plan.strength or 0.55,
        frame=(),
        angle=0,
        spots=tuple(accents),
        gradients=(),
        vignette=0.34 if len(points) == 1 else 0.18,
        anchor=center,
    )


def choose(x, mode="story", info=None):
    if mode == "original":
        return f.Settings(style="clean", strength=0)
    modern = mode == "story"
    if mode == "classic":
        mode = "story"
    if mode == "focus":
        import composition

        main = choose(x, "story", info)
        crop = composition.frame(x)
        return f.replace(main, angle=0, frame=crop) if crop else main
    if mode not in ("story", "soft", "silver"):
        raise ValueError("Unknown direction")
    im = f.small(x, 1000)
    info = info or f.profile(x, False)
    L, a, b = cv.split(f.lab(f.small(im, 420)))
    C = np.hypot(a, b)
    if min(L.shape) < 8 or L.std() < 0.018:
        if mode == "silver":
            return f.Settings(style="silver", strength=0.75, detail=0.3)
        return f.Settings(style="clean", strength=0)
    (cx, cy), focus = f.finish.attention(L, C)
    _q01, q10, q25, med, q75, q90, q99 = info["lightness"]
    span = q90 - q10

    def clip(a):
        return float(np.clip(a, 0, 1))

    # Keep midtone structure and edge lighting separate from fine noise.
    base = cv.GaussianBlur(L, (0, 0), 1.3)
    texture = clip((np.mean(abs(L - base)) - 0.007) / 0.025)
    haze = clip((0.52 - span) / 0.31) * clip((q10 - 0.12) / 0.24)
    lit = clip((q99 - 0.77) / 0.19)
    night = clip((0.39 - med) / 0.22)
    hue = np.degrees(np.arctan2(b, a)) % 360
    warm = (hue > 23) & (hue < 73) & (C > 0.035) & (L > 0.51) & (L < 0.93)
    soft = clip((warm.mean() - 0.04) / 0.24)
    rich = clip((info["chroma90"] - 0.092) / 0.09)
    tones = clip((q10 - 0.13) / 0.20)
    sat = 1 - 0.055 * rich - 0.018 * lit
    ev = float(np.clip((0.49 - med) * 0.32, -0.09, 0.095)) * (1 - night) - 0.035 * lit
    co = (
        0.094
        + 0.078 * haze
        + 0.035 * tones
        - 0.093 * clip((span - 0.51) / 0.31)
        - 0.065 * soft
    )
    spots = []
    grads = []
    h, w = L.shape
    grid = np.hypot(
        (np.arange(h)[:, None] / h - cy) * h, (np.arange(w) / w - cx) * w
    ) / min(w, h)
    center = L[grid < 0.22]
    # Light a broad, consistently dark focal region. Do not spotlight a bright patch.
    dark = clip((0.55 - float(np.median(center))) / 0.24)
    if focus > 0.15 and dark > 0.08 and q10 > 0.09:
        spots.append((cx, cy, 0.43, 0.26 * focus * dark * (1 - 0.55 * night)))
    if focus > 0.22:
        for region, start, end in [(L[: h // 6], 0.0, 0.39), (L[-h // 6 :], 1.0, 0.64)]:
            gap = float(np.median(region) - np.median(center))
            if gap > 0.105 and abs(cy - start) > 0.41 and region.std() < 0.21:
                grads.append((0.5, start, 0.5, end, -0.48 * clip(gap / 0.34) * focus))
    bands = []
    for low, high, mid in [(100, 165, 131), (220, 278, 249), (72, 100, 88)]:
        use = (hue > low) & (hue < high) & (C > 0.06)
        if use.mean() > 0.145:
            amount = clip(use.mean() * 2.2)
            bands.append((mid, high - low, 0, 1 - 0.135 * amount, -0.019 * amount))
    # Distinguish a bright field from a few bright pixels. A dark contour
    # against white needs separation, not a grey background.
    pale = clip((med - 0.53) / 0.2) * clip((0.117 - info["chroma90"]) / 0.052)
    sat += 0.076 * clip((0.115 - info["chroma90"]) / 0.065)
    ev += pale * (0.13 + 0.065 * clip((0.94 - q90) / 0.13))
    co *= 1 - 0.51 * pale

    # Preserve the relationship between two separated high-contrast areas.
    # Do not light an empty midpoint or darken one of the areas as an edge.
    def peaks(t):
        t = cv.resize(t, (48, 48), interpolation=cv.INTER_AREA)
        return abs(cv.GaussianBlur(t, (0, 0), 0.8) - cv.GaussianBlur(t, (0, 0), 4))

    signal = cv.GaussianBlur(peaks(L) + 1.4 * peaks(C), (0, 0), 2.25)
    yy, xx = (np.mgrid[:48, :48] + 0.5) / 48
    signal *= np.sqrt(16 * xx * (1 - xx) * yy * (1 - yy))
    first = np.unravel_index(signal.argmax(), signal.shape)
    more = np.hypot(xx - xx[first], yy - yy[first]) > 0.38
    second = np.unravel_index(np.argmax(signal * more), signal.shape)
    paired = signal[first] > 0.029 and signal[second] > 0.76 * signal[first]
    if paired:
        grads = []
        spots = []
        for pt in (first, second):
            px, py = float(xx[pt]), float(yy[pt])
            patch = L[
                np.hypot(np.arange(h)[:, None] / h - py, np.arange(w) / w - px) < 0.12
            ]
            depth = clip((0.49 - np.median(patch)) / 0.27)
            if depth > 0.12 and q10 > 0.09:
                spots.append((px, py, 0.30, 0.15 * depth * (1 - 0.6 * night)))
        cx, cy = (float((a[first] + a[second]) / 2) for a in (xx, yy))
    # The second reading is a restrained full frame. Monochrome stays optional.
    style = "night" if night > 0.52 else "clean"
    if mode == "silver":
        return f.Settings(
            style="silver",
            strength=0.89,
            contrast=0.025,
            detail=0.58,
            spots=tuple(spots),
            gradients=tuple(grads),
            vignette=0.33,
            anchor=(cx, cy),
            shadow_guard=0.65,
        )
    angle = f.finish.estimate(L, "building") if mode == "story" else 0
    if abs(angle) < 0.8:
        angle = 0
    falloff = (0.16 + 0.32 * focus) * (1 - 0.58 * night) * (0.56 if paired else 1)
    # Retain natural saturation in a single strongly colored plane.
    if rich > 0.38 and span < 0.27 and np.mean(C > 0.09) > 0.45:
        style = "ember"
        falloff = 0.05
        spots = []
        co = 0.016
        ev = 0
        sat = 1
    elif med > 0.83 and q10 < 0.52:
        style = "street"
        falloff = 0.11
        ev = 0.01
        co = 0
    elif q90 > 0.84 and med < 0.65 and span > 0.44 and info["chroma90"] < 0.082:
        style = "street"
        co *= 0.3
        ev *= 0.48
    preserve = clip((span - 0.59) / 0.14) * clip((info["chroma90"] - 0.069) / 0.039)
    # Broad light surfaces, small specular glints, and lifted black points
    # require different treatment even at the same median luminance.
    neutral = info["chroma90"] < 0.075
    # A white surround can be backlight behind a much darker focal plane.
    # Keep midtone contrast and open its shadows before treating snow or mist.
    if neutral and q75 > 0.85 and q25 < 0.43 and med < 0.75:
        style, ev, co = "clean", 0.06, 0.07
        falloff = 0.15
        bands, grads = [], []
    elif neutral and q75 > 0.85 and med < 0.78:
        style, ev, co, sat = "air", 0, 0, 1
        falloff = 0
        bands, spots, grads = [], [], []
    elif neutral and q99 > 0.975 and q90 > 0.61 and med < 0.58 and info["green"] < 0.12:
        style, ev, co = "clean", -0.045, 0.025
        preserve = 1
        spots, bands = [], []
        falloff *= 0.4
    elif neutral and med < 0.39 and q99 > 0.78:
        style, ev, co = "night", 0.025, 0.04
        falloff *= 0.48
    elif neutral and q10 > 0.30 and span < 0.34 and med < 0.61:
        style, ev, co = "street", -0.06, 0.075
        falloff *= 0.72
    elif (
        med > 0.57
        and q10 > 0.35
        and q90 < 0.91
        and info["chroma90"] > 0.09
        and soft > 0.12
    ):
        style, ev, co, sat = "ember", 0, 0, 1
        bands, spots, grads = [], [], []
        falloff = 0.04
    elif q99 > 0.97 and q90 > 0.81 and med < 0.51 and texture > 0.50:
        preserve = max(preserve, 0.84)
        co *= 0.5
    s = f.Settings(
        style=style,
        adaptive=True,
        spatial=modern,
        strength=0.94 if mode == "story" else 0.43,
        detail=0.93 - 0.49 * texture,
        contrast=co,
        ev=ev,
        clarity=0.14 - 0.18 * texture,
        glare=0.32,
        saturation=max(1.0, sat) if modern else sat,
        bands=tuple(bands),
        spots=tuple(spots),
        gradients=tuple(grads),
        shadow_guard=0.61,
        rolloff=True,
        angle=angle,
        anchor=(cx, cy),
        vignette=falloff * (0.78 if modern else 1),
    )
    s = f.replace(
        s,
        strength=s.strength * (1 - 0.59 * preserve) * (0.76 if style == "ember" else 1),
    )
    # Reject a stronger reading if it loses local information in a bright region.
    sample = f.small(im, 560)
    trial = f.develop(sample, s, info)
    risk = f.finish.risk(sample, trial)

    def surface(t):
        y = cv.cvtColor(t, cv.COLOR_RGB2GRAY)
        y0 = cv.GaussianBlur(y, (0, 0), 1.3)
        return y0, cv.GaussianBlur(abs(y - y0), (0, 0), 2.2)

    z, u = surface(sample)
    after, v = surface(trial)
    mask = (z > 0.68) & (z < 0.97) & (u > 0.004) & (u < 0.06)
    lost = mask & (after > 0.86) & (after > z + 0.025) & (v < 0.72 * u)
    if lost.sum() > max(25, 0.05 * mask.sum(), 0.0003 * z.size) or sum(risk) > 0:
        s = f.replace(s, strength=s.strength * 0.52)
    return s
