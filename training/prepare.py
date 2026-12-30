"""Choose training photos from PD12M (public domain / CC0) and pack them as arrays.

Finished photos: exported from a raw developer or editor, or rated clearly professional by CLIP.
Snapshots: phone and compact camera files that no editor touched.
Shards 0-3 are never used here; they are the test set.
"""

import glob
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image

SRC, OUT = sys.argv[1:3]
SIZE = 192
EDIT = "Lightroom|Capture One|Camera Raw|RawTherapee|darktable|DxO|Luminar|Photoshop C"
PHONE = "SAMSUNG|APPLE|XIAOMI|HUAWEI|GOOGLE|LG|MOTOROLA|OPPO|VIVO|NOKIA|HTC|ONEPLUS|REALME|HMD|COOLPIX|CASIO|FE-|DMC-T|DSC-W|FINEPIX"


def load(f):
    return np.asarray(Image.open(f"{SRC}/{f}").convert("RGB").resize((SIZE, SIZE), Image.LANCZOS))


if __name__ == "__main__":
    R, A, Z = [], [], []
    for p in sorted(glob.glob(SRC + "/*.npz")):
        if int(p[-9:-4]) < 4:
            continue
        r = [json.loads(l) for l in open(p.replace(".npz", ".jsonl")) if l.strip()]
        d = np.load(p)
        R += r
        A.append(d["aes"])
        Z.append(d["z"])
    A, Z = np.concatenate(A), np.concatenate(Z)
    D = Z[:, 0] - Z[:, 1]
    natural = Z[:, 5] - Z[:, 2:5].max(1)
    edited = np.array([bool(re.search(EDIT, r["sw"])) for r in R])
    phone = np.array([bool(re.search(PHONE, (r["make"] + r["model"]).upper())) for r in R])
    ok = natural > -0.012
    score = (D - D.mean()) / D.std() + 0.45 * (A - A.mean()) / A.std() + 0.9 * edited - 0.8 * phone
    score[~ok] = -9
    top = np.argsort(-score)[: int(sys.argv[3]) if len(sys.argv) > 3 else 6500]
    bad = np.where(ok & phone & ~edited & (D < np.percentile(D, 70)))[0]
    rng = np.random.default_rng(0)
    rng.shuffle(top)
    bad = rng.permutation(bad)[:7000]
    print(len(R), "photos,", len(top), "finished,", edited[top].mean().round(2), "edited,", len(bad), "snapshots")
    with ProcessPoolExecutor(4) as ex:
        for name, ix in (("pro", top), ("snap", bad)):
            np.save(f"{OUT}/{name}.npy", np.stack(list(ex.map(load, [R[i]["f"] for i in ix], chunksize=64))))
    json.dump([R[i]["url"] for i in top], open(f"{OUT}/pro_urls.json", "w"))
