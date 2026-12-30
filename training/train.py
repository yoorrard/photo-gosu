"""Stage 1: learn to undo careless shooting on professionally finished CC0 photos.
Stage 2: keep that, and nudge real snapshots towards the look of finished photos with a critic.

    python train.py DATA OUT --epochs 18
    python train.py DATA OUT --stage2 --init OUT/tone.pt --epochs 4
    python train.py DATA OUT --init OUT/tone.pt --factors 1 --epochs 5 --lr 5e-4   (v2: weighs what factors.py found weak)

DATA holds pro.npy and snap.npy, uint8 [N,192,192,3], built by prepare.py. Photos are not redistributed.
"""

import argparse
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from degrade import degrade
from factors import card, factors, traits
from model import Darkroom, luma, oklab

ap = argparse.ArgumentParser()
ap.add_argument("data")
ap.add_argument("out")
ap.add_argument("--epochs", type=float, default=18)
ap.add_argument("--batch", type=int, default=24)
ap.add_argument("--lr", type=float, default=1.2e-3)
ap.add_argument("--init")
ap.add_argument("--pretrained")
ap.add_argument("--stage2", action="store_true")
ap.add_argument("--adv", type=float, default=0.012)
ap.add_argument("--threads", type=int, default=4)
ap.add_argument("--hold", type=int, default=192)
ap.add_argument("--factors", type=float, default=0.0)
z = ap.parse_args()
torch.set_num_threads(z.threads)
torch.manual_seed(1)
rng = np.random.default_rng(1)

pro = np.load(f"{z.data}/pro.npy", mmap_mode="r")
hold = z.hold
val = torch.from_numpy(np.array(pro[:hold])).permute(0, 3, 1, 2).float() / 255
g = torch.Generator().manual_seed(5)
val_in = torch.cat([degrade(val[i : i + 32], g) for i in range(0, hold, 32)])

net = Darkroom(None if z.init else z.pretrained)
if z.init:
    net.load_state_dict(torch.load(z.init, weights_only=True))
net.enc.to(memory_format=torch.channels_last)
ema = {k: v.clone() for k, v in net.state_dict().items()}


def batch(a, n):
    i = np.sort(rng.integers(hold if a is pro else 0, len(a), n))
    x = torch.from_numpy(np.array(a[i])).permute(0, 3, 1, 2).float() / 255
    if rng.random() < 0.5:
        x = x.flip(3)
    return x


def loss_fn(y, t, aux):
    a, b = oklab(y), oklab(t)
    d = (a - b).abs()
    point = d[:, :1].mean() + 2.2 * d[:, 1:].mean() * 2
    m = lambda v: F.avg_pool2d(v, 24)
    area = (m(a) - m(b)).abs()
    area = area[:, :1].mean() + 4.4 * area[:, 1:].mean()
    gx = lambda v: v[..., 1:] - v[..., :-1]
    gy = lambda v: v[..., 1:, :] - v[..., :-1, :]
    edge = (gx(a[:, :1]) - gx(b[:, :1])).abs().mean() + (gy(a[:, :1]) - gy(b[:, :1])).abs().mean()
    gr, lut = aux["grid"], aux["lut"]
    flat = (gx(gr) ** 2).mean() + (gy(gr) ** 2).mean() + 0.3 * ((gr[:, 2:] - 2 * gr[:, 1:-1] + gr[:, :-2]) ** 2).mean()
    bend = sum(((lut.roll(-1, k) - 2 * lut + lut.roll(1, k)).narrow(k, 1, lut.shape[k] - 2) ** 2).mean() for k in (2, 3, 4))
    reg = 0.02 * flat + 60 * bend + 0.02 * (lut**2).mean()
    return point + 0.5 * area + 0.6 * edge + reg, point


# the point loss already covers most factors; these make up for what an average over all pixels hides
WEIGHT = dict(neutrals=1.0, character=0.03, excess=2.5, highlights=2.0, shadows=2.0, skin=0.15, sky=0.08, leaves=0.05, contrast=0.3, exposure=0.1)


class Critic(nn.Module):
    """Judges tone and colour only: sees 96 px copies plus joint brightness/colour histograms."""

    def __init__(self):
        super().__init__()
        c = lambda i, o: nn.Sequential(nn.utils.spectral_norm(nn.Conv2d(i, o, 4, 2, 1)), nn.LeakyReLU(0.2))
        self.f = nn.Sequential(c(3, 24), c(24, 48), c(48, 96), c(96, 128), nn.AdaptiveAvgPool2d(1), nn.Flatten())
        self.h = nn.Sequential(nn.utils.spectral_norm(nn.Linear(16 + 12, 48)), nn.LeakyReLU(0.2))
        self.o = nn.Sequential(nn.utils.spectral_norm(nn.Linear(176, 64)), nn.LeakyReLU(0.2), nn.utils.spectral_norm(nn.Linear(64, 1)))

    def forward(self, x):
        x = F.avg_pool2d(x, 2)
        k = oklab(x)
        y, c = k[:, 0].flatten(1), (k[:, 1:] ** 2).sum(1).add(1e-6).sqrt().flatten(1)
        hist = lambda v, n, s: torch.relu(1 - (v[:, None] * s - torch.arange(n)[None, :, None]).abs()).mean(2) * 4
        t = torch.cat([k[:, :1] * 2 - 1, k[:, 1:] * 5], 1)
        return self.o(torch.cat([self.f(t), self.h(torch.cat([hist(y, 16, 15), hist(c, 12, 44)], 1))], 1))[:, 0]


def evaluate(state=None):
    keep = None
    if state is not None:
        keep = {k: v.clone() for k, v in net.state_dict().items()}
        net.load_state_dict(state)
    net.eval()
    with torch.no_grad():
        p = [net(val_in[i : i + 32])[0] for i in range(0, hold, 32)]
        y = torch.cat(p)
        e = lambda a: (oklab(a) - oklab(val)).pow(2).sum(1).sqrt().mean().item() * 100
        r = e(y), e(val_in)
        if z.factors:
            print('  ' + ' '.join(f'{k} {v:.3f}' for k, v in card(net, val_in, val).items()), flush=True)
    net.train()
    if keep is not None:
        net.load_state_dict(keep)
    return r


enc = list(net.enc.parameters())
rest = [p for n, p in net.named_parameters() if not n.startswith("enc.") and n != "basis"]
opt = torch.optim.AdamW([dict(params=enc, lr=z.lr * 0.35), dict(params=rest, lr=z.lr), dict(params=[net.basis], lr=z.lr * 0.5, weight_decay=0)], weight_decay=0.01, betas=(0.9, 0.99))
steps = int(z.epochs * len(pro) / z.batch)
sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1, (s + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * min(1, s / steps)))))
if z.stage2:
    snap = np.load(f"{z.data}/snap.npy", mmap_mode="r")
    critic = Critic()
    copt = torch.optim.Adam(critic.parameters(), lr=4e-4, betas=(0.5, 0.99))
print(len(pro), "finished photos", steps, "steps", "start", evaluate(), flush=True)
t0, run = time.time(), 0.0
net.train()
for s in range(steps):
    t = batch(pro, z.batch)
    x = degrade(t)
    y, aux = net(x)
    loss, point = loss_fn(y, t, aux)
    if z.factors:
        f = factors(y, t)
        loss = loss + z.factors * sum(w * f[k].mean() for k, w in WEIGHT.items())
        # an average error is smallest when every photo is pulled towards the middle; keep the results as different as the photos are
        loss = loss + z.factors * 0.04 * (traits(y).std(0) - traits(t).std(0)).abs().mean()
    if z.stage2:
        q = batch(snap, z.batch)
        fake, fa = net(q)
        real = batch(pro, z.batch)
        dr, df = critic(real), critic(fake.detach())
        dl = F.softplus(-(dr - df.mean())).mean() + F.softplus(df - dr.mean()).mean()
        copt.zero_grad()
        dl.backward()
        copt.step()
        ramp = min(1, s / 300)
        fool = F.softplus(-(critic(fake) - dr.detach().mean())).mean()
        # stay a retouch: penalise only large departures from the snapshot
        away = F.relu((oklab(fake) - oklab(q)).abs().mean((1, 2, 3)) - 0.055).mean()
        loss = loss + z.adv * ramp * fool + 2 * away + loss_fn(fake, fake.detach(), fa)[0]
    opt.zero_grad()
    loss.backward()
    nn.utils.clip_grad_norm_(net.parameters(), 1.0)
    opt.step()
    sched.step()
    d = min(0.998, (s + 1) / (s + 20))
    with torch.no_grad():
        for k, v in net.state_dict().items():
            ema[k] = ema[k] * d + v * (1 - d) if v.is_floating_point() else v.clone()
    run += point.item()
    if (s + 1) % 200 == 0:
        extra = f" critic {dl.item():.3f}" if z.stage2 else ""
        print(f"{s+1}/{steps} train {run/2:.4f}{extra} {(time.time()-t0)/60:.1f} min", flush=True)
        run = 0.0
    if (s + 1) % 800 == 0 or s + 1 == steps:
        torch.save(ema, f"{z.out}/tone{'2' if z.stage2 else ''}.pt")
        print("  dE100 val, untouched:", evaluate(ema), flush=True)
