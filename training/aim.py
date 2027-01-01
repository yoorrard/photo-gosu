"""Reads how the finished photo should look from a careless one: where its dark, middle and bright tones
lie, its overall tint and how colourful it is. The engine then works towards these numbers.

Finished CC0 photos are harmed in known ways (exposure, contrast, haze, back light, white balance), and the
network learns to tell what the untouched photo measured. Nobody labels anything.

    python aim.py OUT finished.npy [more.npy ...] --pretrained mobilenetv3_small.safetensors
"""

import argparse
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from degrade import degrade
from model import l2s, luma, s2l

SIZE = 128
AT = (0.03, 0.15, 0.50, 0.85, 0.97)
BINS = 24
SCALE = torch.tensor([10.0] * 5 + [0.1, 0.1, 0.06])  # puts every number on about the same footing
OUT = len(SCALE)
# An unsure guess lands in the middle and makes photos flat. So dark tones are guessed on the dark side, bright ones on the
# bright side: the share of finished photos that may lie below the guess.
LEAN = torch.tensor([0.34, 0.42, 0.50, 0.58, 0.62, 0.50, 0.50, 0.58])


def lab(x):
    l = s2l(x)
    m = x.new_tensor([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    v = torch.einsum("rc,bchw->brhw", m, l) / x.new_tensor([0.9505, 1.0, 1.089]).view(1, 3, 1, 1)
    f = torch.where(v > 0.008856, v.clamp_min(1e-6) ** (1 / 3), 7.787 * v + 16 / 116)
    return 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])


def measure(x):
    """[B,3,H,W] encoded -> [B,8]: five tones, mean a and b, mean colourfulness."""
    t = luma(x).flatten(1)
    q = torch.quantile(t, torch.tensor(AT), dim=1).T
    a, b = lab(x)
    return torch.cat([q, torch.stack([a.mean((1, 2)), b.mean((1, 2)), torch.hypot(a, b).mean((1, 2))], 1)], 1)


def spread(x):
    """Share of the photo below each of BINS levels of brightness."""
    t = luma(x).flatten(1)
    return torch.stack([((i + 1) / BINS - t).mul(BINS).add(0.5).clamp(0, 1).mean(1) for i in range(BINS)], 1)


class Aim(nn.Module):
    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_100", features_only=True, out_indices=(4,))
        if pretrained:
            from safetensors.torch import load_file

            self.enc.load_state_dict(load_file(pretrained), strict=False)
        self.red = nn.Conv2d(self.enc.feature_info.channels()[0], 160, 1)
        self.fc = nn.Sequential(nn.Linear(160 + BINS + OUT, 192), nn.Hardswish(), nn.Dropout(0.1), nn.Linear(192, OUT))

    def head(self, f, facts):
        return self.fc(torch.cat([F.hardswish(self.red(f)).mean((2, 3)), facts], 1))

    def forward(self, x):
        now = measure(x) * SCALE
        return now + self.head(self.enc((x - 0.45) / 0.25)[0], torch.cat([spread(x), now * 0.2], 1))


def harm(y):
    b = len(y)
    u = lambda lo, hi: torch.rand(b, 1, 1, 1) * (hi - lo) + lo
    hit = lambda p: (torch.rand(b, 1, 1, 1) < p).float()
    x = degrade(y)
    # the ends are where they should be and only the middle is too dark or too light: a face in the shade under a white sky
    t = luma(x).clamp_min(0.004)
    x = (x * t ** (hit(0.35) * (torch.exp(u(-0.45, 0.85)) - 1))).clamp(0, 1)
    l = s2l(x)
    # far too little or too much light, a dark side against a bright one
    low = F.avg_pool2d(luma(l), 25, 1, 12, count_include_pad=False)
    cut = low.flatten(1).quantile(0.5, dim=1).view(b, 1, 1, 1)
    side = F.avg_pool2d((low < cut).float(), 9, 1, 4, count_include_pad=False)
    back = hit(0.25)
    l = l * (1 - back) + back * l * (side * u(0.2, 0.7) + (1 - side) * u(1.0, 1.4))
    l = l * torch.exp2(hit(0.45) * u(-2.6, 1.7))
    x = l2s(l.clamp(0, 1))
    # flat and milky
    k = hit(0.12) * u(0.15, 0.55)
    x = x * (1 - k) + k * u(0.3, 0.75)
    x = torch.round(x * 255) / 255
    keep = hit(0.15)
    return keep * y + (1 - keep) * x


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("data", nargs="+")
    ap.add_argument("--pretrained")
    ap.add_argument("--init")
    ap.add_argument("--minutes", type=float, default=35)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--lr", type=float, default=1.5e-3)
    ap.add_argument("--threads", type=int, default=4)
    z = ap.parse_args()
    torch.set_num_threads(z.threads)
    torch.manual_seed(3)
    rng = np.random.default_rng(3)
    sets = [np.load(p, mmap_mode="r") for p in z.data]
    pairs = [(a, i) for a in sets for i in range(len(a)) if a[i, ::16, ::16].any()]
    rng.shuffle(pairs)

    def get(ids, cut=True):
        v = torch.from_numpy(np.stack([pairs[i][0][pairs[i][1]] for i in ids])).permute(0, 3, 1, 2).float() / 255
        k = torch.rand(len(v), 2) * 0.3 + 0.7 if cut else torch.ones(len(v), 2)
        t = torch.zeros(len(v), 2, 3)
        t[:, 0, 0], t[:, 1, 1] = k[:, 0] * (1 - 2 * (torch.rand(len(v)) < 0.5) * cut), k[:, 1]
        t[:, :, 2] = (torch.rand(len(v), 2) * 2 - 1) * (1 - k)
        return F.grid_sample(v, F.affine_grid(t, (len(v), 3, SIZE, SIZE), align_corners=False), align_corners=False, padding_mode="border")

    hold = 512
    with torch.no_grad():
        y = get(range(hold), False)
        hx, hy = torch.cat([harm(y[i : i + 64]) for i in range(0, hold, 64)]), measure(y)
        plain = (measure(hx) - hy).abs().mean(0)
    net = Aim(z.pretrained).to(memory_format=torch.channels_last)
    if z.init:
        net.load_state_dict(torch.load(z.init))
    opt = torch.optim.AdamW([{"params": net.enc.parameters(), "lr": z.lr * 0.4}, {"params": [*net.red.parameters(), *net.fc.parameters()], "lr": z.lr}], weight_decay=0.03)
    base = [g["lr"] for g in opt.param_groups]
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    t0, step, run = time.time(), 0, []
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g, b in zip(opt.param_groups, base):
            g["lr"] = b * min(1, (step + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * done)))
        with torch.no_grad():
            y = get(rng.integers(hold, len(pairs), z.batch))
            x, want = harm(y), measure(y) * SCALE
        got = net(x.contiguous(memory_format=torch.channels_last))
        loss = (F.smooth_l1_loss(got, want, beta=0.15, reduction="none") * torch.where(want > got, LEAN, 1 - LEAN) * 2).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 2)
        opt.step()
        with torch.no_grad():
            e = min(0.998, (step + 1) / (step + 20))
            for n, v in net.state_dict().items():
                ema[n].lerp_(v, 1 - e) if v.is_floating_point() else ema[n].copy_(v)
        run.append(loss.item())
        step += 1
        if step % 300 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {n: v.clone() for n, v in net.state_dict().items()}
            net.load_state_dict(ema)
            net.eval()
            with torch.no_grad():
                d = torch.cat([net(hx[i : i + 64]) for i in range(0, hold, 64)]) / SCALE - hy
                e, side = d.abs().mean(0), d.median(0).values
            f = lambda v: " ".join(f"{q:.3f}" if i < 5 else f"{q:.1f}" for i, q in enumerate(v.tolist()))
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-300:]):.4f} off by {f(e)} (harmed {f(plain)}), leaning {f(side)}", flush=True)
            torch.save(ema, f"{z.out}/aim.pt")
            net.load_state_dict(keep)
            net.train()
