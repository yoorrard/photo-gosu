"""Finds the light that lamps, signs and flames scatter over a photo through the lens, so that the engine can take it off.

Lens glare is light added on top of the picture. It is made here the way a lens makes it: the brightest parts of CC0
photos, brighter than the file can say, are spread by a mix of narrow and wide blurs with the tint of a coated lens, and
the network learns to tell what was added. Snow, skies, white walls and blown highlights without glare are the other half
of the lesson: nothing was added there.

    python glare.py OUT finished.npy [more.npy ...] --pretrained mobilenetv3_small.safetensors
"""

import argparse
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from model import l2s, luma, s2l

SIZE = 192
PAD = 64


class Glare(nn.Module):
    """Encoded photo in, root of the added light out (linear, per channel, half the size of the photo)."""

    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_100", features_only=True, out_indices=(0, 1, 2, 3, 4))
        if pretrained:
            from safetensors.torch import load_file

            self.enc.load_state_dict(load_file(pretrained), strict=False)
        c = self.enc.feature_info.channels()
        w = [16, 24, 40, 64, 96]
        self.side = nn.ModuleList(nn.Conv2d(a, b, 1) for a, b in zip(c, w))
        self.mix = nn.ModuleList(nn.Sequential(nn.Conv2d(b, b, 3, 1, 1, groups=b), nn.BatchNorm2d(b), nn.Conv2d(b, a, 1), nn.Hardswish()) for a, b in zip(w[:-1], w[1:]))
        self.register_buffer("box", torch.full((3, 1, 2, 2), 0.25))
        self.end = nn.Sequential(nn.Conv2d(w[0] + 3, 32, 3, 1, 1), nn.Hardswish(), nn.Conv2d(32, 3, 3, 1, 1))

    def forward(self, x):
        f = [s(v) for s, v in zip(self.side, self.enc(x))]
        y = f[4]
        for i in (3, 2, 1, 0):
            y = self.mix[i](y)
            y = F.interpolate(y, scale_factor=2, mode="bilinear", align_corners=False) + f[i]
        return self.end(torch.cat([y, F.conv2d(x, self.box, stride=2, groups=3)], 1))


def scatter(s):
    """[B,3,H,W] light of the lamps -> what the lens spreads of it."""
    b, _, h, w = s.shape
    n = h + 2 * PAD
    u = lambda *k: torch.rand(b, *k)
    f = torch.fft.rfft2(F.pad(s, [PAD] * 4))
    fy, fx = torch.fft.fftfreq(n).view(1, 1, n, 1), torch.fft.rfftfreq(n).view(1, 1, 1, n // 2 + 1)
    r2 = fx**2 + fy**2
    psf = 0
    lean = torch.stack([1 + 0.5 * u() * (u() < 0.5), 0.75 + 0.25 * u(), 1 + 0.9 * u() * (u() < 0.6)], 1).view(b, 3, 1, 1)
    for size, most in ((0.008, 0.30), (0.02, 0.22), (0.05, 0.14), (0.11, 0.08), (0.24, 0.04)):
        q = (size * w * (0.7 + 0.6 * u())).view(b, 1, 1, 1)
        tint = (lean * (0.85 + 0.3 * u(3)).view(b, 3, 1, 1)).clamp(0.3, 2.4)
        psf = psf + (most * u() ** 1.5).view(b, 1, 1, 1) * tint * torch.exp(-2 * (math.pi * q) ** 2 * r2)
    # rays from smears on the glass
    a = u() * math.pi
    for k in range(2):
        t = a + k * math.pi / 2 * (u() > 0.3)
        c, d = torch.cos(t).view(b, 1, 1, 1), torch.sin(t).view(b, 1, 1, 1)
        long = (0.10 + 0.25 * u()).view(b, 1, 1, 1) * w
        psf = psf + ((u() < 0.25) * 0.05 * u()).view(b, 1, 1, 1) * torch.exp(-2 * math.pi**2 * (long**2 * (fx * c + fy * d) ** 2 + 2.0 * (fy * c - fx * d) ** 2))
    return torch.fft.irfft2(f * psf, s=(n, n))[:, :, PAD : PAD + h, PAD : PAD + w].clamp_min(0)


def lesson(y):
    """Finished photos -> what a phone would have taken, and the light that the lens added (linear)."""
    b, _, h, w = y.shape
    u = lambda lo, hi: torch.rand(b, 1, 1, 1) * (hi - lo) + lo
    hit = lambda p: (torch.rand(b, 1, 1, 1) < p).float()
    l = s2l(y)
    # dim scenes are where glare is seen, but it has to be told from every kind of brightness
    l = l * torch.exp2(hit(0.6) * u(-3.5, 0.0) + hit(0.25) * u(0.0, 1.5))
    lamps = torch.zeros_like(l)
    ys, xs = torch.linspace(0, 1, h).view(1, 1, h, 1), torch.linspace(0, 1, w).view(1, 1, 1, w)
    for _ in range(4):
        # lamps of our own: round or long, warm, cold or coloured
        a, ra, rb = u(0, math.pi), torch.exp(u(-5.0, -2.9)), 0
        rb = ra * u(0.25, 1.0)
        dx, dy = xs - u(-0.03, 1.03), ys - u(-0.03, 1.03)
        d = ((dx * torch.cos(a) + dy * torch.sin(a)) / ra) ** 2 + ((dy * torch.cos(a) - dx * torch.sin(a)) / rb) ** 2
        tone = 1 - torch.rand(b, 3, 1, 1) * u(0.0, 0.5) * hit(0.7)
        lamps = lamps + hit(0.35) * torch.sigmoid((1 - d) * 4) * tone
    lamps = lamps * hit(0.75)
    own = (luma(l) > 0.85).float() * (F.avg_pool2d((luma(l) > 0.85).float(), 31, 1, 15) < 0.3) * hit(0.6)
    l = l * (1 - lamps.amax(1, True).clamp(0, 1)) + lamps * 1.5
    v = scatter((lamps * 3 + l.clamp(0, 1) * own) * torch.exp(u(0.3, 2.9))) * hit(0.66)
    v = v * (v.amax((1, 2, 3), True) > 0.004)
    x = l2s((l + v).clamp(0, 1))
    x = (x + torch.randn_like(x) * u(0.0, 0.012)).clamp(0, 1)
    return torch.round(x * 255) / 255, v, l


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("data", nargs="+")
    ap.add_argument("--pretrained")
    ap.add_argument("--init")
    ap.add_argument("--minutes", type=float, default=45)
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--threads", type=int, default=4)
    z = ap.parse_args()
    torch.set_num_threads(z.threads)
    torch.manual_seed(5)
    rng = np.random.default_rng(5)
    sets = [np.load(p, mmap_mode="r") for p in z.data]
    pairs = [(a, i) for a in sets for i in range(len(a)) if a[i, ::16, ::16].any()]
    rng.shuffle(pairs)

    def get(ids):
        o = []
        for i in ids:
            a, k = pairs[i]
            n = a.shape[1]
            x, y = rng.integers(0, n - SIZE + 1, 2)
            v = a[k][y : y + SIZE, x : x + SIZE]
            o.append(v[:, ::-1] if rng.random() < 0.5 else v)
        return torch.from_numpy(np.stack(o)).permute(0, 3, 1, 2).float() / 255

    def check(net):
        """Share of the added light that is found, and what is wrongly taken where nothing was added."""
        net.eval()
        with torch.no_grad():
            g = torch.cat([net((hx[i : i + 32] - 0.45) / 0.25) for i in range(0, len(hx), 32)]).clamp_min(0) ** 2
        v = F.avg_pool2d(hv, 2)
        k = v.flatten(1).sum(1) > 0
        net.train()
        return 1 - ((g - v).abs().sum((1, 2, 3))[k] / v.sum((1, 2, 3))[k].clamp_min(1e-3)).median().item(), g[~k].mean().item() / v[k].mean().item()

    with torch.no_grad():
        hx, hv, _ = (torch.cat(q) for q in zip(*[lesson(get(range(i, i + 32))) for i in range(0, 256, 32)]))
    net = Glare(z.pretrained).to(memory_format=torch.channels_last)
    if z.init:
        net.load_state_dict(torch.load(z.init))
    new = [p for n, p in net.named_parameters() if not n.startswith("enc.")]
    opt = torch.optim.AdamW([{"params": net.enc.parameters(), "lr": z.lr * 0.3}, {"params": new, "lr": z.lr}], weight_decay=0.01)
    base = [g["lr"] for g in opt.param_groups]
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    t0, step, run = time.time(), 0, []
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g, b in zip(opt.param_groups, base):
            g["lr"] = b * min(1, (step + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * done)))
        with torch.no_grad():
            x, v, l = lesson(get(rng.integers(256, len(pairs), z.batch)))
            want, seen = F.avg_pool2d(v, 2), F.avg_pool2d(s2l(x), 2)
            clean = l2s((seen - want).clamp(0, 1))
            free = 1 - (F.avg_pool2d(luma(x), 2) > 0.97).float()  # inside a lamp nobody can tell
        o = net(((x - 0.45) / 0.25).contiguous(memory_format=torch.channels_last))
        got = o.clamp_min(0) ** 2
        loss = ((o - want.sqrt()).abs() * free).mean() + ((l2s((seen - got).clamp_min(1e-5)) - clean).abs() * free).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 1)
        opt.step()
        with torch.no_grad():
            e = min(0.998, (step + 1) / (step + 20))
            for n, v in net.state_dict().items():
                ema[n].lerp_(v, 1 - e) if v.is_floating_point() else ema[n].copy_(v)
        run.append(loss.item())
        step += 1
        if step % 200 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {n: v.clone() for n, v in net.state_dict().items()}
            net.load_state_dict(ema)
            found, wrong = check(net)
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-200:]):.4f} found {found:.2f} of the glare, took {wrong:.3f} as much where there was none", flush=True)
            torch.save(ema, f"{z.out}/glare.pt")
            net.load_state_dict(keep)
