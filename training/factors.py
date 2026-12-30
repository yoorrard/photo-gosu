"""The measurable part of docs/aesthetics.md, one number per factor, lower is better.

Used twice: as a scorecard that a new model has to pass, and as part of what training minimises.
Composition, moment and taste are left out on purpose. The developing model cannot change the
first two, and rewarding a "beauty score" directly only teaches it to exaggerate.

    python factors.py HELD.npy A.pt [B.pt ...]
"""

import torch
import torch.nn.functional as F
from model import oklab

NAMES = ("exposure", "contrast", "highlights", "shadows", "neutrals", "skin", "sky", "leaves", "character", "excess", "area")

SPREAD = torch.tensor([0.0972, 0.0438, 0.0781, 0.0783, 0.0226, 0.0475, 0.388, 0.38, 0.0269, 0.0171, 0.0171])


def ramp(x, lo, hi):
    t = ((x - lo) / (hi - lo)).clamp(0, 1)
    return t * t * (3 - 2 * t)


def band(h, mid, half):
    d = ((h - mid + 180) % 360 - 180).abs()
    return 1 - ramp(d, half * 0.35, half)


def traits(v):
    """Eleven numbers that say what kind of photo this is, each in units of how much finished photos differ. [B,11]"""
    k = oklab(v)
    l, a, b = k[:, 0].flatten(1), k[:, 1].flatten(1), k[:, 2].flatten(1)
    c = (a * a + b * b).clamp_min(1e-8).sqrt()
    fine = (k[:, :1] - F.avg_pool2d(k[:, :1], 9, 1, 4, count_include_pad=False)).flatten(1)
    q = torch.quantile(l, torch.tensor([0.02, 0.98]), 1)
    hue = ((a - a.mean(1, True)) ** 2 + (b - b.mean(1, True)) ** 2).mean(1).clamp_min(1e-8).sqrt()
    out = [
        l.mean(1), l.std(1), q[0], q[1], fine.std(1), F.avg_pool2d(k[:, :1], 24).flatten(1).std(1),
        (c.mean(1) + 0.01).log(), (torch.quantile(c, 0.95, 1) + 0.01).log(), b.mean(1), a.mean(1), hue,
    ]
    return torch.stack(out, 1) / SPREAD


def factors(y, t):
    """y: result, t: the finished photo, both encoded RGB [B,3,H,W]. Returns {name: [B]}."""
    a, b = oklab(y), oklab(t)
    d = a - b
    l, c = b[:, 0], (b[:, 1:] ** 2).sum(1).clamp_min(1e-8).sqrt()
    h = torch.rad2deg(torch.atan2(b[:, 2], b[:, 1])) % 360
    off = (d[:, 1:] ** 2).sum(1).clamp_min(1e-10).sqrt()  # colour error alone
    all_ = (d**2).sum(1).clamp_min(1e-10).sqrt()
    m = lambda v: v.mean((1, 2))
    # mean over the pixels a factor is about; photos without them score 0 and are not counted
    part = lambda v, w: (v * w).sum((1, 2)) / (w.sum((1, 2)) + 0.004 * w.shape[1] * w.shape[2])
    skin = band(h, 50, 38) * ramp(c, 0.03, 0.06) * (1 - ramp(c, 0.14, 0.20)) * ramp(l, 0.35, 0.55)
    sky = band(h, 248, 50) * ramp(c, 0.02, 0.05) * ramp(l, 0.45, 0.65)
    leaf = band(h, 128, 45) * ramp(c, 0.03, 0.07)
    grey = 1 - ramp(c, 0.008, 0.022)
    top, low = y.max(1).values, a[:, 0]
    return {
        "exposure": m(d[:, 0]).abs(),
        "contrast": (a[:, 0].flatten(1).std(1) - l.flatten(1).std(1)).abs(),
        # texture that the photo had and the result lost at either end
        "highlights": m(F.relu(top - 0.965) / 0.035 * (1 - ramp(t.max(1).values, 0.93, 0.98))),
        "shadows": m(F.relu(0.16 - low) / 0.16 * ramp(l, 0.17, 0.27)),
        "neutrals": part(off, grey),
        "skin": part(all_ + off, skin),
        "sky": part(all_ + off, sky),
        "leaves": part(all_ + off, leaf),
        # what kind of photo it is: dark ones stay dark, calm ones calm, colourful ones come alive
        "character": (traits(y) - traits(t)).abs().mean(1),
        "excess": m(F.relu((a[:, 1:] ** 2).sum(1).clamp_min(1e-8).sqrt() - c - 0.01)),
        "area": F.avg_pool2d(d[:, :1], 24).abs().mean((1, 2, 3)),
    }


@torch.no_grad()
def card(net, x, t):
    """Average of every factor times 100, for degraded photos x and their finished versions t."""
    f = [factors(net(x[i : i + 32])[0] if net else x[i : i + 32], t[i : i + 32]) for i in range(0, len(x), 32)]
    return {k: 100 * torch.cat([v[k] for v in f]).mean().item() for k in NAMES}


if __name__ == "__main__":
    import sys

    import numpy as np
    from degrade import degrade
    from model import Darkroom

    t = torch.from_numpy(np.array(np.load(sys.argv[1], mmap_mode="r")[:384])).permute(0, 3, 1, 2).float() / 255
    g = torch.Generator().manual_seed(5)
    x = torch.cat([degrade(t[i : i + 32], g) for i in range(0, len(t), 32)])
    rows = {"untouched": card(None, x, t)}
    for p in sys.argv[2:]:
        net = Darkroom(None).eval()
        net.load_state_dict(torch.load(p, weights_only=True))
        rows[p.split("/")[-2] + "/" + p.split("/")[-1]] = card(net, x, t)
    print(f"{'':12}" + "".join(f"{k[-16:]:>18}" for k in rows))
    for n in NAMES:
        print(f"{n:12}" + "".join(f"{r[n]:18.3f}" for r in rows.values()))
