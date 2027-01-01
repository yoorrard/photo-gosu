"""Which way is up: a small network that notices photos lying on their side.

Finished CC0 photos are taken as upright and shown in all four directions, darker, flatter and
closer than they are, since that is how unfinished photos look.

    python turn.py OUT mobilenetv3_small_050.safetensors best.npy pro.npy [--epochs 7]
"""

import argparse
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

SIZE = 112


class Turn(nn.Module):
    """How likely the photo stands 0, 90, 180, 270 degrees (counter-clockwise) off."""

    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_050", features_only=True, out_indices=(4,))
        if pretrained:
            from safetensors.torch import load_file

            self.enc.load_state_dict(load_file(pretrained), strict=False)
        self.red = nn.Conv2d(self.enc.feature_info.channels()[-1], 48, 1)
        self.fc = nn.Sequential(nn.Linear(48 * 16, 96), nn.Hardswish(), nn.Dropout(0.25), nn.Linear(96, 4))

    def forward(self, x):  # pixels as (v - 0.45) / 0.25
        return self.fc(F.hardswish(self.red(self.enc(x)[0])).flatten(1))


def views(im, g, train):
    """im [n,h,w,3] uint8, upright -> pictures and the direction each was given"""
    x = im.permute(0, 3, 1, 2).float() / 255
    n, s = len(x), x.shape[2]
    if train:
        a = torch.empty(n, 4).uniform_(generator=g)
        side = 0.62 + 0.38 * a[:, :2]
        at = (2 * a[:, 2:] - 1) * (1 - side)
        m = torch.zeros(n, 2, 3)
        m[:, 0, 0] = side[:, 0] * torch.where(torch.rand(n, generator=g) < 0.5, 1.0, -1.0)
        m[:, 1, 1] = side[:, 1]
        m[:, :, 2] = at
        x = F.avg_pool2d(x, 1 + (s > 200))
        x = F.grid_sample(x, F.affine_grid(m, (n, 3, SIZE, SIZE), align_corners=False), align_corners=False)
        b = torch.rand(n, 3, generator=g)[:, :, None, None, None]
        x = x.clamp(1e-4, 1) ** (0.75 + 1.1 * b[:, 0]) * (0.45 + 0.6 * b[:, 1])
        grey = x.mean(1, keepdim=True)
        x = grey + (x - grey) * (1.2 * b[:, 2])
    else:
        x = F.interpolate(x, size=(SIZE, SIZE), mode="bilinear", antialias=True, align_corners=False)
    k = torch.randint(4, (n,), generator=g)
    x = torch.stack([v.rot90(int(r), (1, 2)) for v, r in zip(x, k)])
    return (x - 0.45) / 0.25, k


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("pretrained")
    ap.add_argument("packs", nargs="+")
    ap.add_argument("--epochs", type=float, default=7)
    ap.add_argument("--batch", type=int, default=96)
    o = ap.parse_args()
    g = torch.Generator().manual_seed(1)
    packs = [torch.from_numpy(np.load(p)) for p in o.packs]
    at = torch.tensor([(a, b) for a, p in enumerate(packs) for b in range(len(p))])[torch.randperm(sum(map(len, packs)), generator=g)]
    test, train = at[:1200], at[1200:]

    def batch(rows):
        size = packs[0].shape[1]
        return [(packs[a][rows[rows[:, 0] == a, 1]]) for a in range(len(packs)) if (rows[:, 0] == a).any()], size

    def pictures(rows, train):
        x, k = zip(*[views(p, g, train) for p in batch(rows)[0]])
        return torch.cat(x), torch.cat(k)

    net = Turn(o.pretrained)
    steps = int(o.epochs * len(train) / o.batch)
    opt = torch.optim.AdamW([{"params": net.enc.parameters(), "lr": 8e-4}, {"params": [*net.red.parameters(), *net.fc.parameters()], "lr": 2e-3}], weight_decay=0.03)
    plan = torch.optim.lr_scheduler.OneCycleLR(opt, [8e-4, 2e-3], total_steps=steps, pct_start=0.15)
    t = time.time()
    for s in range(1, steps + 1):
        x, k = pictures(train[torch.randint(len(train), (o.batch,), generator=g)], True)
        loss = F.cross_entropy(net(x), k, label_smoothing=0.03)
        opt.zero_grad()
        loss.backward()
        opt.step()
        plan.step()
        if s % 400 == 0 or s == steps:
            net.eval()
            with torch.no_grad():
                p, k = zip(*[(net(x).softmax(1), k) for x, k in (pictures(test[i : i + 200], False) for i in range(0, len(test), 200))])
            p, k = torch.cat(p), torch.cat(k)
            best, which = p.max(1)
            sure = best > 0.9
            print(f"{s}/{steps} loss {loss.item():.3f} right {(which == k).float().mean():.3f} sure {sure.float().mean():.3f} right when sure {(which == k)[sure].float().mean():.4f} {time.time() - t:.0f}s", flush=True)
            net.train()
            torch.save(net.state_dict(), f"{o.out}/turn.pt")
