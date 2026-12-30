"""Framing judge -> frame.gsu

python export_compose.py compose.pt OUT
"""

import sys

import onnx
import torch
from compose import SIZE, Judge
from convert import convert

src, out = sys.argv[1:3]
net = Judge()
net.load_state_dict(torch.load(src, weights_only=True))
net.eval()


class Raw(torch.nn.Module):
    """Takes pixels that are already normalised."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def forward(self, x):
        f = self.n.enc(x)[1]
        return self.n.fc(torch.nn.functional.hardswish(self.n.red(f)).flatten(1))


f = f"{out}/frame.onnx"
torch.onnx.export(Raw(net).eval(), (torch.rand(1, 3, SIZE, SIZE),), f, opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/frame.gsu")
