"""ONNX -> GSU1, the container read by core/src/nn.rs. Static shapes only.

    python convert.py in.onnx out.gsu [--int8] [--shape name=1,3,320,320] [--outputs a,b]
"""

import argparse
import struct

import numpy as np
import onnx
from onnx import numpy_helper, shape_inference

SINGLE = {"Relu": 20, "HardSwish": 21, "HardSigmoid": 22, "Sigmoid": 23, "Gelu": 24, "Tanh": 26, "Softmax": 27}


def attrs(n):
    return {a.name: onnx.helper.get_attribute_value(a) for a in n.attribute}


class Writer:
    def __init__(self, model, int8=False):
        self.g = model.graph
        self.int8 = int8
        self.const = {i.name: numpy_helper.to_array(i) for i in self.g.initializer}
        self.shape = {}
        for v in list(self.g.value_info) + list(self.g.input) + list(self.g.output):
            self.shape[v.name] = [d.dim_value for d in v.type.tensor_type.shape.dim]
        for k, v in self.const.items():
            self.shape[k] = list(v.shape)
        self.ids, self.used, self.nodes, self.alias = {}, {}, [], {}

    def id(self, name):
        name = self.alias.get(name, name)
        if name not in self.ids:
            self.ids[name] = len(self.ids)
        if name in self.const:
            self.used[name] = self.const[name]
        return self.ids[name]

    def emit(self, op, ins, out, attr=(), fattr=()):
        self.nodes.append((op, [self.id(i) for i in ins], self.id(out), list(attr), list(fattr)))

    def new(self, name, value):
        self.const[name] = np.asarray(value, np.float32)
        self.shape[name] = list(self.const[name].shape)
        return name

    def convert(self):
        for n in self.g.node:
            a, i, o, t = attrs(n), list(n.input), n.output[0], n.op_type
            sh = lambda k: self.shape[i[k]]
            if t == "Conv":
                w = sh(1)
                pads = a.get("pads", [0] * 4)
                assert len(set(pads)) == 1 and len(set(a.get("strides", [1, 1]))) == 1, (n.name, pads)
                assert w[2] == w[3]
                self.emit(1, i, o, [a.get("strides", [1])[0], pads[0], a.get("dilations", [1])[0], a.get("group", 1)])
            elif t == "ConvTranspose":
                w = sh(1)
                assert a["strides"][0] == w[2] and set(a.get("pads", [0])) == {0} and a.get("group", 1) == 1
                self.emit(11, i, o, [w[2]])
            elif t in ("Add", "Mul", "Sub", "Div"):
                c = [k for k in (0, 1) if i[k] in self.const]
                if t == "Div" and c == [1]:
                    i[1] = self.new(i[1] + "_inv", 1 / self.const[i[1]])
                    t = "Mul"
                if t == "Sub" and c == [1]:
                    i[1] = self.new(i[1] + "_neg", -self.const[i[1]])
                    t = "Add"
                assert t in ("Add", "Mul"), (t, n.name)
                if c == [0]:
                    i = i[::-1]
                if i[1] in self.const and self.const[i[1]].size == 1:
                    v = float(self.const[i[1]].reshape(-1)[0])
                    self.emit(28, i[:1], o, (), [1, v] if t == "Add" else [v, 0])
                else:
                    self.emit(2 if t == "Add" else 3, i, o)
            elif t == "Concat":
                r = len(self.shape[o])
                self.emit(4, i, o, [a["axis"] % r])
            elif t == "MaxPool":
                self.emit(5, i, o, [a["kernel_shape"][0], a["strides"][0], a.get("ceil_mode", 0)])
            elif t == "GlobalAveragePool" or t == "ReduceMean":
                out = self.shape[o]
                if len(out) == 4:
                    self.emit(6, i[:1], o)
                else:
                    self.emit(6, i[:1], o + "_4d")
                    self.emit(25, [o + "_4d"], o, out)
            elif t == "Resize":
                out = self.shape[o]
                mode = a.get("coordinate_transformation_mode", b"half_pixel").decode()
                assert a.get("mode", b"linear") == b"linear", a
                self.emit(7, i[:1], o, [out[2], out[3], int(mode == "align_corners")])
            elif t in ("MatMul", "Gemm"):
                if t == "Gemm":
                    w = self.const[i[1]]
                    w = w.T if a.get("transB", 0) else w
                    m = self.new(i[1] + "_m", w)
                    self.emit(8, [i[0], m], o + "_mm")
                    self.emit(2, [o + "_mm", i[2]], o)
                else:
                    self.emit(8, i, o)
            elif t == "Transpose":
                self.emit(9, i, o, a["perm"])
            elif t == "LayerNormalization":
                self.emit(10, i, o, (), [a.get("epsilon", 1e-5)])
            elif t == "Slice":
                s, e, ax = (self.const[x].reshape(-1) for x in i[1:4])
                assert len(ax) == 1 and (len(i) < 5 or int(self.const[i[4]][0]) == 1)
                ax = int(ax[0]) % len(sh(0))
                d = sh(0)[ax]
                s, e = int(s[0]), int(min(e[0], d))
                self.emit(12, i[:1], o, [ax, s % d if s < 0 else s, e % d if e < 0 else e])
            elif t == "Gather":
                k = int(self.const[i[1]].reshape(-1)[0])
                ax = a.get("axis", 0) % len(sh(0))
                k %= sh(0)[ax]
                self.emit(12, i[:1], o + "_s", [ax, k, k + 1])
                self.emit(25, [o + "_s"], o, self.shape[o])
            elif t == "Split":
                p = 0
                ax = a.get("axis", 0) % len(sh(0))
                for q in n.output:
                    d = self.shape[q][ax]
                    self.emit(12, i[:1], q, [ax, p, p + d])
                    p += d
            elif t in ("Reshape", "Flatten", "Squeeze", "Unsqueeze"):
                self.emit(25, i[:1], o, self.shape[o])
            elif t == "Identity":
                self.alias[o] = self.alias.get(i[0], i[0])
            elif t in SINGLE:
                if t == "HardSigmoid":
                    assert abs(a.get("alpha", 0.2) - 1 / 6) < 1e-4, a
                if t == "Gelu":
                    assert a.get("approximate", b"none") == b"none"
                self.emit(SINGLE[t], i[:1], o)
            else:
                raise NotImplementedError(t)

    def pack(self, outputs):
        ins = [self.id(v.name) for v in self.g.input if v.name not in self.const]
        outs = [self.id(o) for o in outputs]
        u32 = lambda v: struct.pack("<I", v & 0xFFFFFFFF)
        lst = lambda v: u32(len(v)) + b"".join(u32(int(x)) for x in v)
        b = b"GSU1" + u32(len(self.ids)) + lst(ins) + lst(outs) + u32(len(self.used))
        for k, v in self.used.items():
            v = np.asarray(v, np.float32)
            b += u32(self.ids[k]) + lst(v.shape)
            if self.int8 and v.ndim >= 2 and v.size > 2048:
                m = v.reshape(v.shape[0], -1)
                s = np.maximum(np.abs(m).max(1), 1e-8) / 127
                b += b"\x02" + s.astype("<f4").tobytes() + np.rint(m / s[:, None]).astype("i1").tobytes()
            elif v.size > 64:
                b += b"\x01" + v.astype("<f2").tobytes()
            else:
                b += b"\x00" + v.astype("<f4").tobytes()
        b += u32(len(self.nodes))
        for op, i, o, a, f in self.nodes:
            b += bytes([op]) + lst(i) + u32(o) + lst(a) + lst(struct.unpack("<%dI" % len(f), struct.pack("<%df" % len(f), *f)))
        return b


def convert(model, out, int8=False, shapes=None, outputs=None):
    import onnxslim

    if shapes:
        model = onnxslim.slim(model, model_check=False, input_shapes=[f"{k}:{','.join(map(str, v))}" for k, v in shapes.items()])
    else:
        model = onnxslim.slim(model, model_check=False)
    model = shape_inference.infer_shapes(model, data_prop=True)
    # keep only what the requested outputs need
    need, keep = set(outputs or [o.name for o in model.graph.output]), []
    for n in reversed(model.graph.node):
        if need & set(n.output):
            need |= set(n.input)
            keep.append(n)
    del model.graph.node[:]
    model.graph.node.extend(reversed(keep))
    w = Writer(model, int8)
    w.convert()
    data = w.pack(outputs or [o.name for o in model.graph.output])
    open(out, "wb").write(data)
    print(out, len(data), "bytes", len(w.nodes), "nodes")
    return model


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--int8", action="store_true")
    ap.add_argument("--shape", action="append", default=[])
    ap.add_argument("--outputs")
    z = ap.parse_args()
    shapes = {s.split("=")[0]: [int(x) for x in s.split("=")[1].split(",")] for s in z.shape}
    convert(onnx.load(z.src), z.dst, z.int8, shapes, z.outputs.split(",") if z.outputs else None)
