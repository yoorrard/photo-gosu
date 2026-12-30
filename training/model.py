"""Differentiable darkroom.

A small encoder looks at a 192 px copy of the photo and only predicts *settings*:
white balance, an exposure map indexed by position and brightness, and the mix of a
few smooth colour tables. Pixels are produced by the same fixed renderer that the
Rust core uses at full resolution, so nothing is ever painted or invented.
"""

import torch
import torch.nn as nn
import torch.nn.functional as F

SIZE, BINS, GRID, LUT, BASIS = 192, 8, 12, 17, 12
GF_R, GF_EPS = 9, 0.008


def s2l(x):
    return torch.where(x <= 0.04045, x / 12.92, ((x.clamp_min(0) + 0.055) / 1.055) ** 2.4)


def l2s(x):
    x = x.clamp_min(1e-7)
    return torch.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055)


def luma(x):  # encoded luma, Rec.709 weights on encoded values
    return (x * x.new_tensor([0.2126, 0.7152, 0.0722]).view(1, 3, 1, 1)).sum(1, True)


def box(x, r):
    k = 2 * r + 1
    x = F.pad(x, (r, r, r, r), mode="replicate")
    return F.avg_pool2d(F.avg_pool2d(x, (k, 1), 1), (1, k), 1)


def guided(t, r=GF_R, eps=GF_EPS):
    m = box(t, r)
    v = (box(t * t, r) - m * m).clamp_min(0)
    a = v / (v + eps)
    b = m * (1 - a)
    return box(a, r) * t + box(b, r)


def shoulder(s, top, k=0.86):
    """Rolls off encoded values above k so that `top`, what white was pushed to, lands exactly on 1.
    With no added light it is the identity, so untouched highlights keep all their texture."""
    x = (s - k).clamp_min(0) / (1 - k)
    m = ((top - k) / (1 - k)).clamp_min(1)
    return torch.where(s <= k, s, k + (1 - k) * x * (1 + x / (m * m)) / (1 + x))


def slice_grid(g, base):
    """g: [B, BINS, GH, GW] in stops, base: [B,1,H,W] in 0..1"""
    b, _, h, w = base.shape
    ys = (torch.arange(h, device=g.device) + 0.5) / h * 2 - 1
    xs = (torch.arange(w, device=g.device) + 0.5) / w * 2 - 1
    yy, xx = torch.meshgrid(ys, xs, indexing="ij")
    # bins sit at 0, 1/(BINS-1) ... 1 (align corners on the brightness axis)
    z = (base[:, 0].clamp(0, 1) * (BINS - 1) + 0.5) / BINS * 2 - 1
    p = torch.stack([xx.expand(b, -1, -1), yy.expand(b, -1, -1), z], -1)[:, None]
    return F.grid_sample(g[:, None], p, mode="bilinear", padding_mode="border", align_corners=False)[:, 0]


def apply_lut(x, lut):
    """x: [B,3,H,W], lut: [B,3,N,N,N] indexed [b][g][r]"""
    n = lut.shape[-1]
    p = x.clamp(0, 1).permute(0, 2, 3, 1)
    p = ((p * (n - 1) + 0.5) / n * 2 - 1)[:, None]
    return F.grid_sample(lut, p, mode="bilinear", padding_mode="border", align_corners=False)[:, :, 0]


def render(x, wb, grid, lut):
    base = guided(luma(x))
    ev = slice_grid(grid, base)
    gain = torch.exp(wb).view(-1, 3, 1, 1) * torch.exp2(ev)
    s = shoulder(l2s(s2l(x) * gain), l2s(gain))
    return s + apply_lut(s, lut), ev


def stats(x):
    """Brightness histogram and mean colours. Cheap global cues for exposure and cast."""
    y = luma(x).flatten(1)
    c = torch.linspace(0, 1, 24, device=x.device)
    h = torch.relu(1 - (y[:, None] - c[None, :, None]).abs() * 23).mean(2)
    m = x.flatten(2).mean(2)
    lo = (x * (1 - x)).flatten(2).mean(2)
    return torch.cat([h * 4, m, lo], 1)


class Darkroom(nn.Module):
    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_100", features_only=True, out_indices=(3, 4))
        if pretrained:
            from safetensors.torch import load_file

            miss = self.enc.load_state_dict(load_file(pretrained), strict=False)
            assert len(miss.missing_keys) < 4, miss.missing_keys
        c3, c4 = self.enc.feature_info.channels()
        self.fc = nn.Sequential(nn.Linear(c4 + 30, 160), nn.Hardswish(), nn.Linear(160, 96), nn.Hardswish())
        self.head = nn.Linear(96, 3 + BASIS + BINS)
        self.red = nn.Conv2d(c4, 48, 1)
        self.loc = nn.Sequential(nn.Conv2d(c3 + 48 + 32, 64, 1), nn.Hardswish(), nn.Conv2d(64, 64, 3, padding=1, groups=64), nn.Conv2d(64, 48, 1), nn.Hardswish(), nn.Conv2d(48, BINS, 1))
        self.mix = nn.Linear(96, 32)
        g = torch.linspace(0, 1, LUT)
        self.basis = nn.Parameter(torch.randn(BASIS, 3, LUT, LUT, LUT) * 1e-3)
        nn.init.zeros_(self.head.weight)
        nn.init.zeros_(self.head.bias)
        nn.init.normal_(self.head.weight[3 : 3 + BASIS], std=0.05)
        nn.init.zeros_(self.loc[-1].weight)
        nn.init.zeros_(self.loc[-1].bias)

    def settings(self, x):
        f3, f4 = self.enc((x - 0.45) / 0.25)
        z = self.fc(torch.cat([f4.mean((2, 3)), stats(x)], 1))
        h = self.head(z)
        up = F.interpolate(self.red(f4), size=f3.shape[2:], mode="bilinear", align_corners=False)
        m = self.mix(z)[:, :, None, None].expand(-1, -1, *f3.shape[2:])
        loc = self.loc(torch.cat([f3, up, m], 1))
        return h, loc

    def forward(self, x):
        h, loc = self.settings(x)
        wb, w, cur = unpack(h)
        grid = 2.6 * torch.tanh((cur[:, :, None, None] + loc) / 2.6)
        lut = torch.einsum("bk,kcxyz->bcxyz", w, self.basis)
        y, ev = render(x, wb, grid, lut)
        return y, dict(wb=wb, grid=grid, lut=lut, ev=ev, w=w)


def unpack(h):
    return 0.6 * torch.tanh(h[:, :3]), h[:, 3 : 3 + BASIS], h[:, 3 + BASIS :]


M1 = torch.tensor([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]])
M2 = torch.tensor([[0.2104542553, 0.793617785, -0.0040720468], [1.9779984951, -2.428592205, 0.4505937099], [0.0259040371, 0.7827717662, -0.808675766]])


def oklab(x):
    l = torch.einsum("ij,bjhw->bihw", M1.to(x), s2l(x.clamp(0, 1)))
    return torch.einsum("ij,bjhw->bihw", M2.to(x), (l + 1e-5) ** (1 / 3))
