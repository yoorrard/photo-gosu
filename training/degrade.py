"""Turn a well-finished photo into a plausible careless snapshot.

Each step undoes something a photographer or a good camera did: exposure, contrast
balance, local light, clean air, white balance, colour separation, low noise.
"""

import torch
import torch.nn.functional as F
from model import guided, l2s, luma, s2l


def degrade(y, g=None):
    b, _, h, w = y.shape
    n = lambda s=1.0, m=0.0: torch.randn(b, 1, 1, 1, generator=g) * s + m
    u = lambda lo, hi: torch.rand(b, 1, 1, 1, generator=g) * (hi - lo) + lo
    hit = lambda p: (torch.rand(b, 1, 1, 1, generator=g) < p).float()
    # contrast balance between large areas, and flat or harsh micro contrast
    t = luma(y)
    base = guided(t, r=int(torch.randint(6, 15, (1,), generator=g)))
    k = torch.exp(n(0.30, -0.10)).clamp(0.5, 1.75)
    p = u(0.30, 0.62)
    nt = (p + (base - p) * k + (t - base) * u(0.65, 1.05)).clamp(0.002, 1.05)
    x = s2l((y * (nt / t.clamp_min(0.004)).clamp(0.2, 4.0)).clamp(0, 1.1))
    # exposure, uneven light, back light on the middle of the frame
    ev = n(0.55, -0.30).clamp(-2.0, 1.1)
    field = F.interpolate(torch.randn(b, 1, 4, 4, generator=g), size=(h, w), mode="bicubic", align_corners=False)
    ev = ev + field * n(0.28).abs()
    ys, xs = torch.linspace(-1, 1, h).view(1, 1, h, 1), torch.linspace(-1, 1, w).view(1, 1, 1, w)
    blob = torch.exp(-(((xs - n(0.3)) ** 2) / 0.35 + ((ys - n(0.3)) ** 2) / 0.45))
    ev = ev - blob * u(0.3, 1.5) * hit(0.22) * (1 - 0.6 * base)
    x = x * torch.exp2(ev)
    # veil of haze or lens flare
    a = torch.cat([u(0.6, 0.9), u(0.65, 0.92), u(0.7, 1.0)], 1)
    v = u(0.0, 0.22) * hit(0.35)
    x = x * (1 - v) + a * v
    # white balance, sometimes strong, sometimes different in the shadows
    s = 0.09 + 0.14 * hit(0.3)
    temp, tint = n() * s, n() * s * 0.4
    gain = torch.cat([temp, -tint, -temp], 1)
    shade = 1 + n(0.8) * hit(0.3) * (1 - base)
    x = x * torch.exp(gain * shade)
    # colour separation
    yl = (x * x.new_tensor([0.2126, 0.7152, 0.0722]).view(1, 3, 1, 1)).sum(1, True)
    x = (yl + (x - yl) * u(0.42, 1.08)).clamp(0, 1)
    x = l2s(x)
    sg = (n(0.012).abs() + 0.001) * (1.25 - x)
    x = (x + torch.randn(x.shape, generator=g) * sg).clamp(0, 1)
    x = torch.round(x * 255) / 255
    keep = hit(0.08)
    return keep * y + (1 - keep) * x
