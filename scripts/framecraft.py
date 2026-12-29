"""Framecraft • local, non-generative photographic finishing in display-referred sRGB."""

import io
import hashlib
import stat
import tempfile
import os
import secrets
import struct
import zlib
from dataclasses import dataclass
from dataclasses import replace as replace
from pathlib import Path

import cv2 as cv
import finish
import numpy as np
import optics
from PIL import Image, ImageCms, ImageOps
from privacy import local_path

VERSION = "2.1.0"
RAW = set(
    [
        ".arw",
        ".cr2",
        ".cr3",
        ".dng",
        ".nef",
        ".nrw",
        ".raf",
        ".orf",
        ".rw2",
        ".pef",
        ".srw",
        ".3fr",
        ".iiq",
    ]
)
TYPES = RAW | set(
    [
        ".jpg",
        ".jpeg",
        ".png",
        ".tif",
        ".tiff",
        ".webp",
        ".heic",
        ".heif",
        ".avif",
        ".bmp",
    ]
)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
# basis: contrast, lift, shoulder, local detail, chroma, cool-shadow, warm-light, toe
LOOKS = {
    "clean": (0.045, 0.013, 0.008, 0.12, 0.03, 0, 0, 0),
    "street": (0.145, -0.010, 0.014, 0.21, 0.09, 0.009, 0.010, 0),
    "window": (0.035, 0.005, 0.024, 0.07, -0.05, 0.017, 0.020, 0.010),
    "meadow": (0.083, 0.005, 0.018, 0.13, 0.04, 0.006, 0.018, 0.004),
    "air": (-0.04, 0.040, 0.009, 0.04, -0.09, 0.004, 0.009, 0.024),
    "night": (0.075, 0.010, 0.028, 0.10, 0.04, 0.009, 0.003, 0),
    "portrait": (0.028, 0.024, 0.023, 0.06, 0.01, 0.003, 0.006, 0.003),
    "silver": (0.160, 0.000, 0.017, 0.17, -1, 0, 0, 0.003),
    "ink": (0.30, -0.022, 0.012, 0.055, -1, 0, 0, 0.009),
    "dusk": (0.11, -0.014, 0.018, 0.035, -0.17, 0.036, 0.033, 0.012),
    "ember": (0.0, 0, 0, 0.26, 0, 0, 0, 0),
    "graphite": (0.0, 0, 0, 0.14, 0, 0, 0, 0),
    "neon": (0.0, 0, 0, 0.25, 0, 0, 0, 0),
    "mist": (-0.115, 0.048, 0.025, 0.01, -0.35, 0.010, 0.014, 0.040),
}
ART = ("ink", "dusk", "mist")
LABELS = dict(
    zip(
        ["auto", *LOOKS],
        [
            "자동 추천",
            "내추럴",
            "거리의 대비",
            "창 너머",
            "햇살과 녹음",
            "밝은 여백",
            "도시의 밤",
            "인물",
            "은염 흑백",
            "먹빛 흑백",
            "푸른 잔광",
            "촛빛 정물",
            "인물 흑백",
            "심야 네온",
            "엷은 안개",
        ],
    )
)


PRINTS = ("ember", "graphite", "neon")
LABELS["print"] = "작품 자동 선택"


def resolve(style, info):
    if style == "auto":
        return info["style"]
    if style != "print":
        return style
    if any(info["confirmed_faces"]):
        return "graphite"
    if info["style"] == "night" or info["lightness"][3] < 0.345:
        return "neon"
    if info["chroma90"] > 0.085 and info["lightness"][3] < 0.74:
        return "ember"
    return "street"


@dataclass
class Settings:
    style: str = "auto"
    strength: float = 0.82
    ev: float = 0
    warmth: float = 0
    detail: float = 1
    saturation: float = 1
    grain: float = 0
    faces: bool = False
    spots: tuple = ()  # normalized x,y, radius (fraction of short edge), exposure
    match: float = 0.45
    local_only: bool = False
    crop: str = "full"
    scale: float = 1
    glare: float = 0.85
    editorial: bool = False
    frame: tuple = ()  # optional explicit left, top, right, bottom in source fractions

    gradients: tuple = ()  # full exposure at start, smooth fade to zero at end
    adaptive: bool = False
    angle: float = 0
    relief: float = 0
    clarity: float = 0
    contrast: float = 0
    vignette: float = 0
    anchor: tuple = (0.5, 0.5)
    bands: tuple = ()  # original hue, half width, rotation, chroma multiplier, lightness shift
    radial: float = 0
    perspective: tuple = (0.0, 0.0)
    rolloff: bool = False
    shadow_guard: float = 0
    spatial: bool = False

    def validate(self):
        if not 0 <= self.shadow_guard <= 1:
            raise ValueError("Shadow guard must be between zero and one")
        if self.crop not in optics.RATIOS or self.scale not in (1, 1.5, 2):
            raise ValueError("Invalid crop or scale")
        if self.local_only and (self.crop != "full" or self.scale != 1):
            raise ValueError("선택 영역만 보정할 때는 원본 크기와 구도를 유지하세요.")
        if self.style not in LABELS:
            raise ValueError("Unknown style")

        def check(x, lo, hi):
            if not lo <= x <= hi:
                raise ValueError(f"{x} outside [{lo}, {hi}]")

        check(self.radial, -0.1, 0.1)
        p, q = self.perspective
        check(p, -0.09, 0.09)
        check(q, -0.09, 0.09)
        if (self.radial or p or q) and (
            self.frame or self.angle or self.crop != "full" or self.local_only
        ):
            raise ValueError(
                "Use lens/perspective controls independently of other framing options"
            )
        if self.angle and (self.frame or self.crop != "full" or self.local_only):
            raise ValueError("Leveling requires an uncropped, global edit")
        check(self.angle, -5, 5)
        check(self.relief, -0.15, 0.15)
        check(self.clarity, -1, 1)
        check(self.contrast, -0.4, 0.4)
        check(self.vignette, -1, 1)
        cx, cy = self.anchor
        check(cx, 0, 1)
        check(cy, 0, 1)
        for center, width, rotation, gain, shift in self.bands:
            check(center, 0, 360)
            check(width, 5, 180)
            check(rotation, -45, 45)
            check(gain, 0, 2)
            check(shift, -0.15, 0.15)
        for x0, y0, x1, y1, ev in self.gradients:
            if self.local_only or (x0 == x1 and y0 == y1):
                raise ValueError("Use distinct endpoints in global mode")
            for v in (x0, y0, x1, y1):
                check(v, 0, 1)
            check(ev, -3, 3)
        if self.frame:
            if self.crop != "full" or self.local_only:
                raise ValueError("Explicit framing requires full crop and global mode")
            x, y, u, v = self.frame
            if not (0 <= x < u <= 1 and 0 <= y < v <= 1):
                raise ValueError("Invalid frame rectangle")
        for x in (self.strength, self.grain, self.match):
            check(x, 0, 1)
        check(self.ev, -2, 2)
        check(self.warmth, -1, 1)
        check(self.detail, 0, 2)
        check(self.glare, 0, 1)
        check(self.saturation, 0, 2)
        for x, y, r, e in self.spots:
            check(x, 0, 1)
            check(y, 0, 1)
            check(r, 0.01, 1.5)
            check(e, -2, 2)


def sat(x):
    return np.clip(x, 0, 1)


def gate(x, lo, hi):
    u = sat((x - lo) / (hi - lo))
    return u * u * (3 - 2 * u)


def linear(rgb):
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def encode(rgb):
    rgb = sat(rgb)
    return np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)


def u8(x):
    return np.rint(sat(x) * 255).astype("uint8")


def small(x, edge=900):
    f = edge / max(x.shape[:2])
    if f >= 1:
        return x
    h, w = x.shape[:2]
    return cv.resize(
        x, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv.INTER_AREA
    )


def read(path):
    image, notes, _ = read_verified(path)
    return image, notes


def read_verified(path, expected=None):
    """Use the same bounded bytes for validation, preview and both decoders."""
    path = local_path(path)
    ext = path.suffix.lower()
    if ext not in TYPES:
        raise ValueError("지원하지 않는 형식입니다.")
    initial = path.stat()
    limit = 400_000_000
    if not stat.S_ISREG(initial.st_mode) or not 0 < initial.st_size <= limit:
        raise ValueError("지원하지 않는 형식 또는 400MB 초과 파일입니다.")
    with path.open("rb") as stream:
        current = os.fstat(stream.fileno())
        if not os.path.samestat(initial, current) or current.st_size != initial.st_size:
            raise ValueError("입력 파일이 변경되었습니다.")
        payload = stream.read(initial.st_size + 1)
        end = os.fstat(stream.fileno())
    if len(payload) != initial.st_size or end.st_mtime_ns != initial.st_mtime_ns:
        raise ValueError("읽는 동안 입력 파일이 변경되었습니다.")
    signature = hashlib.sha256(payload).digest()
    if expected is not None and signature != expected:
        raise ValueError("원본 파일이 변경되었습니다. 다시 열어 확인하세요.")
    image, notes = _decode(payload, ext)
    return image, notes, signature


def _decode(payload, ext):
    notes = []
    if ext in RAW:
        import rawpy

        with io.BytesIO(payload) as fh, rawpy.imread(fh) as raw:
            if (
                raw.sizes.width * raw.sizes.height > 64_000_000
                or max(raw.sizes.width, raw.sizes.height) > 32000
            ):
                raise ValueError("64MP 초과")
            a = raw.postprocess(
                use_camera_wb=True,
                output_color=rawpy.ColorSpace.sRGB,
                gamma=(1, 1),
                output_bps=16,
                no_auto_bright=True,
                highlight_mode=rawpy.HighlightMode.Blend,
            )
        # Decode into display space once, using a robust white level.
        top = np.percentile(a[::5, ::5].max(2), 99.85) / 65535
        gain = min(3.5, 0.96 / max(top, 0.001)) if top > 0.08 else 1
        notes.append(f"LibRaw camera WB, display gain {gain:.3f}")
        out = np.empty_like(a, dtype=np.float32)
        for start in range(0, len(a), 192):
            out[start : start + 192] = encode(
                a[start : start + 192].astype("float32") * np.float32(gain / 65535)
            )
        return out, notes
    if ext in {".heif", ".heic"}:
        import pillow_heif

        pillow_heif.register_heif_opener()
        notes.append("HEIF SDR base image")
    formats = ["JPEG", "PNG", "TIFF", "BMP", "WEBP", "AVIF"]
    if ext in {".heif", ".heic"}:
        formats.append("HEIF")
    with Image.open(io.BytesIO(payload), formats=formats) as src:
        if src.width * src.height > 64_000_000 or max(src.size) > 32000:
            raise ValueError("64MP 또는 한 변 32000픽셀 초과")
        if getattr(src, "n_frames", 1) > 1:
            notes.append("First frame only")
        if "A" in src.getbands() or "transparency" in src.info:
            alpha = src.convert("RGBA").getchannel("A")
            if alpha.getextrema()[0] != 255:
                raise ValueError(
                    "투명 또는 반투명 영역이 있습니다. 불투명한 사진으로 내보내세요."
                )
        if src.format == "TIFF" and 338 in src.tag_v2:
            raise ValueError("추가 채널이 있는 TIFF는 지원하지 않습니다.")
        profile = src.info.get("icc_profile")
        rot = src.getexif().get(274, 1)
        # Ignore only creation date and profile ID when comparing generated sRGB profiles.
        ref = SRGB.tobytes()
        same = not profile or (
            profile[:24] + profile[36:84] + profile[100:]
            == ref[:24] + ref[36:84] + ref[100:]
        )
        if src.format in {"TIFF", "PNG"}:
            a = cv.imdecode(np.frombuffer(payload, dtype=np.uint8), cv.IMREAD_UNCHANGED)
            if a is not None and a.dtype == np.uint16:
                if a.ndim == 3 and a.shape[2] == 4 and np.any(a[..., 3] != 65535):
                    raise ValueError("반투명 16비트 입력은 지원하지 않습니다.")
            if a is not None and a.dtype == np.uint16 and not same and a.ndim == 2:
                raise ValueError("회색조 ICC 변환 전 16비트 sRGB로 내보내세요.")
            if same and a is not None and a.dtype == np.uint16:
                if src.format == "PNG" and rot in range(2, 9):
                    a = {
                        2: lambda t: t[:, ::-1],
                        3: lambda t: t[::-1, ::-1],
                        4: lambda t: t[::-1],
                        5: lambda t: t.swapaxes(0, 1),
                        6: lambda t: np.rot90(t, -1),
                        7: lambda t: t.swapaxes(0, 1)[::-1, ::-1],
                        8: lambda t: np.rot90(t, 1),
                    }[rot](a)
                if a.ndim == 2:
                    a = np.repeat(a[..., None], 3, axis=2)
                return np.ascontiguousarray(a[:, :, 2::-1], dtype=np.float32) / 65535, [
                    "16 bit sRGB assumed"
                ]
        im = ImageOps.exif_transpose(src)
        if profile:
            try:
                if im.mode == "L" and profile[16:20] == b"RGB ":
                    # Some monochrome JPEGs retain the RGB profile from export.
                    im = im.convert("RGB")
                    notes.append("Gray samples replicated to RGB for embedded RGB ICC")
                elif im.mode not in ("RGB", "CMYK", "LAB", "L"):
                    im = im.convert("RGB")
                im = ImageCms.profileToProfile(
                    im,
                    ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                    SRGB,
                    outputMode="RGB",
                )
                notes.append("ICC to sRGB via LittleCMS (8 bit)")
            except (ImageCms.PyCMSError, ValueError, OSError) as ex:
                raise ValueError(
                    "ICC 변환 실패. sRGB로 내보낸 파일이 필요합니다."
                ) from ex
        else:
            notes.append("Assumed sRGB (Pillow RGB8)")
        return np.asarray(im.convert("RGB"), dtype=np.float32) / 255, notes


# Björn Ottosson's Oklab matrices for linear sRGB, D65.
M1 = np.float32(
    [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]
)
M2 = np.float32(
    [
        [0.2104542553, 0.793617785, -0.0040720468],
        [1.9779984951, -2.428592205, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.808675766],
    ]
)
I1, I2 = np.linalg.inv(M1), np.linalg.inv(M2)


def lab(x):
    return cv.transform(np.cbrt(cv.transform(linear(x), M1)), M2)


def rgb(L, a, b, shoulder=False):
    lms = cv.transform(cv.merge((L, a, b)), I2)
    v = cv.transform(lms * lms * lms, I1)
    # Compress excursions toward the same lightness neutral instead of clipping channels independently.
    g = L**3
    lo, hi = v.min(2), v.max(2)
    t = np.minimum(
        1,
        np.minimum(
            (1 - g + 1e-7) / np.maximum(hi - g, 1e-7),
            (g + 1e-7) / np.maximum(g - lo, 1e-7),
        ),
    )
    if shoulder:
        # Taper chroma *before* the first channel reaches zero or one. The
        # distance from an equal-lightness neutral is shared across channels.
        k = np.maximum(
            (g - lo) / np.maximum(g, 1e-8), (hi - g) / np.maximum(1 - g, 1e-8)
        )
        u = np.maximum(k - 0.70, 0)
        mapped = np.minimum(k, 0.70) + 0.30 * u / (0.30 + u)
        t = np.minimum(t, np.where(k > 0.70, mapped / np.maximum(k, 1e-8), 1.0))
    return encode(g[..., None] + (v - g[..., None]) * t[..., None])


def lighting(L, a, b, q):
    """Estimate restraint for deep shadows and a pervasive indoor warm cast."""
    # Require non-uniform colors. A flat orange object isn't a neutral target.
    high = (L >= q[4]) & (L <= q[6])
    middle = (L >= q[2]) & (L <= q[3])
    correction = []
    diversity = gate(float(np.std(a)) + float(np.std(b)), 0.033, 0.072)
    for channel, bound in ((a, 0.073), (b, 0.046)):
        m = float(np.median(channel[middle])) if middle.any() else 0
        h = float(np.median(channel[high])) if high.any() else 0
        common = gate(m, 0.012, 0.047) * gate(h, 0.03, 0.071)
        coverage = gate(float((channel > 0.025).mean()), 0.38, 0.67)
        correction.append(
            float(common * coverage * diversity * np.clip(0.62 * h, 0, bound))
        )
    # Dark structure next to a bright sky, lights, or a pale background.
    chroma = np.hypot(a, b)
    # Saturated paint, flowers and sunset skies are not a neutral target.
    purity = gate(float(np.percentile(chroma, 90)), 0.17, 0.21)
    vivid_sky = gate(float(((b > 0.09) & (L > 0.69)).mean()), 0.09, 0.21)
    correction = [float(c * (1 - purity) * (1 - vivid_sky)) for c in correction]
    spread = gate(q[5] - q[1], 0.29, 0.54)
    deep = gate(float((L < 0.32).mean()), 0.075, 0.31)
    readable = gate(q[4], 0.13, 0.34) * (
        1 - gate(float((L < 0.115).mean()), 0.28, 0.70)
    )
    veil = (
        gate(q[0], 0.14, 0.255)
        * gate(q[5] - q[1], 0.21, 0.42)
        * (1 - gate(q[3], 0.62, 0.78))
    )
    return {
        "warm_cast": correction,
        "shadow": float(spread * deep * readable),
        "veil": float(veil),
    }


def light_sources(image, L):
    """Estimate veiling light around compact, near-white emitters at preview scale."""
    h, w = L.shape
    if min(h, w) < 64:
        return []
    core = ((image.min(2) > 0.80) & (L > 0.905)).astype("uint8")
    if core.mean() > 0.11 or not core.any():
        return []
    _, _, stats, centers = cv.connectedComponentsWithStats(core)
    result = []
    for index in 1 + np.argsort(-stats[1:, 4])[:24]:
        _, _, bw, bh, area = stats[index]
        if not max(6, h * w * 0.000085) <= area <= h * w * 0.025 or max(
            bw, bh
        ) > 0.23 * min(h, w):
            continue
        if area < 0.26 * bw * bh:
            continue
        x, y = centers[index]
        radius = float(np.sqrt(area / np.pi))
        reach = int(np.ceil(6 * radius))
        yy, xx = np.ogrid[
            max(0, int(y) - reach) : min(h, int(y) + reach + 1),
            max(0, int(x) - reach) : min(w, int(x) + reach + 1),
        ]
        distance = np.hypot(xx - x, yy - y) / radius
        v = L[yy, xx]
        middle = v[(distance > 1.25) & (distance < 2.6)]
        outer = v[(distance > 4) & (distance < 6)]
        if min(len(middle), len(outer)) < 12:
            continue
        m = float(np.median(middle))
        fall = m - float(np.median(outer))
        # Reject sharp edges and isolated white texture. Real bloom decays
        # along multiple directions rather than only across a single edge.
        sigma = float(np.percentile(middle, 80) - np.percentile(middle, 20))
        broad = gate(radius / min(w, h), 0.005, 0.019)
        scattered = 1 - gate(sigma, 0.11, 0.36)
        score = float(
            gate(m, 0.40, 0.71)
            * gate(fall, 0.025, 0.105)
            * scattered
            * (0.35 + 0.65 * broad)
        )
        if score > 0.15:
            result.append([float(x / w), float(y / h), radius / min(h, w), score])
    return result


def glare_field(sources, x, y, W, H, L):
    # Evaluate in absolute frame coordinates for identical tile boundaries.
    field = np.zeros_like(L)
    for cx, cy, r, score in sources:
        dx = (x - cx) * W / (r * min(H, W))
        dy = (y - cy) * H / (r * min(H, W))
        if np.min(abs(dx)) > 14 or np.min(abs(dy)) > 14:
            continue
        d2 = dx * dx + dy * dy
        spread = 0.52 * np.exp(-d2 / 16) + 0.48 * np.exp(-d2 / 76)
        field = np.maximum(field, score * spread * (1 - gate(d2, 120, 196)))
    return field


def profile(image, faces=False):
    x = small(image, 800)
    h, w = x.shape[:2]
    L, a, b = cv.split(lab(x))
    C = np.hypot(a, b)
    q = np.percentile(L, [1, 10, 25, 50, 75, 90, 99])
    hues = np.degrees(np.arctan2(b, a)) % 360
    green = float(((hues > 102) & (hues < 164) & (C > 0.045)).mean())
    boxes = []
    confirmed = []
    mono = float(np.max(C)) < 0.004
    if mono:
        style, why = "clean", "무채색 원본의 계조 유지"
    elif any(ok and bw * bh > 0.004 for ok, (_, _, bw, bh) in zip(confirmed, boxes)):
        style, why = "portrait", "정면 얼굴 후보가 차지하는 면적"
    elif (q[3] < 0.34 and q[5] - q[0] > 0.22 and (q[6] > 0.60 or q[3] < 0.23)) or (
        q[2] < 0.225
        and q[3] < 0.435
        and q[6] > 0.92
        and (x.max(2) > 0.965).mean() > 0.006
    ):
        style, why = "night", "낮은 중간 명도와 국부 광원 후보"
    elif green > 0.18:
        style, why = "meadow", "황록·녹색 영역의 비중"
    elif q[3] > 0.73 and q[1] > 0.36:
        style, why = "air", "밝은 중간 명도와 열린 그림자"
    else:
        style, why = "clean", "원래 색 관계를 유지하는 기본안"
    zones = []
    for lo, hi in [(0.1, 0.38), (0.38, 0.70), (0.70, 0.94)]:
        use = (L >= lo) & (L < hi) & (C < 0.115)
        zones.append(
            [float(np.median(v[use])) for v in (a, b)]
            if use.mean() > 0.025
            else [0.0, 0.0]
        )
    # Only correct a mild cast if different lightness bands agree and multiple
    # hue groups exist. A sunset or a single-color wall is not a gray card.
    neutral = []
    for lo, hi in ((0.25, 0.48), (0.48, 0.72), (0.72, 0.92)):
        candidates = (C < 0.042) & (L > lo) & (L < hi)
        if candidates.mean() > 0.035:
            neutral.append([np.median(v[candidates]) for v in (a, b)])
    hue_mass = np.histogram(hues[C > 0.055], bins=12, range=(0, 360))[0] / L.size
    bias = np.zeros(2)
    if (
        len(neutral) >= 2
        and (hue_mass > 0.015).sum() >= 3
        and np.max(np.ptp(neutral, axis=0)) < 0.012
    ):
        bias = np.clip(np.mean(neutral, axis=0) * 0.38, -0.009, 0.009)
    relief = []
    for ok, (cx, cy, bw, bh) in zip(confirmed, boxes):
        patch = L[
            max(0, int((cy - 0.22 * bh) * h)) : int((cy + 0.29 * bh) * h),
            max(0, int((cx - 0.24 * bw) * w)) : int((cx + 0.24 * bw) * w),
        ]
        # Compare to the surrounding scene without forcing faces to a target color.
        m = float(np.median(patch)) if patch.size else 0
        relief.append(
            float(
                float(ok)
                * 0.26
                * gate(q[4] - m, 0.16, 0.42)
                * gate(m, 0.12, 0.31)
                * (1 - gate(m, 0.58, 0.78))
            )
        )
    border = np.ones_like(L, bool)
    if min(h, w) > 20:
        border[h // 16 : -h // 16, w // 16 : -w // 16] = False
    return {
        "sampling": sampling(image),
        "style": style,
        "reason": why,
        "faces": boxes,
        "confirmed_faces": confirmed,
        "lighting": lighting(L, a, b, q),
        "lights": light_sources(x, L) if not mono else [],
        "face_ev": relief,
        "cast": bias.tolist(),
        "mono": bool(mono),
        "green": green,
        "lightness": q.round(5).tolist(),
        "zones": zones,
        "chroma90": float(np.percentile(C, 90)),
        "black": float((x.max(2) < 0.008).mean()),
        "white": float((x.min(2) > 0.992).mean()),
        "channel_high": float((x.max(2) > 0.996).mean()),
        "edge_light": float((L[border] > 0.9).mean()),
        "grid": cv.resize(L, (3, 3), interpolation=cv.INTER_AREA).round(3).tolist(),
    }


def reference(paths):
    data = [profile(small(read(p)[0]), False) for p in paths]
    if data:
        return {
            k: np.median([d[k] for d in data], axis=0).tolist()
            for k in ["lightness", "zones", "chroma90"]
        }


def noise(image):
    # Flat-patch high-frequency MAD on native-resolution samples.
    h, w = image.shape[:2]
    values = []
    for y in np.linspace(0, max(h - 192, 0), 3, dtype=int):
        for x in np.linspace(0, max(w - 192, 0), 3, dtype=int):
            L = cv.cvtColor(image[y : y + 192, x : x + 192], cv.COLOR_RGB2GRAY)
            residual = cv.filter2D(L, -1, np.float32([[1, -1], [-1, 1]])) * 0.5
            flat = np.abs(L - cv.GaussianBlur(L, (0, 0), 2)) < 0.025
            if flat.sum() > 100:
                values.append(np.median(np.abs(residual[flat])) * 1.4826)
    return float(np.clip(np.median(values) if values else 0, 0, 0.035))


def sampling(image):
    """Evaluate native-resolution edges, including periodic weak JPEG discontinuities."""
    h, w = image.shape[:2]
    blocks = []
    softness = []
    if min(h, w) >= 64:
        for y in np.linspace(0, max(h - 256, 0), 3, dtype=int):
            for x in np.linspace(0, max(w - 256, 0), 3, dtype=int):
                y0, x0 = y // 8 * 8, x // 8 * 8
                a = cv.cvtColor(image[y0 : y0 + 256, x0 : x0 + 256], cv.COLOR_RGB2GRAY)
                hf = np.abs(a - cv.GaussianBlur(a, (0, 0), 0.85))
                mf = np.abs(a - cv.GaussianBlur(a, (0, 0), 2))
                use = mf > 0.032
                if use.mean() > 0.015:
                    softness.append(float(np.median(hf[use] / mf[use])))
                for plane in [a, a.T]:
                    delta = np.minimum(np.abs(np.diff(plane, axis=1)), 0.06)
                    phase = np.array([delta[:, i::8].mean() for i in range(8)])
                    blocks.append(float(phase[-1] - np.median(phase[:-1])))
    block = float(gate(np.median(blocks), 0.0018, 0.011)) if blocks else 0
    soft = 1 - float(gate(np.median(softness), 0.23, 0.50)) if softness else 0
    return {"blocking": block, "softness": soft}


def remove_blocks(L, origin, amount):
    result = L.copy()
    for axis in (0, 1):
        plane = result.T if axis == 0 else result
        n = plane.shape[1]
        cuts = np.arange(8 - origin[axis] % 8, n - 1, 8)
        cuts = cuts[cuts >= 2]
        if not len(cuts):
            continue
        left, right = plane[:, cuts - 1], plane[:, cuts]
        jump = right - left
        near = np.abs(plane[:, cuts - 2] - left) + np.abs(right - plane[:, cuts + 1])
        excess = np.maximum(0, np.abs(jump) - near * 0.7)
        shift = (
            0.32
            * amount
            * np.sign(jump)
            * excess
            * (1 - gate(np.abs(jump), 0.026, 0.068))
        )
        plane[:, cuts - 1] += shift
        plane[:, cuts] -= shift
    return result


def guided(L, r):
    def box(x):
        return cv.blur(x, (2 * r + 1, 2 * r + 1))

    mean = box(L)
    var = np.maximum(0, box(L * L) - mean * mean)
    k = var / (var + 0.035**2)
    return box(k) * L + box(mean * (1 - k))


def light_map(image):
    """Estimate broad form contrast once, independently of export tile size."""
    L = lab(small(image, 384))[:, :, 0]
    size = min(L.shape)
    base = cv.GaussianBlur(L, (0, 0), max(1.2, size * 0.009))
    surround = cv.GaussianBlur(base, (0, 0), max(3.0, size * 0.073))
    # Low-frequency relief only. Attenuate abrupt silhouettes and fine grids.
    detail = cv.GaussianBlur(abs(L - base), (0, 0), 2.2)
    diff = base - surround
    relief = 0.032 * np.tanh(10 * diff) * (1 - gate(abs(diff), 0.14, 0.34))
    # Open a dark plane under strong light without raising empty blacks.
    fill = 0.042 * gate(surround - base, 0.08, 0.34) * gate(detail, 0.003, 0.025)
    return (relief + fill) * (1 - 0.82 * gate(detail, 0.035, 0.105))


def grade_tile(image, origin, shape, settings, info, ref, n, r, light_field=None):
    s = settings
    H, W = shape
    h, w = image.shape[:2]
    y0, x0 = origin
    name = resolve(s.style, info)
    contrast, lift, shoulder, clarity, color, cool, warm, toe = LOOKS[name]
    q = info["lightness"]
    L, a, b = cv.split(lab(image))
    block = info["sampling"]["blocking"]
    softness = info["sampling"]["softness"]
    if block > 0.02:
        L = remove_blocks(L, origin, block)
    y, x = np.ogrid[y0 : y0 + h, x0 : x0 + w]
    x = (x.astype("float32") + 0.5) / W
    y = (y.astype("float32") + 0.5) / H
    face = np.zeros_like(L)
    fill = np.zeros_like(L)
    subject = np.zeros_like(L)
    for (fx, fy, bw, bh), comp, ok in zip(
        info["faces"], info["face_ev"], info["confirmed_faces"]
    ):
        if not ok:
            continue
        d = ((x - fx) / (0.72 * bw)) ** 2 + ((y - fy) / (0.85 * bh)) ** 2
        face = np.maximum(face, 1 - gate(d, 0.18, 1.48))
        fill = np.maximum(fill, comp * (1 - gate(d, 0.05, 2.2)))
        distance = ((x - fx) / max(0.245, 2.35 * bw)) ** 2 + (
            (y - fy) / max(0.22, 2.55 * bh)
        ) ** 2
        subject = np.maximum(subject, np.exp(-distance))
    # Support a second or third focal point, with no subject guess or artificial blur.
    local = np.zeros_like(L)
    for x1, y1, x2, y2, ev in s.gradients:
        dx, dy = (x2 - x1) * W, (y2 - y1) * H
        u = ((x - x1) * W * dx + (y - y1) * H * dy) / (dx * dx + dy * dy)
        local += ev * (1 - gate(u, 0.0, 1.0))
    for cx, cy, radius, ev in s.spots:
        d = (((x - cx) * W) ** 2 + ((y - cy) * H) ** 2) / (radius * min(H, W)) ** 2
        local += ev * (1 - gate(d, 0, 1))
    C = np.hypot(a, b)
    hue = np.degrees(np.arctan2(b, a)) % 360
    skin = (
        gate(hue, 10, 30)
        * (1 - gate(hue, 62, 82))
        * gate(C, 0.012, 0.045)
        * (1 - gate(C, 0.15, 0.22))
    )
    protect = np.maximum(face, skin * 0.62)
    flat = 1 - gate(np.abs(L - cv.GaussianBlur(L, (0, 0), 1.25)), 0.012, 0.07)
    denoise = float(np.clip((n - 0.002) * 30, 0, 0.67))
    if denoise > 0.01:
        for ch in (a, b):
            ch += (cv.GaussianBlur(ch, (0, 0), 1.05) - ch) * denoise * flat
    base = guided(L, r)
    fine = L - cv.GaussianBlur(L, (0, 0), 0.95)
    mid = L - base - fine
    mid = np.clip(mid, -0.05, 0.05)
    fine_limit = gate(np.abs(fine), 0.003 + n, 0.019 + 1.8 * n) * (
        1 - gate(np.abs(fine), 0.055, 0.15)
    )
    amount = (
        (1 - 0.72 * protect)
        * (1 - 0.8 * denoise)
        * gate(L, 0.04, 0.28)
        * (1 - gate(L, 0.83, 1))
    )
    sharpen = (0.32 + 0.39 * softness) * (1 - 0.75 * block)
    # Avoid halo overshoot and amplification of fabric, grain and JPEG noise.
    if s.style == "auto":
        texture = cv.blur(np.abs(fine), (7, 7))
        amount *= 1 - 0.64 * gate(texture, 0.018, 0.068)
        sharpen *= 1 - 0.55 * gate(n, 0.006, 0.017)
        if name == "portrait":
            amount *= 0.22 + 0.78 * subject
    if light_field is not None:
        amount *= 1 - 0.87 * gate(cv.blur(abs(fine), (7, 7)), 0.013, 0.052)
    detail = (mid * clarity + fine * fine_limit * sharpen) * s.detail * amount
    if name in ART:
        detail *= 0.24
    detail -= fine * (1 - fine_limit) * flat * denoise * 0.48
    normal = gate(q[3], 0.12, 0.41) * (1 - gate(q[3], 0.62, 0.85))
    auto = float(np.clip((0.535 - q[3]) * 1.65, -0.24, 0.42) * normal)
    if name == "night":
        auto *= 0.20
    elif name not in ("air", "silver"):
        # Raise persistently dim frames only if there is headroom, visible
        # structure and no very dark silhouette dominating the frame.
        headroom = (
            (1 - gate(q[6], 0.53, 0.8))
            * gate(q[3], 0.12, 0.27)
            * (1 - gate(q[3], 0.35, 0.50))
        )
        auto += float(
            0.72 * headroom * gate(q[5] - q[1], 0.10, 0.30) * (1 - 0.5 * denoise)
        )
    if name == "air":
        auto = max(auto, 0.085)
    if name in ("night", "neon") and s.glare:
        local -= np.minimum(local, 0) * gate(L, 0.67, 0.91) * s.glare
        local -= np.maximum(local, 0) * (1 - gate(L, 0.19, 0.36)) * 0.88
    ev = np.clip(s.ev + auto + local + fill, -3.0, 3.0)
    # Gain in the cube-root domain, with progressively less movement near white.
    gain = np.exp2(ev / 3)
    tone = L * gain / np.maximum(0.0001, 1 + (gain**5 - 1) * L**5) ** 0.2
    span = q[5] - q[1]
    con = contrast + float(np.clip((0.55 - span) * 0.26, -0.045, 0.08))
    if name == "air" or info["mono"]:
        con = contrast
    tone += con * (L - 0.48) * 4 * L * (1 - L) * (1 - 0.48 * face)
    # Lift a narrow, veiled midrange around its own median. Avoid forcing
    # high-key fog, night, or intentional softness to span the histogram.
    if name in ("clean", "street", "meadow", "portrait"):
        narrow = (1 - gate(span, 0.19, 0.52)) * gate(span, 0.025, 0.12) * normal
        tone += 0.32 * narrow * (L - q[3]) * 4 * L * (1 - L) * (1 - 0.62 * face)
    tone += lift * gate(L, 0.015, 0.22) * (1 - gate(L, 0.32, 0.68))
    tone -= shoulder * gate(L, 0.65, 0.95)
    tone += toe * (1 - gate(L, 0.04, 0.4))
    tone += detail
    if s.style == "auto":
        lights = info["lighting"]
        # Lift textured low midtones, leave black at black and taper to
        # zero below the highlights. Avoid sacrificing local separation.
        rescue = lights["shadow"] * (1 - 0.55 * denoise) * (1 - 0.45 * block)
        strength = (
            (0.080 * (1 - 0.80 * gate(q[3], 0.26, 0.41))) if name == "night" else 0.066
        )
        tone += strength * rescue * gate(L, 0.035, 0.295) * (1 - gate(L, 0.33, 0.76))
        if name in ("clean", "meadow", "portrait"):
            tone += (
                0.020
                * gate(L, 0.25, 0.57)
                * (1 - gate(L, 0.67, 0.96))
                * (1 - 0.5 * face)
            )
        if name in ("clean", "portrait", "meadow"):
            # Bound the black-point correction and protect complexions and pale surfaces.
            veil = lights["veil"]
            tone += (
                veil
                * (0.32 * (L - 0.54) * 4 * L * (1 - L) - 0.024)
                * gate(L, 0.10, 0.285)
                * (1 - gate(L, 0.80, 0.985))
                * (1 - 0.76 * face)
            )
            if name == "portrait":
                # Favor readable faces over bright walls, with a broad surround.
                tone += (
                    (0.049 * subject - 0.097 * (1 - subject))
                    * gate(L, 0.22, 0.58)
                    * (1 - gate(L, 0.845, 1.0))
                )
                # Restrain small, bright background texture without shifting edges.
                tone -= (
                    np.clip(L - base, -0.040, 0.040)
                    * (1 - subject)
                    * 0.37
                    * gate(L, 0.4, 0.68)
                )
                tone -= (
                    (1 - subject)
                    * veil
                    * gate(L, 0.27, 0.50)
                    * (1 - gate(L, 0.51, 0.70))
                    * 0.040
                )
                a *= 0.84 + 0.16 * subject
                b *= 0.84 + 0.16 * subject
            else:
                # Color-rich midtones hold attention without boosting the
                # saturation of strong reds or the brightness of bare walls.
                isolation = gate(info["chroma90"], 0.035, 0.095) * veil
                color_interest = gate(C, 0.022, 0.09)
                tone += (
                    isolation
                    * (0.11 * color_interest - 0.066)
                    * gate(L, 0.19, 0.42)
                    * (1 - gate(L, 0.76, 0.97))
                )
                a *= 1 + isolation * 0.19 * (1 - gate(C, 0.09, 0.20)) * (
                    1 - 0.72 * skin
                )
                b *= 1 + isolation * 0.12 * (1 - gate(C, 0.09, 0.20)) * (
                    1 - 0.72 * skin
                )
        elif name == "night":
            tone -= (
                0.064
                * gate(q[3], 0.29, 0.40)
                * gate(L, 0.05, 0.25)
                * (1 - gate(L, 0.44, 0.82))
            )
            tone += (
                0.048
                * gate(C, 0.04, 0.16)
                * gate(L, 0.29, 0.55)
                * (1 - gate(L, 0.69, 0.93))
            )
            a *= 1 + 0.085 * (1 - gate(C, 0.09, 0.18)) * (1 - protect)
            b *= 1 + 0.085 * (1 - gate(C, 0.09, 0.18)) * (1 - protect)
        # Never turn dim JPEG codes black through automatic contrast or
        # negative sharpening lobes. Still respect manual exposure edits.
        if not s.ev and not s.spots and ref is None:
            tone = np.maximum(tone, L * (1 - gate(L, 0.12, 0.30)))
        if not info["mono"] and name == "clean":
            ca, cb = lights["warm_cast"]
            balance = (
                gate(L, 0.075, 0.45) * (1 - gate(L, 0.89, 1.0)) * (1 - 0.76 * face)
            )
            a -= balance * ca * 0.88 * gate(a, 0, 0.105)
            b -= balance * cb * gate(b, 0, 0.085)
    shadow = gate(L, 0.025, 0.20) * (1 - gate(L, 0.32, 0.59))
    light = gate(L, 0.4, 0.68) * (1 - gate(L, 0.84, 1.0))
    color_mask = (1 - 0.78 * protect) * gate(L, 0.04, 0.22) * (1 - gate(L, 0.87, 0.99))
    if name in ("clean", "portrait"):
        a -= info["cast"][0] * color_mask
        b -= info["cast"][1] * color_mask
    if name == "meadow":
        foliage = gate(hue, 90, 115) * (1 - gate(hue, 148, 170)) * gate(C, 0.015, 0.07)
        b += 0.012 * foliage * light
        a += 0.010 * foliage * light
        tone += 0.012 * foliage * (light - shadow)
    if name == "street":
        tone -= 0.009 * shadow * (1 - face)
    boost = color * (1 - gate(C, 0.095, 0.20)) - 0.085 * gate(C, 0.18, 0.29)
    factor = 1 + boost * color_mask
    a = a * factor + (0.003 * light * (warm / 0.02) - 0.48 * cool * shadow) * color_mask
    b = b * factor + (warm * light - cool * shadow) * color_mask
    if info["lights"] and s.glare and name not in PRINTS:
        # A continuous highlight rolloff leaves the source brighter than its
        # halo. No edge subtraction or assumption of recoverable white detail.
        haze = s.glare * glare_field(info["lights"], x, y, W, H, L) * (1 - 0.90 * face)
        tone -= 0.176 * haze * gate(L, 0.13, 0.58) * (1 - gate(L, 0.78, 0.995))
        separation = 1 + 0.22 * haze * (1 - gate(C, 0.09, 0.19)) * gate(
            L, 0.15, 0.49
        ) * (1 - gate(L, 0.78, 0.98))
        a *= separation
        b *= separation
    if s.editorial and name not in PRINTS:
        # Shape light over large areas. Protect black, pale surfaces and
        # faces. Use color separation rather than global saturation gain.
        midtones = gate(L, 0.09, 0.43) * (1 - gate(L, 0.71, 0.97))
        border = gate((x - 0.5) ** 2 + (y - 0.50) ** 2, 0.065, 0.45)
        accents = gate(C, 0.025, 0.135) * (1 - gate(C, 0.16, 0.27))
        if any(info["confirmed_faces"]):
            burn = 0.128 * (1 - subject) + 0.042 * border
            dodge = 0.026 * subject
            color_weight = 0.72 + 0.28 * subject
        elif info["style"] == "night":
            burn = 0.067 * (1 - accents) + 0.046 * border
            dodge = 0.066 * accents
            color_weight = 0.91 + 0.22 * accents
        else:
            burn = 0.097 * (1 - accents) + 0.086 * border
            dodge = 0.068 * accents
            color_weight = 0.88 + 0.20 * accents
        tone += (dodge - burn) * midtones * (1 - 0.76 * face)
        tone += (
            0.125
            * (L - 0.48)
            * 4
            * L
            * (1 - L)
            * (1 - 0.86 * protect)
            * gate(L, 0.12, 0.38)
        )
        a *= color_weight
        b *= color_weight
        tint = (
            gate(L, 0.045, 0.26)
            * (1 - gate(L, 0.78, 0.99))
            * (1 - protect)
            * (1 - gate(C, 0.08, 0.18))
        )
        b += tint * (0.036 * gate(L, 0.28, 0.74) - 0.023)
        a -= tint * (0.011 * (1 - gate(L, 0.26, 0.59)))
    if name in PRINTS:
        # Separate gesture, illuminated color and quiet areas. Work on original L,
        # before the shared gamut, reference and intensity stages.
        low = gate(L, 0.09, 0.32)
        field = gate((x - 0.50) ** 2 + (y - 0.48) ** 2, 0.05, 0.46)
        source = (
            glare_field(info["lights"], x, y, W, H, L)
            if info["lights"] and s.glare
            else 0.0
        )
        fall = source * s.glare * (1 - 0.9 * face)
        haze = fall * gate(L, 0.14, 0.62) * (1 - gate(L, 0.76, 0.997))
        spec = gate(L, 0.76, 0.99)
        # Preserve weak local texture; limit ringing at high contrast boundaries.
        texture = cv.blur(np.abs(fine), (7, 7))
        accent = detail * (1 - 0.82 * gate(texture, 0.014, 0.06))
        if name == "ember":
            # A broad, smoothed chroma key rather than a hard object cutout.
            vivid = cv.blur(gate(C, 0.020, 0.165), (2 * r + 1, 2 * r + 1))
            keep = np.maximum(vivid, face)
            lum = 0.5 + 0.5 * np.cos(np.pi * (L - 0.60))
            quiet = (1 - keep) * low * (1 - spec)
            burn = (0.052 + 0.045 * field) * quiet + (0.042 + 0.12 * field) * low * (
                1 - spec
            ) * (1 - face)
            tone = L + 0.24 * (L - 0.51) * 4 * L * (1 - L) - burn - 0.225 * haze
            tone += 0.024 * keep * lum * low * (1 - spec) + accent
            tone -= 0.077 * field * low * (1 - spec)
            # Reserve neutral shadows and let colored midtones carry the warmth.
            warm_mask = low * gate(tone, 0.17, 0.42)
            red = gate(a, 0.07, 0.16) * gate(L, 0.43, 0.66) * (1 - face)
            a = a * (0.77 + 0.29 * keep - 0.078 * red) + 0.010 * warm_mask * (1 - spec)
            b = (
                b * (0.79 + 0.19 * keep - 0.045 * red)
                + (0.005 + 0.017 * gate(L, 0.44, 0.94)) * warm_mask
            )
            tone += 0.029 * gate(L, 0.11, 0.25) * (1 - gate(L, 0.33, 0.53))
        elif name == "graphite":
            # Use a gentle toe for dark fabrics and a red-weighted luminance mix.
            pivot = min(0.32, q[0])
            density = float(gate(pivot, 0.10, 0.245))
            away = 1 - subject if any(info["confirmed_faces"]) else field * 0.52
            burn = (0.125 * away + 0.085 * field) * (1 - face)
            tone = L + 0.22 * a + 0.09 * b + 0.16 * (L - 0.5) * 4 * L * (1 - L)
            tone -= 0.095 * density * gate(L, 0.08, 0.31) * (1 - gate(L, 0.44, 0.72))
            tone -= burn * gate(L, 0.29, 0.66) + 0.09 * haze
            tone += (0.012 * face + 0.021 * subject) * low * (1 - spec)
            tone += 0.028 * gate(L, 0.14, 0.28) * (1 - gate(L, 0.30, 0.44)) * (1 - face)
            tone += (
                accent
                - (1 - face) * np.clip(fine, -0.08, 0.08) * 0.48 * min(s.detail, 1)
                - away * np.clip(mid, -0.045, 0.045) * 0.36 * min(s.detail, 1)
            )
            # Concentrate contrast on existing mid-size facial edges. Limit both
            # the residual and its support, without changing feature geometry.
            radius = max(2, r // 2)
            residual = L - cv.blur(L, (2 * radius + 1, 2 * radius + 1))
            tone += (
                0.32
                * face
                * s.detail
                * np.clip(residual, -0.054, 0.054)
                * gate(L, 0.22, 0.47)
                * (1 - gate(L, 0.79, 0.93))
            )
        else:
            # Split cool/cyan structure from warm lamps and tame violet spill.
            bright = gate(L, 0.41, 0.80)
            weight = gate(L, 0.08, 0.28) * (1 - spec) * (1 - 0.89 * protect)
            tone = L + 0.21 * (L - 0.50) * 4 * L * (1 - L) - 0.211 * haze
            tone += 0.071 * gate(C, 0.025, 0.13) * low * (1 - spec) + accent
            tone -= 0.07 * field * low * (1 - spec)
            tone += 0.016 * (1 - gate(L, 0.13, 0.29))
            blue = 1 - gate(b, -0.075, 0.018)
            mix = weight * (0.48 + 0.49 * blue) * (0.48 + 0.52 * gate(C, 0.015, 0.068))
            a = a * (1 - 0.50 * mix) - 0.044 * mix + 0.015 * bright * weight
            b = b * (1 - 0.26 * mix) + (0.039 * bright - 0.014) * weight
            # Narrow mixed LED hues toward a cyan and warm red pair.
            led = gate(C, 0.046, 0.145) * (1 - face) * (1 - spec)
            split = gate(a + 0.54 * b, -0.028, 0.05)
            a += led * (0.65 * ((2 * split - 1) * C * 0.81 - a))
            b += led * (0.70 * ((2 * split - 1) * C * 0.40 - b))
        tone += 0.075 * (L - 0.50) * 4 * L * (1 - L) * float(s.editorial)
        # Stops act after printing, also allowing a local dodge inside a deep shadow.
        gain = np.exp2(np.clip(s.ev + local + fill, -3, 3) / 3)
        tone = np.maximum(tone, 0.38 * L)
        tone = (
            tone
            * gain
            / np.maximum(0.0001, 1 + (gain**5 - 1) * np.minimum(tone, 1) ** 5) ** 0.2
        )
    if s.relief or s.clarity or s.contrast or s.vignette:
        tone = finish.refine(tone, L, a, b, mid, x, y, face, protect, s, gate)
    if ref and s.match:
        delta = np.clip(np.array(ref["zones"]) - info["zones"], -0.035, 0.035).astype(
            "float32"
        )
        weights = [
            1 - gate(L, 0.24, 0.52),
            gate(L, 0.24, 0.52) - gate(L, 0.52, 0.82),
            gate(L, 0.52, 0.82),
        ]
        for wt, (da, db) in zip(weights, delta):
            a += s.match * color_mask * wt * da
            b += s.match * color_mask * wt * db
        shift = np.clip(np.array(ref["lightness"]) - q, -0.09, 0.09)
        anchors = np.array([0, 0.1, 0.25, 0.39, 0.53, 0.66, 0.79, 0.92, 1])
        offsets = np.array([0, *shift, 0])
        # Bound slopes to avoid tonal reversals even with opposed references.
        for i in range(1, len(offsets) - 1):
            reach = 0.44 * (anchors[i] - anchors[i - 1])
            offsets[i] = np.clip(
                offsets[i], offsets[i - 1] - reach, offsets[i - 1] + reach
            )
        for i in range(len(offsets) - 2, 0, -1):
            reach = 0.44 * (anchors[i + 1] - anchors[i])
            offsets[i] = np.clip(
                offsets[i], offsets[i + 1] - reach, offsets[i + 1] + reach
            )
        tone += (
            s.match
            * np.interp(L, anchors, offsets).astype("float32")
            * (1 - 0.55 * face)
        )
        factor = (
            1
            + s.match
            * float(
                np.clip(ref["chroma90"] / max(0.01, info["chroma90"]) - 1, -0.24, 0.24)
            )
            * color_mask
        )
        a *= factor
        b *= factor
    b += s.warmth * 0.035 * gate(L, 0.03, 0.24) * (1 - gate(L, 0.83, 1))
    if name in ("dusk", "mist"):
        strength = 0.62 if name == "mist" else 0.82
        factor = strength + (1 - strength) * protect
        a *= factor
        b *= factor
        if name == "dusk":
            a += 0.025 * shadow * color_mask
            b += 0.014 * light * color_mask
    bw_look = name in ("silver", "ink", "graphite")
    if bw_look or info["mono"]:
        if bw_look and name != "graphite":
            tone += 0.12 * a + 0.10 * b
        a.fill(0)
        b.fill(0)
    else:
        a *= s.saturation
        b *= s.saturation
        if s.bands:
            tone, a, b = finish.separate(tone, a, b, L, C, hue, face, s.bands, gate)
    if light_field is not None:
        mx, my = np.broadcast_arrays(
            x * light_field.shape[1] - 0.5, y * light_field.shape[0] - 0.5
        )
        lift_map = cv.remap(
            light_field, mx, my, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE
        )
        window = gate(L, 0.075, 0.32) * (1 - gate(L, 0.66, 0.96))
        tone += window * (lift_map + 0.056 * (L - 0.43)) * (1 - 0.62 * skin)
        if not (bw_look or info["mono"]):
            # Keep saturated areas on their original hue trajectory. Give
            # moderately coloured midtones room before soft gamut mapping.
            boost = 0.12 * gate(C, 0.022, 0.078) * (1 - gate(C, 0.11, 0.19))
            gain = 1 + boost * window * (1 - 0.86 * skin)
            a *= gain
            b *= gain
    # A continuous knee bounds positive exposure corrections without reversing highlights.
    tone = np.maximum(tone, 0)
    if s.shadow_guard:
        tone += s.shadow_guard * np.maximum(L - tone, 0) * (1 - gate(L, 0.10, 0.33))
    excess = np.maximum(tone - 0.94, 0)
    tone = np.minimum(tone, 0.94) + 0.06 * excess / (excess + 0.06)
    v = rgb(tone, a, b, shoulder=name in PRINTS or s.rolloff)
    if s.style == "auto" or name in PRINTS:
        # A soft common RGB gain leaves a small margin even when only
        # one color hits the gamut boundary (signs, tungsten, red LEDs).
        peak = v.max(2)
        over = np.maximum(peak - 0.935, 0)
        v *= (1 - over * over / ((over + 0.095) * np.maximum(peak, 0.935)))[..., None]
    if s.adaptive:
        # Near-white and saturated light already carry a strong visual signal.
        # Smoothly preserve the original channel differences and surface detail.
        w = np.maximum(gate(L, 0.71, 0.96), 0.75 * gate(image.max(2), 0.85, 0.995))
        w = np.maximum(w, 0.7 * (1 - gate(L, 0.03, 0.17)))
        if light_field is not None:
            w = np.maximum(w, 0.88 * gate(C, 0.105, 0.202))
        v += (0.94 * w[..., None]) * (image - v)
    if s.strength < 1:
        source = L[..., None] if bw_look else image
        if bw_look:
            source = encode(source**3)
        v = source + s.strength * (v - source)
    if bw_look or info["mono"]:
        v[:] = cv.cvtColor(v, cv.COLOR_RGB2GRAY)[..., None]
    return sat(v)


def local_exposure(image, settings):
    """Keep every decoded value outside the union of the disks untouched."""
    if not settings.spots:
        raise ValueError("--local-only requires --spot X Y R EV")
    dest = image.copy()
    h, w = image.shape[:2]
    for row in range(0, h, 256):
        a = dest[row : row + 256]
        yy, xx = np.ogrid[row : row + len(a), :w]
        gain = np.zeros(a.shape[:2], np.float32)
        for cx, cy, r, ev in settings.spots:
            d = ((xx + 0.5 - cx * w) ** 2 + (yy + 0.5 - cy * h) ** 2) / (
                min(w, h) * r
            ) ** 2
            gain += ev * (1 - gate(d, 0, 1))
        mask = gain != 0
        if mask.any():
            px = linear(a[mask])
            g = np.exp2(np.clip(gain[mask] * settings.strength, -3, 3))[:, None]
            top = px.max(1, keepdims=True)
            a[mask] = encode(px * g / np.sqrt(1 + (g * g - 1) * top * top))
    return dest


def develop(image, settings, info=None, ref=None, tile=768):
    settings.validate()
    if settings.local_only:
        return local_exposure(image, settings)
    info = info or profile(image, settings.faces)
    if settings.strength == 0:
        return image.copy()
    n = noise(image)
    H, W = image.shape[:2]
    r = int(np.clip(round(min(H, W) * 0.009), 4, 48))
    border = max(12, r * 2 + 4)
    field = light_map(image) if settings.spatial else None
    dst = np.empty_like(image)
    for y in range(0, H, tile):
        for x in range(0, W, tile):
            i, j = max(0, y - border), max(0, x - border)
            t = image[i : y + tile + border, j : x + tile + border]
            out = grade_tile(t, (i, j), (H, W), settings, info, ref, n, r, field)
            dst[y : y + tile, x : x + tile] = out[
                y - i : y - i + tile, x - j : x - j + tile
            ]
    if settings.grain:
        rng = np.random.default_rng(1977)
        for y in range(0, H, 384):
            t = dst[y : y + 384]
            v = cv.cvtColor(t, cv.COLOR_RGB2GRAY)
            grain = (
                rng.standard_normal(v.shape, dtype="float32")
                * (4 * v * (1 - v))
                * 0.022
            )
            t += grain[..., None] * (settings.grain * settings.strength)
        np.clip(dst, 0, 1, out=dst)
    return dst


def save_bytes(image, fmt):
    if fmt == "png16":
        encoded = np.empty(image.shape, dtype="uint16")
        for start in range(0, len(image), 256):
            encoded[start : start + 256] = np.rint(
                image[start : start + 256, :, ::-1] * 65535
            ).astype("uint16")
        ok, res = cv.imencode(".png", encoded)
        del encoded
        if not ok:
            raise OSError("PNG encode failed")
        data = res.tobytes()
        chunk = b"iCCP" + b"sRGB\0\0" + zlib.compress(SRGB.tobytes())
        return (
            data[:33]
            + struct.pack(">I", len(chunk) - 4)
            + chunk
            + struct.pack(">I", zlib.crc32(chunk))
            + data[33:]
        )
    buf = io.BytesIO()
    im = Image.fromarray(u8(image))
    if fmt == "jpg":
        im.save(
            buf, format="JPEG", quality=96, subsampling=0, icc_profile=SRGB.tobytes()
        )
    elif fmt == "png":
        im.save(buf, format="PNG", icc_profile=SRGB.tobytes())
    else:
        raise ValueError(fmt)
    return buf.getvalue()


def store_file(path, data, verify=None):
    path = local_path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    local_path(path.parent)
    fd, temp = tempfile.mkstemp(prefix=".framecraft-", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if stream.write(data) != len(data):
                raise OSError("Incomplete write")
            stream.flush()
            os.fsync(stream.fileno())
        if verify is not None:
            verify(temp)
        for n in range(10000):
            p = path if n == 0 else path.with_name(f"{path.stem}-{n + 1}{path.suffix}")
            try:
                if os.name == "nt":
                    os.rename(temp, p)
                    temp = None
                else:
                    os.link(temp, p)
                return p
            except FileExistsError:
                continue
        raise FileExistsError("No free output name")
    finally:
        if temp is not None:
            Path(temp).unlink(missing_ok=True)


def export(path, folder, image, settings, fmt, ref, notes=None):
    folder=local_path(folder)
    before = profile(image, settings.faces)
    settings.validate()
    bounds = optics.box(
        image, settings.crop, before["faces"], before["confirmed_faces"]
    )
    if settings.frame:
        h, w = image.shape[:2]
        bounds = tuple(round(t * d) for t, d in zip(settings.frame, (w, h, w, h)))
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            raise ValueError("Frame is smaller than one pixel")
    scaled = [round((b - a) * settings.scale) for a, b in zip(bounds[:2], bounds[2:])]
    if settings.scale != 1 and (
        scaled[0] * scaled[1] > 72000000 or max(scaled) >= 32767
    ):
        raise ValueError("확대 결과가 너무 큽니다.")
    result = develop(image, settings, before, ref)
    view = optics.section(result, bounds)
    if settings.radial or any(settings.perspective):
        view, bounds = finish.geometry(view, settings.radial, settings.perspective)
    if settings.angle:
        view = finish.level(view, settings.angle)
        bounds = finish.bounds(image.shape, settings.angle)
    result, _ = optics.enlarge(view, settings.scale)
    del view
    after = profile(result, False)
    for k in ["style", "reason", "faces", "face_ev", "confirmed_faces"]:
        after.pop(k)
    warnings = []
    for note in notes or ():
        if note == "First frame only":
            warnings.append("첫 프레임만 저장합니다.")
        if "8 bit" in note:
            warnings.append("ICC 색 변환 과정에서 8비트로 처리했습니다.")
        if note == "HEIF SDR base image":
            warnings.append("HEIF 기본 SDR 영상만 저장합니다.")
    if settings.radial or any(settings.perspective):
        warnings.append("렌즈·원근 수동 보정. 가장자리 비례와 인물 형태를 확인하세요.")
    if before["white"] > 0.005:
        warnings.append(
            "원본에 완전한 흰색에 가까운 영역이 있음. 사라진 질감은 복원되지 않음"
        )
    if after["channel_high"] - before["channel_high"] > 0.003:
        warnings.append("상한에 닿은 채널 증가. 노출·채도 확인")
    if after["black"] - before["black"] > 0.003:
        warnings.append("깊은 검정 증가. 암부 분리 확인")
    if before["edge_light"] > 0.09:
        warnings.append("가장자리의 밝은 면적 확인. 하늘이나 창은 의도적으로 유지 가능")
    if (
        settings.strength
        and np.mean(
            np.abs(
                small(result, 360)
                - cv.resize(
                    small(optics.section(image, bounds), 360),
                    small(result, 360).shape[1::-1],
                )
            )
        )
        > 0.1
    ):
        warnings.append("큰 색조 변화. 원본과 나란히 확인")
    if noise(image) > 0.013:
        warnings.append("고주파 성분이 강함. 100% 배율에서 질감과 잡음 구분")
    name = "Print-" + secrets.token_hex(6)

    def verify(out):
        if fmt == "jpg":
            with Image.open(out, formats=["JPEG"]) as saved:
                saved.load()
                if saved.getexif() or saved.size != result.shape[1::-1]:
                    raise OSError("JPEG 검증 실패")
            return
        # Decode the saved file, including its channel order, independently of the writer.
        disk = cv.imdecode(np.fromfile(out, dtype=np.uint8), cv.IMREAD_UNCHANGED)
        bits = 65535 if fmt == "png16" else 255
        if (
            disk is None
            or disk.shape != result.shape
            or disk.dtype != (np.uint16 if bits == 65535 else np.uint8)
        ):
            raise OSError("PNG 저장 크기 또는 비트 심도 검증 실패")
        for row in range(0, len(disk), 256):
            if not np.array_equal(
                disk[row : row + 256, :, ::-1], np.rint(result[row : row + 256] * bits)
            ):
                raise OSError("PNG 픽셀 검증 실패")
        del disk

    out = store_file(
        local_path(folder) / (name + (".jpg" if fmt == "jpg" else ".png")),
        save_bytes(result, fmt),
        verify,
    )
    return (
        out,
        dict(
            crop_xyxy=bounds,
            source_dimensions=list(image.shape[1::-1]),
            png_verified=fmt != "jpg",
        ),
        warnings,
    )
