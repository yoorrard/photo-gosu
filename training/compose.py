"""Framing judge: learns what a considered frame looks like from finished CC0 photos.

The photographer's own frame is the good example; careless crops, off-centre cuts and tilts of
the same photo are the bad ones (the idea of the view finding network, Chen et al. 2017).
Nobody labels anything, and no cropping dataset is used. With --taste it also learns which part of an
ordinary photo is worth looking at, from the scores teach.py collects.

    python compose.py best.npy OUT --more pro.npy --pretrained mobilenetv3_small.safetensors
"""

import argparse
import math
import time

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

SIZE = 112


class Judge(nn.Module):
    def __init__(self, pretrained=None):
        super().__init__()
        import timm

        self.enc = timm.create_model("mobilenetv3_small_100", features_only=True, out_indices=(3, 4))
        if pretrained:
            from safetensors.torch import load_file

            self.enc.load_state_dict(load_file(pretrained), strict=False)
        c3, c4 = self.enc.feature_info.channels()
        # composition is about where things are, so the grid is kept instead of averaged away
        self.red = nn.Conv2d(c4, 40, 1)
        self.fc = nn.Sequential(nn.Linear(40 * 16, 96), nn.Hardswish(), nn.Dropout(0.25), nn.Linear(96, 1))

    def forward(self, x):
        _, f = self.enc((x - 0.45) / 0.25)
        return self.fc(F.hardswish(self.red(f)).flatten(1))[:, 0]


def cut(im, box, turn, size, soft):
    """im [3,H,W] -> one view. `soft` is the size it passes through, so sharpness says nothing about cropping."""
    h, w = im.shape[1:]
    if turn:
        a = math.radians(turn)
        c, s = math.cos(a), math.sin(a)
        k = 1 / (c + abs(s))  # stays inside the photo
        t = torch.tensor([[c * k, -s * k, 0], [s * k, c * k, 0]], dtype=torch.float32)[None]
        im = F.grid_sample(im[None], F.affine_grid(t, (1, 3, h, w), align_corners=False), align_corners=False, padding_mode="border")[0]
    x0, y0, x1, y1 = [round(v * n) for v, n in zip(box, (w, h, w, h))]
    v = im[None, :, y0:y1, x0:x1]
    v = F.interpolate(v, size=(soft, soft), mode="bilinear", antialias=True, align_corners=False)
    return F.interpolate(v, size=(size, size), mode="bilinear", align_corners=False) if soft != size else v


def box(rng, lo, hi, hug=False):
    w = rng.uniform(lo, hi)
    h = np.clip(w * math.exp(rng.normal(0, 0.12)), lo, hi)
    x, y = rng.uniform(0, 1 - w), rng.uniform(0, 1 - h)
    if hug:  # pushed against a side: subjects get cut
        x = rng.choice([0, 1 - w]) if rng.random() < 0.75 else x
        y = rng.choice([0, 1 - h]) if rng.random() < 0.6 else y
    return x, y, x + w, y + h


def views(im, rng):
    soft = lambda: int(rng.integers(68, SIZE + 1))
    m = rng.uniform(0.0, 0.05, 4)
    v = [
        cut(im, (0, 0, 1, 1), 0, SIZE, soft()),
        cut(im, (m[0], m[1], 1 - m[2], 1 - m[3]), 0, SIZE, soft()),
        cut(im, box(rng, 0.72, 0.92, True), 0, SIZE, soft()),
        cut(im, box(rng, 0.45, 0.80, rng.random() < 0.5), 0, SIZE, soft()),
        cut(im, box(rng, 0.92, 1.0), rng.choice([-1, 1]) * rng.uniform(2.5, 9), SIZE, soft()),
    ]
    return torch.cat(v)


def fcdb(net, path, n=100):
    """Overlap with the frames people drew by hand. For measuring on this machine only."""
    import io

    import pyarrow.parquet as pq
    from PIL import Image

    t = pq.read_table(path, columns=["image", "crop_normalized"]).to_pylist()[: n * 3 : 3]
    iou, whole = [], []
    for r in t:
        im = Image.open(io.BytesIO(r["image"]["bytes"])).convert("RGB")
        im.thumbnail((256, 256), Image.LANCZOS)
        x = torch.from_numpy(np.asarray(im).copy()).permute(2, 0, 1).float() / 255
        c = [(0.0, 0.0, 1.0, 1.0)]
        for s in (0.9, 0.8, 0.7, 0.6):
            for a in range(5):
                for b in range(5):
                    c.append(((1 - s) * a / 4, (1 - s) * b / 4, (1 - s) * a / 4 + s, (1 - s) * b / 4 + s))
        with torch.no_grad():
            q = net(torch.cat([cut(x, k, 0, SIZE, SIZE) for k in c]))
        g = r["crop_normalized"]
        if len(iou) == 0:
            print("  example truth", g)
        f = lambda p: (lambda i: i / ((p[2] - p[0]) * (p[3] - p[1]) + (g[2] - g[0]) * (g[3] - g[1]) - i))(max(0, min(p[2], g[2]) - max(p[0], g[0])) * max(0, min(p[3], g[3]) - max(p[1], g[1])))
        iou.append(f(c[int(q.argmax())]))
        whole.append(f(c[0]))
    return float(np.mean(iou)), float(np.mean(whole))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data", help="finished photos, [N,S,S,3] bytes")
    ap.add_argument("out")
    ap.add_argument("--more", help="a second set of finished photos")
    ap.add_argument("--init", help="continue from these weights")
    ap.add_argument("--taste", nargs=2, help="folder of ordinary photos and the scores of their frames (teach.py)")
    ap.add_argument("--pretrained")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--batch", type=int, default=40)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--fcdb")
    ap.add_argument("--threads", type=int, default=3)
    z = ap.parse_args()
    torch.set_num_threads(z.threads)
    torch.manual_seed(2)
    rng = np.random.default_rng(2)
    sets = [np.load(p, mmap_mode="r") for p in (z.data, z.more) if p]
    pairs = [(a, i) for a in sets for i in range(len(a)) if a[i, ::16, ::16].any()]
    told = []
    if z.taste:
        import json

        from PIL import Image

        norm = lambda v: (v - v.mean()) / (v.std() + 1e-6)
        for k, b, t, j in json.load(open(z.taste[1])):
            im = torch.from_numpy(np.asarray(Image.open(f"{z.taste[0]}/{k}").convert("RGB")).copy()).permute(2, 0, 1)
            t, j = (torch.tensor(v) for v in (t, j))
            told.append((im, b, norm(norm(t) + norm(j))))
        rng.shuffle(told)

    def asked(ids, rng):
        x, t = [], []
        for i in ids:
            im, b, v = told[i]
            n = rng.permutation(len(b))[:5]
            soft = int(rng.integers(76, SIZE + 1))
            x += [cut(im.float() / 255, b[k], 0, SIZE, soft) for k in n]
            t.append(v[torch.from_numpy(n)])
        return torch.cat(x), torch.stack(t)

    def agree(net):
        """Rank correlation with the scores on photos kept aside."""
        r = []
        for im, b, v in told[:128]:
            q = net(torch.cat([cut(im.float() / 255, k, 0, SIZE, SIZE) for k in b]))
            a, c = q.argsort().argsort().float(), v.argsort().argsort().float()
            r.append(torch.corrcoef(torch.stack([a, c]))[0, 1].item())
        return float(np.mean(r))

    hold = 256
    get = lambda i: torch.from_numpy(np.array(pairs[i][0][pairs[i][1]])).permute(2, 0, 1).float() / 255
    fix = np.random.default_rng(9)
    held = torch.cat([views(get(i), fix) for i in range(hold)])
    net = Judge(z.pretrained)
    if z.init:
        net.load_state_dict(torch.load(z.init))
    opt = torch.optim.AdamW([{"params": net.enc.parameters(), "lr": z.lr * 0.35}, {"params": [*net.red.parameters(), *net.fc.parameters()], "lr": z.lr}], weight_decay=0.03)
    ema = {k: v.clone() for k, v in net.state_dict().items()}
    t0 = time.time()
    step, run = 0, []
    base = [g["lr"] for g in opt.param_groups]
    while (done := (time.time() - t0) / 60 / z.minutes) < 1:
        for g, b in zip(opt.param_groups, base):
            g["lr"] = b * min(1, (step + 1) / 200) * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * done)))
        x = torch.stack([views(get(i), rng) for i in rng.integers(hold, len(pairs), z.batch)])  # [B,5,3,S,S]
        if rng.random() < 0.5:
            x = x.flip(4)
        # one development for all views of a photo: colour must not decide
        k = torch.rand(z.batch, 1, 3, 1, 1) * 0.3 + 0.85
        x = ((x * k) ** (torch.rand(z.batch, 1, 1, 1, 1) * 0.6 + 0.7)).clamp(0, 1)
        x = (x + torch.randn_like(x) * 0.012).flatten(0, 1)
        few = z.batch // 2 if told else 0
        if few:
            v, t = asked(rng.integers(128, len(told), few), rng)
            v = v.flip(3) if rng.random() < 0.5 else v
            x = torch.cat([x, (v + torch.randn_like(v) * 0.012)])
        q = net(x).view(-1, 5)
        q, said = q[: z.batch], q[z.batch :]
        good = q[:, :2]
        loss = F.softplus(1.0 - (good[:, :, None] - q[:, None, 2:]) * 1.5).mean() + 0.3 * F.softplus((q[:, 1] - q[:, 0]) - 0.2).mean() + 0.002 * (q**2).mean()
        if few:
            d, w = said[:, :, None] - said[:, None], t[:, :, None] - t[:, None]
            loss = loss + 1.5 * (F.softplus(-d * w.sign() * 1.5) * w.abs().clamp(max=2)).mean()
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
        if step % 400 == 0 or (time.time() - t0) / 60 > z.minutes:
            keep = {n: v.clone() for n, v in net.state_dict().items()}
            net.load_state_dict(ema)
            net.eval()
            with torch.no_grad():
                q = torch.cat([net(held[i : i + 160]) for i in range(0, len(held), 160)]).view(hold, 5)
            acc = [(q[:, 0] > q[:, i]).float().mean().item() for i in range(1, 5)]
            print(f"{step} {(time.time() - t0) / 60:.1f} min loss {np.mean(run[-400:]):.3f} held out: slight {acc[0]:.2f} side cut {acc[1]:.2f} deep cut {acc[2]:.2f} tilt {acc[3]:.2f}", flush=True)
            if z.fcdb:
                print("  overlap with hand-drawn frames %.3f, whole photo %.3f" % fcdb(net, z.fcdb), flush=True)
            if told:
                with torch.no_grad():
                    print(f"  agrees with the scores {agree(net):.3f}", flush=True)
            torch.save(ema, f"{z.out}/compose.pt")
            net.load_state_dict(keep)
            net.train()
