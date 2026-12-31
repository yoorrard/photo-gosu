"""Level reader: tells how far a photo is turned, and how sure that is.

The directions of all edges are counted in 6 x 6 parts of the photo (`evidence`), and a small network
reads the turn from those counts. Turning a photo only slides the counts along, so every photo is
measured once and then stands for all turns, and the network slides its answer the same way.
Ordinary CC0 camera photos are off by a degree here and there. Two networks, each taught on one half
of them, first find how far the photos of the other half are off (`own`), and the final one is taught
with that put right. Pictures without anything level or upright teach it to answer "cannot tell".

    python level.py pack LIST.json OUT            LIST: [path, ...] of photos, 512 px or so
    python level.py own OUT/evidence.npy OUT
    python level.py train OUT/evidence.npy OUT --own OUT/own.npy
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
TURNS = 360  # counts over 180 degrees
FINE = 61  # those within 15 degrees of level or upright are read finely
BINS = torch.arange(-12, 12 + STEP / 2, STEP)  # degrees


def gauss(x, sigma):
    r = int(sigma * 2.5 + 0.5)
    k = torch.exp(-(torch.arange(-r, r + 1.0) ** 2) / (2 * sigma**2))
    k = (k / k.sum()).repeat(x.shape[1], 1, 1, 1)
    x = F.conv2d(F.pad(x, (r, r, 0, 0), "replicate"), k, groups=x.shape[1])
    return F.conv2d(F.pad(x, (0, 0, r, r), "replicate"), k.transpose(2, 3), groups=x.shape[1])


def evidence(g):
    """[B,1,h,w] grey 0..1 -> [B, CELLS*CELLS, TURNS]; 0 is an upright edge, TURNS/2 a level one"""
    b, _, h, w = g.shape
    g = gauss(g, 0.8)
    gx = (g[:, :, 1:-1, 2:] - g[:, :, 1:-1, :-2])[:, 0]
    gy = (g[:, :, 2:, 1:-1] - g[:, :, :-2, 1:-1])[:, 0]
    xx, yy, xy = gauss(torch.stack([gx * gx, gy * gy, gx * gy], 1), 1.6).unbind(1)
    e = xx + yy
    d = torch.sqrt((xx - yy) ** 2 + 4 * xy**2)
    weight = (d / (e + 1e-5)) ** 2 * e / (e + 0.003)
    p = torch.rad2deg(0.5 * torch.atan2(2 * xy, xx - yy)) / STEP  # direction of change
    h, w = h - 2, w - 2
    cell = (torch.arange(h) * CELLS // h)[:, None] * CELLS + (torch.arange(w) * CELLS // w)[None]
    cell = (cell + torch.arange(b)[:, None, None] * CELLS * CELLS) * TURNS
    i = p.floor()
    f = p - i
    i = i.long() % TURNS
    out = torch.zeros(b * CELLS * CELLS * TURNS)
    out.index_add_(0, (cell + i).reshape(-1), (weight * (1 - f)).reshape(-1))
    out.index_add_(0, (cell + (i + 1) % TURNS).reshape(-1), (weight * f).reshape(-1))
    return (out.view(b, -1, TURNS) / (h * w / (CELLS * CELLS)) * 30).sqrt()


def views(e, slide=None):
    """what the network sees: counts near level and near upright for each part, and all directions coarsely"""
    b, n, _ = e.shape
    at = torch.arange(TURNS)[None] - (0 if slide is None else slide[:, None])
    e = e.gather(2, (at % TURNS)[:, None].expand(b, n, TURNS)) if slide is not None else e
    near = torch.arange(FINE) - FINE // 2
    fine = torch.cat([e[:, :, near % TURNS], e[:, :, near + TURNS // 2]], 1)
    coarse = e.roll(15, 2).view(b, n, 12, 30).mean(3).reshape(b, -1)
    return fine, coarse


class Level(nn.Module):
    def __init__(self, wide=128):
        super().__init__()
        n = CELLS * CELLS
        self.know = nn.Sequential(nn.Linear(n * 12, 128), nn.Hardswish(), nn.Dropout(0.3), nn.Linear(128, wide + len(BINS)))
        self.a = nn.Conv2d(n * 4, wide, (1, 5), padding=(0, 2))
        self.b = nn.Conv2d(wide, wide, (1, 7), padding=(0, 6), dilation=(1, 2))
        self.c = nn.Conv2d(wide, wide, (1, 7), padding=(0, 12), dilation=(1, 4))
        self.d = nn.Conv2d(wide, wide, (1, 5), padding=(0, 2))
        self.e = nn.Conv2d(wide, 1, 1)
        self.drop = nn.Dropout2d(0.15)
        self.wide = wide

    def forward(self, fine, coarse):
        act = F.hardswish
        share = fine / (fine.amax(2, keepdim=True) + 0.1)  # a faint but clean line counts too
        x = self.drop(torch.cat([fine, share], 1)[:, :, None])
        k = self.know(coarse)
        x = act(self.a(x))
        x = x + act(self.b(x)) * torch.sigmoid(k[:, : self.wide, None, None])
        x = x + act(self.c(self.drop(x)))
        x = x + act(self.d(x))
        cut = (FINE - len(BINS)) // 2
        return self.e(x)[:, 0, 0, cut : cut + len(BINS)] + k[:, self.wide :]


def read(logits):
    """-> angle in degrees, share of the belief that lies within a degree of it"""
    p = logits.softmax(1)
    near = F.avg_pool1d(p[:, None], 5, 1, 2)[:, 0] * 5
    k = near.argmax(1)
    w = (BINS[None] - BINS[k][:, None]).abs() <= 1.0
    q = p * w
    return (q * BINS).sum(1) / q.sum(1), q.sum(1)


def pack(z):
    """three views of every photo, the last two cropped and in other light"""
    from multiprocessing import Pool

    L = json.load(open(z.data[0]))
    with Pool(4) as pool:
        done = [r for r in pool.imap(measure, enumerate(L), chunksize=50) if r is not None]
    np.save(f"{z.data[1]}/evidence.npy", np.stack(done))
    print(len(done), "photos")


def measure(job):
    from PIL import Image, ImageOps

    torch.set_num_threads(1)
    i, p = job
    rng = np.random.default_rng(i)
    try:
        im = ImageOps.exif_transpose(Image.open(p)).convert("L")
    except OSError:
        return None
    out = []
    for n in range(3):
        v = im
        if n:
            k = rng.uniform(0.6, 0.95)
            w, h = int(im.width * k), int(im.height * k)
            x, y = rng.integers(0, im.width - w + 1), rng.integers(0, im.height - h + 1)
            v = im.crop((x, y, x + w, y + h))
        k = LONG / max(v.size)
        v = np.asarray(v.resize((round(v.width * k), round(v.height * k)), Image.LANCZOS), dtype=np.float32) / 255
        if n:
            v = np.clip(v * rng.uniform(0.7, 1.2), 0, 1) ** rng.uniform(0.65, 1.55) + rng.normal(0, rng.uniform(0, 0.02), v.shape)
        e = evidence(torch.from_numpy(v.astype(np.float32))[None, None])[0]
        out.append((e * 45).round().clamp(0, 255).byte().numpy())
    return np.stack(out)


def own(z):
    torch.set_num_threads(z.threads)
    E = np.load(z.data[0], mmap_mode="r")
    off = np.zeros(len(E), np.float32)
    for part in (0, 1):
        net = train(z, np.flatnonzero(np.arange(len(E)) % 2 == part))
        rest = np.flatnonzero(np.arange(len(E)) % 2 != part)
        with torch.no_grad():
            for i in np.array_split(rest, 40):
                a, p = read(net(*views(torch.from_numpy(E[i, 0].copy()).float() / 45)))
                off[i] = torch.where((p > 0.5) & (a.abs() < 5), a, 0 * a).numpy()
    np.save(f"{z.data[1]}/own.npy", off)
    print(f"{(off != 0).mean():.0%} of the photos could be read, middle turn {np.median(np.abs(off[off != 0])):.2f}")


def train(z, ids=None):
    torch.set_num_threads(z.threads)
    torch.manual_seed(3)
    E = np.load(z.data[0], mmap_mode="r")
    off = torch.from_numpy(np.load(z.own)) if z.own else torch.zeros(len(E))
    ids = np.arange(1200, len(E)) if ids is None else ids[ids >= 1200]
    net = Level()
    opt = torch.optim.AdamW(net.parameters(), lr=z.lr, weight_decay=0.05)
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    rng = np.random.default_rng(3)
    load = lambda i, v: torch.from_numpy(E[i, v].copy()).float() / 45
    held = load(slice(0, 1200), 0)
    hs = torch.randint(-16, 17, (len(held),), generator=torch.Generator().manual_seed(5))
    held = views(held, hs)
    t0, step, run = time.time(), 0, []
    mirror = (torch.arange(CELLS)[:, None] * CELLS + torch.arange(CELLS).flip(0)[None]).reshape(-1)
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g in opt.param_groups:
            g["lr"] = z.lr * min(1, (step + 1) / 100) * (0.01 + 0.99 * 0.5 * (1 + math.cos(math.pi * done)))
        i = np.sort(rng.choice(ids, z.batch))
        x = load(i, rng.integers(0, 3, z.batch))
        o = off[torch.from_numpy(i)]
        if rng.random() < 0.5:
            x, o = x[:, mirror][:, :, (-torch.arange(TURNS)) % TURNS], -o
        s = torch.where(torch.rand(len(x)) < 0.3, (torch.randn(len(x)) * 3).round(), (torch.rand(len(x)) * 43 - 21.5).round()).long().clamp(-22, 22)
        d = (s * STEP + o).clamp(-12, 12)
        t = (-((BINS[None] - d[:, None]) ** 2) / (2 * 0.6**2)).softmax(1)
        loss = -(t * net(*views(x, s)).log_softmax(1)).sum(1).mean()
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
        if step % 500 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {k: v.clone() for k, v in net.state_dict().items()}
            net.load_state_dict(ema)
            net.eval()
            with torch.no_grad():
                out = net(*held)
                a, p = read(out)
            err = (a - hs * STEP - off[:1200]).abs()
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-500:]):.3f} middle error {err.median():.2f} " + " ".join(f"sure>{t}: {(p > t).float().mean():.0%} of photos, {(err[p > t] < 1.5).float().mean():.0%} right" for t in (0.5, 0.7, 0.85)), flush=True)
            torch.save(ema, f"{z.data[1]}/level.pt")
            net.load_state_dict(keep)
            net.train()
    net.load_state_dict(ema)
    return net.eval()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["pack", "own", "train"])
    ap.add_argument("data", nargs="+")
    ap.add_argument("--own")
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--threads", type=int, default=4)
    z = ap.parse_args()
    {"pack": pack, "own": own, "train": train}[z.what](z)
