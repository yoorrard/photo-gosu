"""Finder of lens glare -> glare.gsu

python export_glare.py glare.pt OUT
"""

import sys

import onnx
import torch
from convert import convert
from glare import SIZE, Glare

src, out = sys.argv[1:3]
net = Glare()
net.load_state_dict(torch.load(src, weights_only=True))
f = f"{out}/glare.onnx"
torch.onnx.export(net.eval(), (torch.rand(1, 3, SIZE, SIZE),), f, opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/glare.gsu")
