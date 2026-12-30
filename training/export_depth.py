"""Depth-Anything-V2-Small (Apache-2.0) -> one shared int8 weight file with three static graphs."""

import sys

import onnx
import torch
from convert import convert
from transformers import DepthAnythingForDepthEstimation

src, out = sys.argv[1:3]
SHAPES = {"wide": (252, 336), "square": (294, 294), "tall": (336, 252)}
m = DepthAnythingForDepthEstimation.from_pretrained(src, attn_implementation="eager").eval()


class Net(torch.nn.Module):
    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, x):
        return self.m(x).predicted_depth[:, None]


for name, (h, w) in SHAPES.items():
    if len(sys.argv) > 3 and name not in sys.argv[3:]:
        continue
    x = torch.randn(1, 3, h, w)
    f = f"{out}/depth-{name}.onnx"
    torch.onnx.export(Net(m), (x,), f, opset_version=20, dynamo=True, external_data=False, verbose=False)
    convert(onnx.load(f), f"{out}/depth-{name}.gsu", int8=True)
