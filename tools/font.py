"""Subset Pretendard (SIL OFL 1.1) to the characters the interface uses.

    pip install fonttools brotli
    python tools/font.py PretendardVariable.ttf

The result is renamed because the OFL reserves the original name for unmodified copies.
"""

import re
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

web = Path(__file__).resolve().parent.parent / "web"
text = "".join((web / f).read_text("utf-8") for f in ("index.html", "app.js", "i18n.js"))
chars = {c for c in text if ord(c) >= 32} | {chr(c) for c in range(32, 127)} | set("·×°%–’“”…")
font = TTFont(sys.argv[1])
opt = subset.Options(layout_features=["kern", "tnum", "ccmp", "locl", "mark", "mkmk"], name_IDs=["*"], notdef_outline=True)
sub = subset.Subsetter(opt)
sub.populate(text="".join(chars))
sub.subset(font)
for r in list(font["name"].names):
    if r.nameID in (0, 7, 13, 14):
        continue
    s = re.sub("(?i)pretendard", "Gosu Sans", r.toUnicode())
    r.string = s.replace(" ", "") if r.nameID == 6 else s
font.flavor = "woff2"
out = web / "fonts" / "gosu-sans.woff2"
font.save(out)
print(len(chars), "characters,", out.stat().st_size, "bytes")
