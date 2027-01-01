"""What people like to look at, for the framing judge: many frames of each ordinary CC0 photo, scored by the published
aesthetic predictor (CLIP ViT-L/14 with the sac+logos+ava1 head of christophschuhmann/improved-aesthetic-predictor)
and by the judge learned from photographers' own frames. Only the scores are kept.

    python teach.py PHOTOS PREDICTOR.safetensors compose.pt OUT.json
"""

import glob
import json
import os
import sys

import numpy as np
import torch
import torch.nn.functional as F
from compose import SIZE, Judge, cut
from PIL import Image
from safetensors.torch import load_file
from transformers import CLIPVisionConfig, CLIPVisionModelWithProjection

FRAMES = 11


class Taste:
    def __init__(self, path):
        sd = load_file(path)
        top = {k: v for k, v in sd.items() if k.startswith("layers.")}
        self.net = CLIPVisionModelWithProjection(CLIPVisionConfig(hidden_size=1024, intermediate_size=4096, num_hidden_layers=24, num_attention_heads=16, patch_size=14, image_size=224, projection_dim=768, hidden_act="quick_gelu"))
        self.net.load_state_dict({k: v for k, v in sd.items() if k not in top}, strict=False)
        self.net.eval()
        self.top = [(top[f"layers.{i}.weight"], top[f"layers.{i}.bias"]) for i in sorted({int(k.split(".")[1]) for k in top})]
        self.m = torch.tensor([0.48145466, 0.4578275, 0.40821073])[:, None, None]
        self.d = torch.tensor([0.26862954, 0.26130258, 0.27577711])[:, None, None]

    def __call__(self, x):
        with torch.autocast("cpu", dtype=torch.bfloat16):
            e = self.net((x - self.m) / self.d).image_embeds
        e = F.normalize(e.float(), dim=-1)
        for w, b in self.top:
            e = e @ w.T + b
        return e[:, 0]


def pad(im, b, n=224):
    h, w = im.shape[1:]
    x0, y0, x1, y1 = [round(v * q) for v, q in zip(b, (w, h, w, h))]
    v = im[None, :, y0 : max(y1, y0 + 8), x0 : max(x1, x0 + 8)]
    a = v.shape[3] / v.shape[2]
    W, H = (n, max(8, round(n / a))) if a > 1 else (max(8, round(n * a)), n)
    o = torch.full((1, 3, n, n), 0.45)
    o[:, :, (n - H) // 2 : (n - H) // 2 + H, (n - W) // 2 : (n - W) // 2 + W] = F.interpolate(v, size=(H, W), mode="bicubic", antialias=True, align_corners=False).clamp(0, 1)
    return o


def frames(a, rng):
    """The whole photo and frames of the shapes the app offers."""
    shapes = [a, 0.8, 1.0, 1.5 if a >= 1 else 2 / 3, 16 / 9 if a >= 1 else 9 / 16]
    out = [(0.0, 0.0, 1.0, 1.0)]
    while len(out) < FRAMES:
        r, k = shapes[rng.choice(5, p=[0.35, 0.2, 0.2, 0.15, 0.1])], rng.uniform(0.42, 1)
        w, h = min(r / a, 1) * k, min(a / r, 1) * k
        if w * h >= 0.16:
            x, y = rng.uniform(0, 1 - w), rng.uniform(0, 1 - h)
            out.append((x, y, x + w, y + h))
    return out


if __name__ == "__main__":
    photos, predictor, judge, out = sys.argv[1:5]
    taste, net = Taste(predictor), Judge()
    net.load_state_dict(torch.load(judge, weights_only=True))
    net.eval()
    rows = json.load(open(out)) if os.path.exists(out) else []
    seen = {r[0] for r in rows}
    with torch.inference_mode():
        for i, f in enumerate(sorted(glob.glob(f"{photos}/*.jpg"))):
            k = os.path.basename(f)
            if k in seen:
                continue
            im = Image.open(f).convert("RGB")
            x = torch.from_numpy(np.asarray(im).copy()).permute(2, 0, 1).float() / 255
            b = frames(im.width / im.height, np.random.default_rng(i))
            t = taste(torch.cat([pad(x, q) for q in b])).tolist()
            j = net(torch.cat([cut(x, q, 0, SIZE, SIZE) for q in b])).tolist()
            rows.append([k, [[round(v, 4) for v in q] for q in b], [round(v, 3) for v in t], [round(v, 3) for v in j]])
            if len(rows) % 100 == 0:
                json.dump(rows, open(out + ".part", "w"))
                os.replace(out + ".part", out)
                print(len(rows), flush=True)
    json.dump(rows, open(out, "w"))
