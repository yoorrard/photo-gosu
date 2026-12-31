"""Level reader: tells how far a photo is turned, and how sure that is.

The directions of the edges are counted in every part of the photo (`evidence`), and a small network
reads the turn from those counts. Turning a photo only slides the counts, and so does the network's
answer, which is why it learns from few photos. Ordinary CC0 camera photos are turned by a known
amount and the network names it. Photographers are off by a degree here and there, to both sides
alike, so that evens out. Pictures without anything level or upright teach it to answer "cannot tell".

    python level.py pack LIST.json OUT                      LIST: [path, ...] of photos, 512 px or so
    python level.py train OUT/land.npy OUT/port.npy OUT
"""

import argparse
import json
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

LONG = 400  # long side of the photo when edges are measured
CELLS = 6
STEP = 0.5
REACH = 15  # edges up to this far from level or upright are counted finely
FINE = int(2 * REACH / STEP) + 1
BINS = torch.arange(-12, 12 + STEP / 2, STEP)  # degrees


def gauss(x, sigma):
    r = int(sigma * 2.5 + 0.5)
    k = torch.exp(-(torch.arange(-r, r + 1.0) ** 2) / (2 * sigma**2))
    k = (k / k.sum()).repeat(x.shape[1], 1, 1, 1)
    x = F.conv2d(F.pad(x, (r, r, 0, 0), "replicate"), k, groups=x.shape[1])
    return F.conv2d(F.pad(x, (0, 0, r, r), "replicate"), k.transpose(2, 3), groups=x.shape[1])


def evidence(g):
    """[B,1,h,w] grey 0..1 -> [B, CELLS*CELLS*2, FINE] edges near level and near upright, [B, CELLS*CELLS*12] all directions"""
    b, _, h, w = g.shape
    g = gauss(g, 0.8)
    gx = (g[:, :, 1:-1, 2:] - g[:, :, 1:-1, :-2])[:, 0]
    gy = (g[:, :, 2:, 1:-1] - g[:, :, :-2, 1:-1])[:, 0]
    xx, yy, xy = gauss(torch.stack([gx * gx, gy * gy, gx * gy], 1), 1.6).unbind(1)
    e = xx + yy
    d = torch.sqrt((xx - yy) ** 2 + 4 * xy**2)
    weight = (d / (e + 1e-5)) ** 2 * e / (e + 0.003)
    a = torch.rad2deg(0.5 * torch.atan2(2 * xy, xx - yy))  # direction of change: 0 = upright edge, +-90 = level edge
    h, w = h - 2, w - 2
    cell = (torch.arange(h) * CELLS // h)[:, None] * CELLS + (torch.arange(w) * CELLS // w)[None]
    cell = cell + torch.arange(b)[:, None, None] * CELLS * CELLS
    n = b * CELLS * CELLS
    area = h * w / (CELLS * CELLS)
    out = torch.zeros(n * 2 * FINE)
    level = torch.where(a > 0, a - 90, a + 90)
    for k, v in enumerate((level, a)):
        ok = v.abs() < REACH - 0.01
        p = (v[ok] + REACH) / STEP
        i = p.long()
        f = p - i
        at = (cell[ok] * 2 + k) * FINE + i
        out.index_add_(0, at, weight[ok] * (1 - f))
        out.index_add_(0, at + 1, weight[ok] * f)
    turn = ((a + 90) / 15).long().clamp(0, 11)
    coarse = torch.zeros(n * 12).index_add_(0, (cell * 12 + turn).reshape(-1), weight.reshape(-1))
    return (out.view(b, -1, FINE) / area * 30).sqrt(), (coarse.view(b, -1) / area).sqrt()


class Level(nn.Module):
    def __init__(self, wide=96):
        super().__init__()
        n = CELLS * CELLS
        self.know = nn.Sequential(nn.Linear(n * 12, 192), nn.Hardswish(), nn.Dropout(0.1), nn.Linear(192, wide * 2 + len(BINS)))
        self.a = nn.Conv2d(n * 4, wide, (1, 7), padding=(0, 3))
        self.b = nn.Conv2d(wide, wide, (1, 9), padding=(0, 8), dilation=(1, 2))
        self.c = nn.Conv2d(wide, wide, (1, 9), padding=(0, 12), dilation=(1, 3))
        self.d = nn.Conv2d(wide, wide, (1, 5), padding=(0, 2))
        self.e = nn.Conv2d(wide, 1, 1)
        self.drop = nn.Dropout2d(0.1)
        self.wide = wide

    def forward(self, fine, coarse):
        act = F.hardswish
        share = fine / (fine.amax(2, keepdim=True) + 0.15)  # a faint but clean line counts too
        x = torch.cat([fine, share], 1)[:, :, None]
        k = self.know(coarse)
        g1, g2, prior = k[:, : self.wide, None, None], k[:, self.wide : 2 * self.wide, None, None], k[:, 2 * self.wide :]
        x = act(self.a(x)) * torch.sigmoid(g1)
        x = x + act(self.b(self.drop(x)))
        x = x + act(self.c(x)) * torch.sigmoid(g2)
        x = x + act(self.d(x))
        cut = (FINE - len(BINS)) // 2
        return self.e(x)[:, 0, 0, cut : cut + len(BINS)] + prior


def read(logits):
    """-> angle in degrees, share of the belief that lies within a degree of it"""
    p = logits.softmax(1)
    near = F.avg_pool1d(p[:, None], 5, 1, 2)[:, 0] * 5
    k = near.argmax(1)
    w = (BINS[None] - BINS[k][:, None]).abs() <= 1.0
    q = p * w
    return (q * BINS).sum(1) / q.sum(1), q.sum(1)


def turned(im, deg, shift, zoom):
    """im [B,1,h,w] turned by deg, in the largest frame of the same shape that stays inside the photo."""
    b, _, h, w = im.shape
    a = torch.deg2rad(deg)
    c, s = a.cos(), a.sin()
    k = zoom / torch.maximum(c + w / h * s.abs(), c + h / w * s.abs())
    long = LONG / max(h, w)
    oh, ow = round(h * long), round(w * long)
    room = torch.stack([w / 2 * (1 - k * (c + h / w * s.abs())), h / 2 * (1 - k * (c + w / h * s.abs()))], 1).clamp(min=0)
    mid = shift * room
    y, x = torch.meshgrid(torch.linspace(-1, 1, oh) * h / 2, torch.linspace(-1, 1, ow) * w / 2, indexing="ij")
    c, s, k = c[:, None, None], s[:, None, None], k[:, None, None]
    X = k * (c * x - s * y) + mid[:, 0, None, None]
    Y = k * (s * x + c * y) + mid[:, 1, None, None]
    return F.grid_sample(im, torch.stack([X / (w / 2), Y / (h / 2)], -1), align_corners=False, padding_mode="border")


def pack(z):
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image, ImageOps

    L = json.load(open(z.data[0]))

    def one(p):
        im = ImageOps.exif_transpose(Image.open(p)).convert("L")
        tall = im.height > im.width
        return tall, np.asarray(ImageOps.fit(im, (360, 480) if tall else (480, 360), Image.LANCZOS))

    land, port = [], []
    with ThreadPoolExecutor(4) as ex:
        for tall, a in ex.map(one, L):
            (port if tall else land).append(a)
    np.save(f"{z.data[1]}/land.npy", np.stack(land))
    np.save(f"{z.data[1]}/port.npy", np.stack(port))
    print(len(land), len(port))


def train(z):
    torch.set_num_threads(z.threads)
    torch.manual_seed(3)
    rng = np.random.default_rng(3)
    sets = [np.load(p, mmap_mode="r") for p in z.data[:2]]
    share = np.array([len(s) for s in sets], float)
    share /= share.sum()
    net = Level()
    if z.init:
        net.load_state_dict(torch.load(z.init, weights_only=True))
    opt = torch.optim.AdamW(net.parameters(), lr=z.lr, weight_decay=0.03)
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    fix = torch.Generator().manual_seed(5)
    held = []
    for s in sets:
        x = torch.from_numpy(np.array(s[:320]))[:, None].float() / 255
        d = torch.rand(len(x), generator=fix) * 16 - 8
        held.append((*evidence(turned(x, d, torch.zeros(len(x), 2), 1.0)), d))
    held = [torch.cat(v) for v in zip(*held)]
    t0, step, run = time.time(), 0, []
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g in opt.param_groups:
            g["lr"] = z.lr * min(1, (step + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * done)))
        with torch.no_grad():
            s = sets[rng.choice(len(sets), p=share)]
            x = torch.from_numpy(np.stack([s[i] for i in rng.integers(320, len(s), z.batch)]))[:, None].float() / 255
            n = len(x)
            if rng.random() < 0.5:
                x = x.flip(3)
            d = torch.where(torch.rand(n) < 0.35, torch.randn(n) * 1.5, torch.rand(n) * 21 - 10.5).clamp(-11, 11)
            x = turned(x, d, torch.rand(n, 2) * 2 - 1, torch.rand(n) * 0.25 + 0.75)
            # fine grain and block marks of the file must not give the turn away
            if rng.random() < 0.4:
                k = float(rng.uniform(0.5, 0.9))
                size = x.shape[2:]
                x = F.interpolate(F.interpolate(x, scale_factor=k, mode="bilinear", antialias=True, align_corners=False), size=size, mode="bilinear", align_corners=False)
            x = ((x * (torch.rand(n, 1, 1, 1) * 0.5 + 0.7)) ** (torch.rand(n, 1, 1, 1) * 0.9 + 0.65)).clamp(0, 1)
            x = x + torch.randn_like(x) * torch.rand(n, 1, 1, 1) * 0.03
            fine, coarse = evidence(x)
        t = (-((BINS[None] - d[:, None]) ** 2) / (2 * 0.6**2)).softmax(1)
        loss = -(t * net(fine, coarse).log_softmax(1)).sum(1).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 2)
        opt.step()
        with torch.no_grad():
            e = min(0.998, (step + 1) / (step + 20))
            for k, v in net.state_dict().items():
                ema[k].lerp_(v, 1 - e)
        run.append(loss.item())
        step += 1
        if step % 400 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {k: v.clone() for k, v in net.state_dict().items()}
            net.load_state_dict(ema)
            net.eval()
            with torch.no_grad():
                a, p = read(net(held[0], held[1]))
            err = (a - held[2]).abs()
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-400:]):.3f} middle error {err.median():.2f} " + " ".join(f"sure>{t}: {(p > t).float().mean():.0%} of photos, {(err[p > t] < 1.5).float().mean():.0%} right" for t in (0.5, 0.7, 0.85)), flush=True)
            torch.save(ema, f"{z.data[2]}/level.pt")
            net.load_state_dict(keep)
            net.train()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["pack", "train"])
    ap.add_argument("data", nargs="+")
    ap.add_argument("--init")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--threads", type=int, default=3)
    z = ap.parse_args()
    {"pack": pack, "train": train}[z.what](z)
