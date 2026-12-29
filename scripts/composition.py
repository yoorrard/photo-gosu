"""Optional closer framing. Refuse crops that fragment strong shapes."""

import cv2 as cv
import numpy as np


def frame(image):
    h, w = image.shape[:2]
    if min(h, w) < 96 or max(h, w) > 3 * min(h, w):
        return ()
    z = min(1, 300 / max(h, w))
    h, w = round(z * h), round(z * w)
    im = cv.resize(image, (w, h), interpolation=cv.INTER_AREA)
    l = cv.cvtColor(im, cv.COLOR_RGB2GRAY)
    if l.std() < 0.04:
        return ()

    def structure(x):
        return abs(cv.GaussianBlur(x, (0, 0), 1.2) - cv.GaussianBlur(x, (0, 0), 7))

    forms = structure(l) + 0.55 * structure(np.ptp(im, axis=2))
    yy, xx = np.mgrid[:h, :w]
    x = (xx + 0.5) / w
    y = (yy + 0.5) / h
    energy = (
        cv.GaussianBlur(forms, (0, 0), 3) * (16 * x * (1 - x) * y * (1 - y)) ** 0.36
    )
    if energy.max() < 0.022:
        return ()
    unweighted = cv.GaussianBlur(forms, (0, 0), 2)
    protected = (energy > 0.61 * energy.max()) | (unweighted > 0.74 * unweighted.max())
    py, px = np.where(protected)
    total = energy.sum()
    mx, my = (float((t * energy).sum() / total) for t in (x, y))

    def offset(t):
        return min(abs(t - v) for v in (0.35, 0.5, 0.65))

    base = offset(mx) + offset(my)
    clutter = np.abs(l - np.median(l)) + 0.6 * forms
    rim = np.array(
        [
            clutter[:3].mean(),
            clutter[-3:].mean(),
            clutter[:, :3].mean(),
            clutter[:, -3:].mean(),
        ]
    )
    mean = max(0.01, float(clutter.mean()))
    high = max(0.004, float(forms.mean()))
    best = 0.028
    winner = ()
    for top in (0, 0.06, 0.13, 0.21, 0.29):
        for bottom in (0, 0.05, 0.11, 0.18):
            for left in (0, 0.06, 0.14, 0.22):
                for right in (0, 0.06, 0.14, 0.22):
                    area = (1 - top - bottom) * (1 - left - right)
                    if area < 0.62 or area > 0.945:
                        continue
                    a, b, c, d = (
                        round(left * w),
                        round(top * h),
                        w - round(right * w),
                        h - round(bottom * h),
                    )
                    if (
                        (a and px.min() < a + 0.04 * w)
                        or (b and py.min() < b + 0.04 * h)
                        or (c < w and px.max() > c - 0.04 * w)
                        or (d < h and py.max() > d - 0.04 * h)
                    ):
                        continue
                    loss = 1 - energy[b:d, a:c].sum() / total
                    if loss > 0.12:
                        continue
                    u = (mx - left) / (1 - left - right)
                    v = (my - top) / (1 - top - bottom)
                    edges = [
                        np.s_[b : b + 3, a:c],
                        np.s_[d - 3 : d, a:c],
                        np.s_[b:d, a : a + 3],
                        np.s_[b:d, c - 3 : c],
                    ]
                    cuts = [j for j, t in enumerate((top, bottom, left, right)) if t]
                    cut = max(forms[edges[j]].mean() for j in cuts) / high
                    if cut > 1.15:
                        continue
                    quiet = sum(
                        np.clip((rim[j] - clutter[edges[j]].mean()) / mean, -1, 1)
                        for j in cuts
                    )
                    score = (
                        0.52 * (base - offset(u) - offset(v))
                        + 0.36 * (1 - area)
                        - 1.4 * loss
                        + 0.09 * quiet
                        - 0.035 * cut
                        - 0.017 * len(cuts)
                    )
                    if score > best:
                        best = score
                        winner = (a / w, b / h, c / w, d / h)
    return winner
