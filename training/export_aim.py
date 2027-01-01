"""Reader of the finished state -> aim.gsu

python export_aim.py aim.pt OUT
"""

import sys

import onnx
import torch
from aim import BINS, OUT, SIZE, Aim
from convert import convert

src, out = sys.argv[1:3]
net = Aim()
net.load_state_dict(torch.load(src, weights_only=True))
net.eval()


class Raw(torch.nn.Module):
    """Takes normalised pixels and the facts, returns how far the photo is from finished."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def forward(self, x, facts):
        return self.n.head(self.n.enc(x)[0], facts)


f = f"{out}/aim.onnx"
torch.onnx.export(Raw(net).eval(), (torch.rand(1, 3, SIZE, SIZE), torch.rand(1, BINS + OUT)), f, opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/aim.gsu")
