"""Find the best photos in PD12M (public domain / CC0) and keep small copies for training.

Scores the published CLIP embeddings, so only the chosen photos are downloaded.

    python collect.py META CLIP AESTHETIC OUT 13000

META       folder with the embeddings (pd12m.NN.npy) and metadata (pd12m.NNN.parquet) of PD12M
CLIP       openai/clip-vit-large-patch14
AESTHETIC  sac+logos+ava1-l14-linearMSE.pth from christophschuhmann/improved-aesthetic-predictor
"""

import glob
import io
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageOps

SIZE = 256
FINE = ["a stunning award-winning professional photograph with beautiful light and careful composition", "an outstanding travel or nature photograph by a master photographer"]
POOR = ["an amateur snapshot taken with a cheap phone, dull and badly lit", "a careless photo with a cluttered background"]
OTHER = ["a scanned document, map, book page or printed text", "a photograph of a painting, drawing, engraving or artwork", "a museum specimen or product on a plain background", "an old black and white archival photograph"]
SCENE = ["a natural colour photo of a scene, people, animals, food or landscape"]
KIND = ["a portrait of a person", "a landscape with sky", "food on a table", "a city street or building", "a flower or plant", "an animal", "a night scene", "an indoor room"]


def rank(meta, clip, aesthetic):
    import pyarrow as pa
    import pyarrow.parquet as pq
    import torch
    from transformers import CLIPModel, CLIPTokenizerFast

    unit = torch.nn.functional.normalize
    with torch.no_grad():
        t = CLIPTokenizerFast.from_pretrained(clip)(FINE + POOR + OTHER + SCENE + KIND, padding=True, return_tensors="pt")
        t = unit(CLIPModel.from_pretrained(clip).eval().get_text_features(**t), dim=-1)
        w = torch.load(aesthetic, weights_only=True, map_location="cpu")
        head = [(w[f"layers.{i}.weight"], w[f"layers.{i}.bias"]) for i in (0, 2, 4, 6, 7)]
        rows = []
        for p in sorted(glob.glob(f"{meta}/pd12m.??.npy")):
            k = int(re.search(r"\.(\d+)\.npy", p)[1])
            m = pa.concat_tables([pq.read_table(f"{meta}/pd12m.{k * 10 + i:03d}.parquet", columns=["url", "width", "height", "source", "license"]) for i in range(10)])
            e, z, a = np.load(p, mmap_mode="r"), [], []
            for i in range(0, len(e), 50000):
                x = unit(torch.from_numpy(np.array(e[i : i + 50000], dtype="f4")), dim=1)
                z.append((x @ t.T).numpy())
                for v, b in head:
                    x = x @ v.T + b
                a.append(x[:, 0].numpy())
            z, a = np.concatenate(z), np.concatenate(a)
            w_, h_ = m["width"].to_numpy(), m["height"].to_numpy()
            ok = (z[:, 8] > z[:, 4:8].max(1)) & (np.minimum(w_, h_) >= 900) & (np.maximum(w_, h_) < 2 * np.minimum(w_, h_))
            s = (z[:, :2].mean(1) - z[:, 2:4].mean(1)) / 0.018 + (a - 4.82) / 0.55
            s[~ok] = -99
            u, src, lic = (m[c].to_pylist() for c in ("url", "source", "license"))
            rows += [(float(s[i]), u[i], src[i], lic[i] or "", int(z[i, 9:].argmax())) for i in np.argsort(-s)[:9000]]
    return sorted(rows, reverse=True)


def choose(rows, n):
    """Best first, but no collection or subject may take over."""
    out, by_src, by_kind = [], {}, {}
    for r in rows:
        _, _, src, lic, kind = r
        if "publicdomain" not in lic or by_kind.get(kind, 0) >= 0.30 * n or (src == "iNaturalist" and by_src.get(src, 0) >= 0.18 * n):
            continue
        by_src[src] = by_src.get(src, 0) + 1
        by_kind[kind] = by_kind.get(kind, 0) + 1
        out.append(r)
        if len(out) == n:
            break
    return out


def fetch(rows):
    import urllib3

    web = urllib3.PoolManager(maxsize=8)

    def one(r):
        try:
            b = web.request("GET", r[1], timeout=40, retries=2)
            im = Image.open(io.BytesIO(b.data))
            im.draft("RGB", (640, 640))
            im = ImageOps.exif_transpose(im.convert("RGB"))
            colour = np.ptp(np.asarray(im.resize((64, 64)), float), axis=2).mean()
            return (r[1], np.asarray(im.resize((SIZE, SIZE), Image.LANCZOS))) if b.status == 200 and colour >= 8 else None
        except Exception:
            return None

    with ThreadPoolExecutor(8) as ex:
        return [x for x in ex.map(one, rows) if x]


if __name__ == "__main__":
    meta, clip, aesthetic, out, n = sys.argv[1:6]
    rows = choose(rank(meta, clip, aesthetic), int(n))
    with ProcessPoolExecutor(3) as ex:
        got = [x for part in ex.map(fetch, [rows[i : i + 64] for i in range(0, len(rows), 64)]) for x in part]
    np.save(f"{out}/best.npy", np.stack([a for _, a in got]))
    json.dump([u for u, _ in got], open(f"{out}/best_urls.json", "w"))
    print(len(got), "photos")
