"""Level reader -> level.gsu

python export_level.py level.pt OUT
"""

import sys

import onnx
import torch
from convert import convert
from level import SIZE, Level

src, out = sys.argv[1:3]
net = Level()
net.load_state_dict(torch.load(src, weights_only=True))
net.eval()


class Raw(torch.nn.Module):
    """Takes pixels that are already normalised."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def forward(self, x):
        n, act = self.n, torch.nn.functional.hardswish
        c, d = n.enc(x)
        return n.fc(torch.cat([act(n.a(c)).mean((2, 3)), act(n.b(d)).mean((2, 3))], 1))


f = f"{out}/level.onnx"
torch.onnx.export(Raw(net).eval(), (torch.rand(1, 3, SIZE, SIZE),), f, opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/level.gsu")
