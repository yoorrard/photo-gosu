"""Trained darkroom -> tone.gsu (network) + basis.bin (colour tables), then a parity check input.

    python export.py tone.pt OUT
"""

import sys

import numpy as np
import onnx
import torch
import torch.nn.functional as F
from convert import convert
from model import SIZE, Darkroom, stats

src, out = sys.argv[1:3]
net = Darkroom()
net.load_state_dict(torch.load(src, weights_only=True))
net.eval()


class Settings(torch.nn.Module):
    """Darkroom.settings with the photo statistics computed by the caller."""

    def __init__(self, n):
        super().__init__()
        self.n = n

    def forward(self, x, s):
        n = self.n
        f3, f4 = n.enc(x)
        z = n.fc(torch.cat([f4.mean((2, 3)), s], 1))
        up = F.interpolate(n.red(f4), size=f3.shape[2:], mode="bilinear", align_corners=False)
        m = F.interpolate(n.mix(z)[:, :, None, None], size=f3.shape[2:], mode="bilinear", align_corners=False)
        return n.head(z), n.loc(torch.cat([f3, up, m], 1))


x = torch.rand(1, 3, SIZE, SIZE, generator=torch.Generator().manual_seed(0))
with torch.no_grad():
    a = net.settings(x)
    b = Settings(net)((x - 0.45) / 0.25, stats(x))
assert max((p - q).abs().max().item() for p, q in zip(a, b)) < 1e-4
f = f"{out}/tone.onnx"
torch.onnx.export(Settings(net).eval(), ((x - 0.45) / 0.25, stats(x)), f, input_names=["x", "s"], output_names=["h", "loc"], opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/tone.gsu")
basis = net.basis.detach().numpy()  # [k][c][b][g][r]
top = np.abs(basis).max((1, 2, 3, 4), keepdims=True)
print("largest table step", top.max())
assert top.max() < 1
(basis * 32767).round().astype("<i2").tofile(f"{out}/basis.bin")
