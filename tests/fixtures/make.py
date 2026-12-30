"""Synthetic pictures for tests/core.test.mjs. No real photo is used.

    pip install pillow pillow-heif numpy opencv-python-headless
    python tests/fixtures/make.py
"""

import io
import struct
from pathlib import Path

import cv2
import numpy as np
import pillow_heif
from PIL import Image

HERE = Path(__file__).resolve().parent
pillow_heif.register_heif_opener()
W, H = 96, 64
y, x = np.mgrid[0:H, 0:W].astype(np.float32)
a = np.stack([x / W * 0.8 + 0.1, y / H * 0.6 + 0.2, 0.5 - 0.3 * x / W], -1)
a[8:24, 8:32] = (0.9, 0.2, 0.15)  # red block marks the top left corner
im = Image.fromarray((a * 255 + 0.5).astype(np.uint8))


def exif(o):
    # orientation, a camera name and a GPS block that must never survive
    make = b"SecretCam\0"
    n = 3
    data = 8 + 2 + n * 12 + 4
    ifd = struct.pack("<HHII", 0x010F, 2, len(make), data) + struct.pack("<HHIHH", 0x0112, 3, 1, o, 0) + struct.pack("<HHII", 0x8825, 4, 1, data + len(make))
    gps = struct.pack("<H", 1) + struct.pack("<HHI4s", 1, 2, 2, b"N\0\0\0") + struct.pack("<I", 0)
    return b"Exif\0\0II*\0" + struct.pack("<I", 8) + struct.pack("<H", n) + ifd + struct.pack("<I", 0) + make + gps


def p3():
    s = lambda v: struct.pack(">i", round(v * 65536))
    xyz = lambda *v: b"XYZ \0\0\0\0" + b"".join(map(s, v))
    para = b"para\0\0\0\0\0\3\0\0" + b"".join(map(s, (2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045)))
    tags = {
        b"rXYZ": xyz(0.51512, 0.24120, -0.00105), b"gXYZ": xyz(0.29198, 0.69225, 0.04189), b"bXYZ": xyz(0.15710, 0.06657, 0.78407),
        b"wtpt": xyz(0.96420, 1, 0.82491), b"rTRC": para, b"gTRC": para, b"bTRC": para,
        b"cprt": b"text\0\0\0\0CC0\0", b"desc": b"desc\0\0\0\0\0\0\0\3P3\0" + b"\0" * 79,
    }
    body, table, at = b"", b"", 128 + 4 + 12 * len(tags)
    for k, v in tags.items():
        v += b"\0" * (-len(v) % 4)
        table += k + struct.pack(">II", at + len(body), len(v))
        body += v
    head = struct.pack(">I4sI4s4s4s", at + len(body), b"\0" * 4, 0x02400000, b"mntr", b"RGB ", b"XYZ ") + b"\0" * 12 + b"acsp" + b"\0" * 28 + b"".join(map(s, (0.9642, 1, 0.82491))) + b"\0" * 48
    return head + struct.pack(">I", len(tags)) + table + body


for o in range(1, 9):
    # store the picture so that applying orientation `o` brings the red block back to the top left
    back = {2: Image.FLIP_LEFT_RIGHT, 3: Image.ROTATE_180, 4: Image.FLIP_TOP_BOTTOM, 5: Image.TRANSPOSE, 6: Image.ROTATE_90, 7: Image.TRANSVERSE, 8: Image.ROTATE_270}
    q = im.transpose(back[o]) if o > 1 else im
    q.save(HERE / f"turn{o}.jpg", quality=92, exif=exif(o))
im.save(HERE / "progressive.jpg", quality=92, progressive=True)
im.convert("L").save(HERE / "gray.jpg", quality=92)
im.convert("CMYK").save(HERE / "cmyk.jpg", quality=95)
im.save(HERE / "plain.webp", lossless=True)
im.save(HERE / "plain.heic", quality=95)
im.save(HERE / "plain.png")
im.quantize(64).save(HERE / "palette.png")
rgba = np.dstack([np.asarray(im), np.full((H, W), 255, np.uint8)])
rgba[-20:, -20:, 3] = 0
Image.fromarray(rgba).save(HERE / "alpha.png")
cv2.imwrite(str(HERE / "deep.png"), (a[..., ::-1] * 65535 + 0.5).astype(np.uint16))
im.save(HERE / "p3.png", icc_profile=p3())
