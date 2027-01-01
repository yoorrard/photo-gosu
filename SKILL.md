---
name: photo-gosu
description: Develops photos like a professional retoucher, entirely on the user's own computer. Use when someone wants photos improved, edited, colour graded, straightened, cropped for social media, given a film or black and white look, given background blur, or cleaned of location data, one at a time or a whole folder. Also for "사진 보정", "사진 예쁘게", "필름 느낌", "배경 흐리게", "인스타용으로 잘라 줘", "사진 위치 정보 지워 줘".
---

# Photo Gosu

A command line tool in this folder develops photos locally. It needs Node 20 or newer and nothing else. It never connects to a network, never changes the original and never copies location, time or camera details into results.

## Privacy comes first

- Do not open, view, describe or upload the user's photos yourself unless they ask you to look or agree when you offer. Running the tool does not require seeing the photo. Reading an image into the conversation sends it to the AI service; the tool does not.
- If looking would clearly help (choosing between looks, checking a crop), say in one sentence that the picture will be sent to the AI service and ask first. Then look only at the small `--compare` picture, never at the original file.
- Do not repeat file names or folder names that reveal personal details more than needed.

## Use

```bash
node <this folder>/cli/gosu.mjs PHOTO_OR_FOLDER [more ...] --json
```

Results go to a `gosu` folder beside each photo unless `--out DIR` is given. Existing files are never overwritten. With `--json` each photo prints one line with `output`, `width`, `height`, or `error`.

The automatic result is made for each photo separately and is the right default. Add options only for what the user asked:

| Request | Option |
|---|---|
| just make it good | none |
| natural, not strong | `--look natural`, or `--strength 0.6 --look-amount 0.6` |
| bright and airy / film / cinematic / sunset / vivid | `--look airy` `film` `cinema` `golden` `vivid` |
| calm, muted, earthy | `--look calm` |
| cool blue, dawn, old photo, soft pastel, deep forest, neon night, sepia | `--look cool` `dawn` `vintage` `pastel` `forest` `neon` `sepia` |
| black and white, soft / dramatic | `--look silver` / `--look noir` |
| "make it look like this photo" | `--like PHOTO` (light and colour only; the reference is measured locally) |
| blur the background | `--blur 0.5` (0.3 subtle, 0.8 strong) |
| Instagram portrait, square, story | `--ratio 4:5`, `1:1`, `9:16`, with `--size 2048` |
| brighter, warmer, less colour | `--set exposure=0.4`, `--set warmth=0.3`, `--set saturation=-0.3` |
| dreamy light around lamps and windows | `--set glow=0.4` |
| keep the glare of lamps and candles as shot (it is removed by default) | `--set glow=0` |
| lift shadows, save bright sky | `--set shadows=0.5`, `--set highlights=-0.5` |
| better composition, tighter framing | `--compose` (keeps the shape of the photo, never cuts the subject) |
| undo levelling or building correction | `--set angle=0`, `--set upright=0` (degrees) |
| for print or further editing | `--format png16` |
| no original names in results | `--anonymous` |
| before and after picture | `--compare` |

Setting a value replaces the automatic one. `node cli/gosu.mjs --help` lists everything.

## Afterwards

Tell the user where the results are and what was chosen, in one or two sentences. If a photo failed, give its reason from `error`. Offer one or two concrete alternatives only if the request left room for taste. People who prefer to adjust by eye can open `web/photo-gosu.html` in a browser; it is the same engine with sliders and also works offline.

What it cannot do: remove objects, change faces or bodies, or invent detail that the camera did not record. Say so rather than approximating.
