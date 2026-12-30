"""Photo Gosu for Python. The same sandboxed engine as the web app, through wasmtime.

    pip install wasmtime
    python python/photo_gosu.py photo.jpg result.jpg --look film

    from photo_gosu import Gosu
    g = Gosu()
    facts = g.open(open("photo.jpg", "rb").read())
    jpeg = g.render({**g.auto, "look": 3}, format="jpeg")

The module gets no imports, so it cannot reach files, the network or the clock.
"""

import argparse
import struct
from pathlib import Path

from wasmtime import Config, Engine, Instance, Module, Store

CORE = Path(__file__).resolve().parent.parent / "web" / "core"
PARAMS = (
    "strength exposure contrast highlights shadows warmth tint saturation clarity sharpen denoise subject vignette blur "
    "focusX focusY look lookAmount grain angle cropX0 cropY0 cropX1 cropY1 upright"
).split()
NEUTRAL = {**dict.fromkeys(PARAMS, 0.0), "strength": 1.0, "focusX": -1.0, "focusY": -1.0, "cropX1": 1.0, "cropY1": 1.0}
LOOKS = "signature natural airy film cinema golden vivid silver noir".split()
FACTS = "width height noise softness tilt tiltTrust subjectTrust focusX focusY clipped mono deep lean leanTrust".split()
FORMATS = {"rgba": 0, "jpeg": 1, "png": 2, "png16": 3, "original": 4}
ERRORS = {1: "unsupported", 2: "too-large", 3: "corrupt", 4: "color", 5: "encode", 6: "empty"}


class GosuError(ValueError):
    pass


class Gosu:
    def __init__(self, core=CORE, lens=False):
        config = Config()
        config.wasm_simd = True
        engine = Engine(config)
        self._s = Store(engine)
        self._x = Instance(self._s, Module.from_file(engine, str(Path(core) / "gosu.wasm")), []).exports(self._s)
        self._m = self._x["memory"]
        self.facts = self.auto = None
        parts = [(0, "tone.gsu", 0), (1, "basis.bin", 0), (2, "subject.gsu", 0), (4, "frame.gsu", 0)] + ([(3, "depth.gsu", 294)] if lens else [])
        for kind, name, size in parts:
            if self._send((Path(core) / name).read_bytes(), lambda p, n: self._call("g_model", kind, p, n, size, size)):
                raise GosuError("model")

    def _call(self, name, *args):
        return self._x[name](self._s, *args)

    def _send(self, data, use):
        p = self._call("g_alloc", len(data))
        try:
            self._m.write(self._s, data, p)
            return use(p, len(data))
        finally:
            self._call("g_free", p, len(data))

    def _check(self, code):
        if code:
            raise GosuError(ERRORS.get(code, "unknown"))

    def open(self, data, turn=1):
        """JPEG, PNG, WebP or HEIC bytes. Returns what was measured; suggestions are in `auto`."""
        self._check(self._send(bytes(data), lambda p, n: self._call("g_open", p, n, turn)))
        n = len(FACTS) + len(PARAMS)
        at = self._call("g_info")
        v = struct.unpack(f"<{n}f", self._m.read(self._s, at, at + 4 * n))
        self.facts = dict(zip(FACTS, v))
        self.auto = dict(zip(PARAMS, v[len(FACTS) :]))
        return self.facts

    def depth(self):
        """Prepare background blur. Needs Gosu(lens=True)."""
        return self._call("g_depth") == 0

    def render(self, params=None, edge=0, format="jpeg", quality=95):
        """File bytes, or RGBA pixels for 'rgba' and 'original'. The size is in `size` afterwards."""
        full = {**NEUTRAL, **(params or {})}
        data = struct.pack(f"<{len(PARAMS)}f", *(full[k] for k in PARAMS))
        self._check(self._send(data, lambda p, _: self._call("g_render", p, len(PARAMS), edge, FORMATS[format], quality)))
        self.size = self._call("g_out_w"), self._call("g_out_h")
        at = self._call("g_out")
        return bytes(self._m.read(self._s, at, at + self._call("g_out_len")))

    def compose(self, params=None, ratio=0.0):
        """Suggested crop, ready to merge into the settings. ratio is width / height, 0 keeps the photo's shape."""
        full = {**NEUTRAL, **(params or {})}
        data = struct.pack(f"<{len(PARAMS)}f", *(full[k] for k in PARAMS))
        at = self._send(data, lambda p, _: self._call("g_compose", p, len(PARAMS), ratio))
        if not at:
            raise GosuError("empty")
        return dict(zip(("cropX0", "cropY0", "cropX1", "cropY1"), struct.unpack("<4f", self._m.read(self._s, at, at + 16))))

    def close(self):
        self._call("g_close")
        self.facts = self.auto = None


def main():
    a = argparse.ArgumentParser(description="Develop one photo on this computer.")
    a.add_argument("photo")
    a.add_argument("result", help=".jpg or .png, must not exist yet")
    a.add_argument("--look", choices=LOOKS)
    a.add_argument("--size", type=int, default=0)
    z = a.parse_args()
    g = Gosu()
    g.open(Path(z.photo).read_bytes())
    p = dict(g.auto)
    if z.look:
        p["look"] = LOOKS.index(z.look)
    data = g.render(p, z.size, "png" if z.result.lower().endswith(".png") else "jpeg")
    with open(z.result, "xb") as f:
        f.write(data)
    print(z.result, "%dx%d" % g.size)


if __name__ == "__main__":
    main()
