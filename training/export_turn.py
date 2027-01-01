"""Which way is up -> turn.gsu

python export_turn.py turn.pt OUT
"""

import sys

import onnx
import torch
from convert import convert
from turn import SIZE, Turn

src, out = sys.argv[1:3]
net = Turn()
net.load_state_dict(torch.load(src, weights_only=True))
net = torch.nn.Sequential(net, torch.nn.Softmax(1)).eval()
f = f"{out}/turn.onnx"
torch.onnx.export(net, (torch.rand(1, 3, SIZE, SIZE),), f, opset_version=18, dynamo=True, external_data=False, verbose=False)
convert(onnx.load(f), f"{out}/turn.gsu")
