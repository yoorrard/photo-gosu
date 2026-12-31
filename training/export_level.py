"""Level reader -> level.gsu: "GLV1", then weights and biases of its layers as half floats

python export_level.py level.pt OUT
"""

import sys

import numpy as np
import torch

w = torch.load(sys.argv[1], weights_only=True)
with open(f"{sys.argv[2]}/level.gsu", "wb") as f:
    f.write(b"GLV1")
    for k in ("know.0", "know.3", "a", "b", "c", "d", "e"):
        for part in ("weight", "bias"):
            f.write(w[f"{k}.{part}"].numpy().astype("<f2").tobytes())
