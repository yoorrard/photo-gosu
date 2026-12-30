"""Level reader: tells how far a photo is turned, and how sure that is.

Ordinary CC0 camera photos are turned by a known amount and the network names it. Photographers
are off by a degree here and there, to both sides alike, so that evens out. Pictures without
anything level or upright in them teach it to answer "cannot tell".

    python level.py pack LIST.json OUT                      LIST: [path, ...] of photos, 512 px or so
    python level.py train OUT/land.npy OUT/port.npy OUT --pretrained mobilenetv3_small.safetensors
"""

import argparse
import json
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

SIZE = 224
STEP = 0.5
BINS = torch.arange(-12, 12 + STEP / 2, STEP)  # degrees


class Level(nn.Module):
    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_100", features_only=True, out_indices=(3, 4))
        if pretrained:
            from safetensors.torch import load_file

            self.enc.load_state_dict(load_file(pretrained), strict=False)
        c3, c4 = self.enc.feature_info.channels()
        self.a = nn.Conv2d(c3, 64, 1)
        self.b = nn.Conv2d(c4, 160, 1)
        self.fc = nn.Sequential(nn.Linear(224, 128), nn.Hardswish(), nn.Dropout(0.1), nn.Linear(128, len(BINS)))

    def forward(self, x):
        c, d = self.enc((x - 0.45) / 0.25)
        c, d = F.hardswish(self.a(c)).mean((2, 3)), F.hardswish(self.b(d)).mean((2, 3))
        return self.fc(torch.cat([c, d], 1))


def read(logits):
    """-> angle in degrees, share of the belief that lies within a degree of it"""
    p = logits.softmax(1)
    near = F.avg_pool1d(p[:, None], 5, 1, 2)[:, 0] * 5
    k = near.argmax(1)
    w = (BINS[None] - BINS[k][:, None]).abs() <= 1.0
    q = p * w
    return (q * BINS).sum(1) / q.sum(1), q.sum(1)


def turned(im, deg, shift, zoom):
    """im [B,3,h,w], one square view each, turned by deg and kept inside the photo."""
    b, _, h, w = im.shape
    a = torch.deg2rad(deg)
    c, s = a.cos(), a.sin()
    half = min(h, w) / 2 / (c.abs() + s.abs()) * zoom  # half side of the largest square inside
    room = torch.tensor([w / 2, h / 2]) - (half * (c.abs() + s.abs()))[:, None]
    mid = shift * room
    y, x = torch.meshgrid(torch.linspace(-1, 1, SIZE), torch.linspace(-1, 1, SIZE), indexing="ij")
    X = half[:, None, None] * (c[:, None, None] * x - s[:, None, None] * y) + mid[:, 0, None, None]
    Y = half[:, None, None] * (s[:, None, None] * x + c[:, None, None] * y) + mid[:, 1, None, None]
    return F.grid_sample(im, torch.stack([X / (w / 2), Y / (h / 2)], -1), align_corners=False, padding_mode="border")


def pack(z):
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image, ImageOps

    L = json.load(open(z.data[0]))

    def one(p):
        im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
        tall = im.height > im.width
        return tall, np.asarray(ImageOps.fit(im, (240, 320) if tall else (320, 240), Image.LANCZOS))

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
    net = Level(z.pretrained)
    if z.init:
        net.load_state_dict(torch.load(z.init, weights_only=True))
    opt = torch.optim.AdamW([{"params": net.enc.parameters(), "lr": z.lr * 0.4}, {"params": [*net.a.parameters(), *net.b.parameters(), *net.fc.parameters()], "lr": z.lr}], weight_decay=0.02)
    base = [g["lr"] for g in opt.param_groups]
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    fix = torch.Generator().manual_seed(5)
    held = []
    for s in sets:
        x = torch.from_numpy(np.array(s[:320])).permute(0, 3, 1, 2).float() / 255
        d = torch.rand(len(x), generator=fix) * 16 - 8
        held.append((turned(x, d, torch.zeros(len(x), 2), 1.0), d))
    held = [torch.cat(v) for v in zip(*held)]
    t0, step, run = time.time(), 0, []
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g, b in zip(opt.param_groups, base):
            g["lr"] = b * min(1, (step + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * done)))
        s = sets[rng.choice(len(sets), p=share)]
        x = torch.from_numpy(np.stack([s[i] for i in rng.integers(320, len(s), z.batch)])).permute(0, 3, 1, 2).float() / 255
        n = len(x)
        if rng.random() < 0.5:
            x = x.flip(3)
        d = torch.where(torch.rand(n) < 0.35, torch.randn(n) * 1.5, torch.rand(n) * 21 - 10.5).clamp(-11, 11)
        x = turned(x, d, torch.rand(n, 2) * 2 - 1, torch.rand(n) * 0.25 + 0.75)
        # fine grain and block marks of the file must not give the turn away
        if rng.random() < 0.6:
            k = int(rng.integers(120, 210))
            x = F.interpolate(F.interpolate(x, size=(k, k), mode="bilinear", antialias=True, align_corners=False), size=(SIZE, SIZE), mode="bilinear", align_corners=False)
        x = ((x * (torch.rand(n, 3, 1, 1) * 0.4 + 0.8)) ** (torch.rand(n, 1, 1, 1) * 0.9 + 0.65)).clamp(0, 1)
        x = x + torch.randn_like(x) * torch.rand(n, 1, 1, 1) * 0.04
        t = (-((BINS[None] - d[:, None]) ** 2) / (2 * 0.6**2)).softmax(1)
        loss = -(t * net(x).log_softmax(1)).sum(1).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 2)
        opt.step()
        with torch.no_grad():
            e = min(0.998, (step + 1) / (step + 20))
            for k, v in net.state_dict().items():
                ema[k].lerp_(v, 1 - e) if v.is_floating_point() else ema[k].copy_(v)
        run.append(loss.item())
        step += 1
        if step % 400 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {k: v.clone() for k, v in net.state_dict().items()}
            net.load_state_dict(ema)
            net.eval()
            with torch.no_grad():
                a, p = read(torch.cat([net(v) for v in held[0].split(80)]))
            err = (a - held[1]).abs()
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-400:]):.3f} middle error {err.median():.2f} " + " ".join(f"sure>{t}: {(p > t).float().mean():.0%} of photos, {(err[p > t] < 1.5).float().mean():.0%} right" for t in (0.5, 0.7, 0.85)), flush=True)
            torch.save(ema, f"{z.data[2]}/level.pt")
            net.load_state_dict(keep)
            net.train()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["pack", "train"])
    ap.add_argument("data", nargs="+")
    ap.add_argument("--init")
    ap.add_argument("--pretrained")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--batch", type=int, default=48)
    ap.add_argument("--lr", type=float, default=1.5e-3)
    ap.add_argument("--threads", type=int, default=3)
    z = ap.parse_args()
    {"pack": pack, "train": train}[z.what](z)
