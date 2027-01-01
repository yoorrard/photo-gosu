//! Oklab helpers and the finishing looks, baked into one 33^3 table per render.

use crate::filters::{l2s, s2l, smooth};
use crate::style::Match;
use crate::P;

pub const N: usize = 33;

pub fn oklab(c: [f32; 3]) -> [f32; 3] {
    let [r, g, b] = c.map(s2l);
    let l = (0.412_221_47 * r + 0.536_332_55 * g + 0.051_445_995 * b).max(0.0).cbrt();
    let m = (0.211_903_5 * r + 0.680_699_5 * g + 0.107_396_96 * b).max(0.0).cbrt();
    let s = (0.088_302_46 * r + 0.281_718_85 * g + 0.629_978_7 * b).max(0.0).cbrt();
    [
        0.210_454_26 * l + 0.793_617_8 * m - 0.004_072_047 * s,
        1.977_998_5 * l - 2.428_592_2 * m + 0.450_593_7 * s,
        0.025_904_037 * l + 0.782_771_77 * m - 0.808_675_77 * s,
    ]
}

fn to_linear(c: [f32; 3]) -> [f32; 3] {
    let l = (c[0] + 0.396_337_78 * c[1] + 0.215_803_76 * c[2]).powi(3);
    let m = (c[0] - 0.105_561_346 * c[1] - 0.063_854_17 * c[2]).powi(3);
    let s = (c[0] - 0.089_484_18 * c[1] - 1.291_485_5 * c[2]).powi(3);
    [
        4.076_741_7 * l - 3.307_711_6 * m + 0.230_969_94 * s,
        -1.268_438 * l + 2.609_757_4 * m - 0.341_319_4 * s,
        -0.004_196_086_3 * l - 0.703_418_6 * m + 1.707_614_7 * s,
    ]
}

/// How close a linear colour of lightness `l` is to the edge of sRGB: 1 on the edge, more outside.
fn reach(v: [f32; 3], l: f32) -> f32 {
    let g = l * l * l;
    let hi = v[0].max(v[1]).max(v[2]);
    let lo = v[0].min(v[1]).min(v[2]);
    ((hi - g) / (1.0 - g).max(1e-5)).max((g - lo) / g.max(1e-5))
}

pub fn reach_of(s: [f32; 3], l: f32) -> f32 {
    reach(s.map(s2l), l)
}

/// Back to encoded sRGB. Out-of-gamut colours lose chroma at constant lightness, never clip per channel.
/// `own` is the reach the colour had in the photo, which it may always keep.
pub fn rgb(c: [f32; 3], own: f32) -> [f32; 3] {
    let l = c[0].clamp(0.0, 1.0);
    let g = l * l * l;
    let v = to_linear([l, c[1], c[2]]);
    let need = reach(v, l);
    // soft knee: colours start to give way slightly before the boundary
    let t = if need > 0.88 {
        let u = need - 0.88;
        (0.88 + 0.12 * u / (0.12 + u)).max(need.min(own).min(1.0)) / need
    } else {
        1.0
    };
    v.map(|x| l2s((g + (x - g) * t).clamp(0.0, 1.0)))
}

/// Finishing looks. Every one is a set of bounded photographic moves on the already corrected photo.
#[derive(Clone, Copy)]
pub struct Look {
    pub contrast: f32,
    pub pivot: f32,
    pub fade: f32,     // lifted black
    pub roll: f32,     // softer white
    pub bright: f32,   // midtone lift
    pub chroma: f32,   // global multiplier - 1
    pub vibrance: f32, // extra for muted colours only
    pub face: f32,     // calms skin that is turning red
    pub shadow: [f32; 2],
    pub light: [f32; 2],
    pub green: [f32; 3],  // hue shift (deg), chroma, lightness
    pub blue: [f32; 3],
    pub orange: [f32; 3],
    pub mono: f32,
    pub mix: [f32; 2], // contribution of a,b to black and white density
    pub grain: f32,
    pub vignette: f32,
    pub glow: f32, // light scattered around bright things
}

const Z: Look = Look {
    contrast: 0.0, pivot: 0.55, fade: 0.0, roll: 0.0, bright: 0.0, chroma: 0.0, vibrance: 0.0, face: 0.0,
    shadow: [0.0; 2], light: [0.0; 2], green: [0.0, 1.0, 0.0], blue: [0.0, 1.0, 0.0], orange: [0.0, 1.0, 0.0],
    mono: 0.0, mix: [0.0; 2], grain: 0.0, vignette: 0.0, glow: 0.0,
};

pub const LOOKS: [Look; 17] = [
    // 0 signature: depth in the midtones, whites that are white, yellow kept out of skin, wood and leaves
    Look { contrast: 0.24, vibrance: 0.18, shadow: [-0.0020, -0.006], light: [0.0006, 0.0], green: [3.0, 0.95, -0.004], blue: [-1.0, 1.06, -0.012], orange: [-3.0, 0.97, 0.010], face: 0.16, ..Z },
    // 1 natural
    Z,
    // 2 airy: open shadows, pale clean colour
    Look { contrast: -0.06, fade: 0.018, roll: 0.02, bright: 0.055, chroma: -0.06, vibrance: 0.05, shadow: [-0.003, -0.006], light: [0.002, 0.004], green: [6.0, 0.82, 0.02], blue: [-8.0, 0.92, 0.02], orange: [0.0, 0.96, 0.012], face: 0.16, ..Z },
    // 3 film: soft toe and shoulder, warm light, slightly green shadows
    Look { contrast: 0.10, fade: 0.030, roll: 0.035, chroma: -0.05, vibrance: 0.06, shadow: [-0.009, -0.004], light: [0.004, 0.017], green: [-12.0, 0.78, -0.010], blue: [-14.0, 0.86, -0.006], orange: [3.0, 1.03, 0.0], grain: 0.30, vignette: 0.10, face: 0.16, ..Z },
    // 4 cinema: teal shadow against warm subject
    Look { contrast: 0.20, fade: 0.012, roll: 0.02, chroma: -0.04, vibrance: 0.02, shadow: [-0.017, -0.021], light: [0.008, 0.021], green: [-16.0, 0.66, -0.020], blue: [-20.0, 0.88, -0.018], orange: [2.0, 1.05, 0.006], grain: 0.12, vignette: 0.20, face: 0.16, ..Z },
    // 5 golden hour
    Look { contrast: 0.08, roll: 0.02, bright: 0.012, vibrance: 0.09, shadow: [0.005, 0.004], light: [0.013, 0.036], green: [-14.0, 0.90, 0.0], blue: [-6.0, 0.84, 0.0], orange: [0.0, 1.06, 0.010], vignette: 0.12, face: 0.16, ..Z },
    // 6 vivid travel
    Look { contrast: 0.24, chroma: 0.11, vibrance: 0.42, shadow: [-0.002, -0.006], light: [0.001, 0.005], green: [2.0, 1.08, -0.014], blue: [-2.0, 1.18, -0.034], orange: [0.0, 1.07, 0.004], face: 0.28, ..Z },
    // 7 silver: long tonal scale
    Look { contrast: 0.10, fade: 0.010, roll: 0.016, bright: 0.012, mono: 1.0, mix: [0.14, 0.10], grain: 0.24, vignette: 0.10, ..Z },
    // 8 noir: deep blacks, luminous subject
    Look { contrast: 0.46, pivot: 0.60, roll: 0.01, mono: 1.0, mix: [0.32, 0.34], grain: 0.42, vignette: 0.48, ..Z },
    // 9 calm: few, earthy colours and a soft scale, so that shape and light carry the picture
    Look { contrast: 0.02, fade: 0.014, roll: 0.030, bright: 0.015, chroma: -0.20, shadow: [0.0010, 0.0035], light: [0.0020, 0.0075], green: [-10.0, 0.72, 0.004], blue: [-6.0, 0.74, 0.008], orange: [2.0, 0.97, 0.0], face: 0.10, ..Z },
    // 10 cool: crisp, clean blue-white light
    Look { contrast: 0.12, bright: 0.020, chroma: -0.05, vibrance: 0.08, shadow: [-0.007, -0.014], light: [-0.006, -0.013], green: [12.0, 0.84, 0.0], blue: [-4.0, 1.12, -0.012], orange: [0.0, 0.93, 0.010], face: 0.20, ..Z },
    // 11 dawn: dim violet-blue air
    Look { contrast: 0.03, fade: 0.020, roll: 0.045, bright: -0.030, chroma: -0.18, shadow: [0.003, -0.024], light: [0.005, -0.016], green: [10.0, 0.70, -0.010], blue: [6.0, 0.95, -0.010], orange: [-4.0, 1.04, 0.0], vignette: 0.12, glow: 0.10, face: 0.10, ..Z },
    // 12 vintage: an old print, faded blacks and yellowed whites
    Look { contrast: -0.02, fade: 0.052, roll: 0.045, chroma: -0.16, shadow: [0.010, -0.003], light: [0.003, 0.034], green: [-22.0, 0.70, 0.0], blue: [-28.0, 0.66, 0.006], orange: [4.0, 0.98, 0.0], grain: 0.36, vignette: 0.14, face: 0.10, ..Z },
    // 13 pastel: light, rosy and soft
    Look { contrast: -0.16, fade: 0.028, roll: 0.012, bright: 0.085, chroma: -0.08, vibrance: 0.12, shadow: [0.008, -0.007], light: [0.010, 0.001], green: [12.0, 0.76, 0.030], blue: [4.0, 0.88, 0.034], orange: [-4.0, 0.98, 0.014], face: 0.12, glow: 0.10, ..Z },
    // 14 forest: deep, quiet greens
    Look { contrast: 0.14, fade: 0.012, roll: 0.015, bright: -0.034, chroma: -0.12, shadow: [-0.013, -0.001], light: [-0.002, 0.014], green: [8.0, 0.68, -0.050], blue: [-20.0, 0.58, -0.010], orange: [4.0, 1.0, 0.0], grain: 0.10, vignette: 0.22, face: 0.12, ..Z },
    // 15 neon: city lights in violet and cyan
    Look { contrast: 0.26, chroma: 0.05, vibrance: 0.22, shadow: [0.010, -0.032], light: [0.017, -0.008], green: [28.0, 0.90, -0.010], blue: [8.0, 1.14, -0.010], orange: [-10.0, 1.06, 0.0], face: 0.20, glow: 0.26, vignette: 0.20, ..Z },
    // 16 sepia: warm black and white
    Look { contrast: 0.06, fade: 0.032, roll: 0.045, mono: 1.0, mix: [0.14, 0.10], shadow: [0.011, 0.020], light: [0.009, 0.034], grain: 0.28, vignette: 0.14, ..Z },
];

fn band(h: f32, center: f32, half: f32) -> f32 {
    let mut d = (h - center).abs() % 360.0;
    if d > 180.0 {
        d = 360.0 - d;
    }
    1.0 - smooth(d, half * 0.35, half)
}

/// S-curve through `p` that keeps 0 and 1 fixed and stays monotone for |k| <= 0.7.
fn curve(l: f32, k: f32, p: f32) -> f32 {
    let q = l * (1.0 - l);
    l + k * (l - p) * q * 2.6
}

/// Number of the look that follows another photo.
pub const LIKE: usize = 32;

pub fn look(p: &P) -> &'static Look {
    let i = p.look as usize;
    &LOOKS[if i == LIKE { 1 } else { i.min(LOOKS.len() - 1) }]
}

pub fn finish(s: [f32; 3], p: &P) -> [f32; 3] {
    let k = look(p);
    let z = p.look_amount.clamp(0.0, 1.5);
    let [mut l, mut a, mut b] = oklab(s);
    let own = reach(s.map(s2l), l);
    let c0 = (a * a + b * b).sqrt();
    let hue = b.atan2(a).to_degrees().rem_euclid(360.0);
    let skin = band(hue, 50.0, 38.0) * smooth(c0, 0.02, 0.05) * (1.0 - smooth(c0, 0.14, 0.20)) * smooth(l, 0.35, 0.55);
    // white balance sliders act as a chroma offset that fades at both ends of the scale
    let mid = smooth(l, 0.04, 0.30) * (1.0 - smooth(l, 0.90, 1.0));
    b += p.warmth * 0.050 * mid;
    a += p.warmth * 0.010 * mid + p.tint * 0.040 * mid;
    // selective hue work
    let mut rot = 0.0;
    let mut gain = 1.0;
    let mut lift = 0.0;
    let present = smooth(c0, 0.015, 0.06);
    for (w, m) in [(band(hue, 128.0, 52.0), k.green), (band(hue, 248.0, 58.0), k.blue), (band(hue, 55.0, 42.0), k.orange)] {
        let w = w * present;
        rot += w * m[0] * z;
        gain *= 1.0 + w * (m[1] - 1.0) * z;
        lift += w * m[2] * z;
    }
    // observers prefer skin of every shade near one hue (about 45 degrees here), so stray casts lean back to it
    let stray = (45.0 - hue) * band(hue, 45.0, 28.0) * skin * 0.3 * (1.0 - k.mono) * z.min(1.0);
    let r = (rot * (1.0 - 0.8 * skin) + stray).to_radians();
    (a, b) = (a * r.cos() - b * r.sin(), a * r.sin() + b * r.cos());
    let muted = 1.0 - smooth(c0, 0.06, 0.20);
    // more colour for everything makes skin, wood and sand yellow first: they get little of it
    let warm = band(hue, 68.0, 56.0);
    gain *= 1.0 + k.chroma * z + k.vibrance * z * muted * (1.0 - 0.75 * warm) * (1.0 - 0.55 * skin);
    gain *= 1.0 - k.face * z * skin * smooth(c0, 0.07, 0.12);
    let vs = p.saturation - 0.75 * warm * p.saturation.clamp(0.0, 0.25); // 0.25 is the most the automatic setting gives
    gain *= if vs >= 0.0 { 1.0 + vs * (0.25 + 0.75 * muted) * (1.0 - 0.5 * skin) } else { 1.0 + vs };
    a *= gain;
    b *= gain;
    // tone
    if k.mono > 0.0 {
        let m = (k.mono * z.min(1.0)).clamp(0.0, 1.0);
        l += m * (k.mix[0] * a + k.mix[1] * b);
        a *= 1.0 - m;
        b *= 1.0 - m;
    }
    l += lift;
    l = l.clamp(0.0, 1.0);
    l += k.bright * z * 4.0 * l * (1.0 - l);
    l = curve(l, k.contrast * z + 0.7 * p.contrast, k.pivot);
    l = l.clamp(0.0, 1.0);
    // toning is hue-neutral at the extremes so blacks and whites stay clean
    let sh = smooth(l, 0.06, 0.28) * (1.0 - smooth(l, 0.38, 0.66)) * z;
    let li = smooth(l, 0.48, 0.74) * (1.0 - smooth(l, 0.90, 1.0)) * z;
    let keep = 1.0 - 0.45 * skin;
    a += (sh * k.shadow[0] + li * k.light[0]) * keep;
    b += (sh * k.shadow[1] + li * k.light[1]) * keep;
    let f = k.fade * z;
    let w = k.roll * z;
    l = f * 2.2 * (1.0 - l).powi(3) + l * (1.0 - w * l * l);
    // shadows cannot carry strong colour without looking noisy
    let deep = smooth(l, 0.0, 0.16);
    rgb([l, a * deep, b * deep], own)
}

/// A colour may get cleaner and deeper, a slate coat may not turn blue: growth of relative chroma has
/// a soft ceiling, generous for pale colours and tight for those that were clear from the start.
fn hold(from: [f32; 3], to: [f32; 3], p: &P) -> [f32; 3] {
    let rel = |v: [f32; 3]| (v[1] * v[1] + v[2] * v[2]).sqrt() / v[0].max(0.12);
    let (f, t) = (oklab(from), oklab(to));
    let asked = (p.saturation - 0.25).max(0.0) * 1.5; // more than the automatic setting ever gives
    let top = rel(f) * (1.25 + asked) + 0.02 + 0.10 * (p.warmth.abs() + p.tint.abs());
    let x = rel(t) / top;
    // and a colour that was clear in the photo is not washed out either
    let low = 0.90 * rel(f) * smooth(rel(f), 0.08, 0.16) * (1.0 + p.saturation.min(0.0)) * p.look_amount.min(1.0);
    let g = if x > 0.8 {
        (0.8 + 0.2 * ((x - 0.8) / 0.2).tanh()) / x
    } else if rel(t) < low && rel(t) > 1e-3 {
        (low / rel(t)).min(1.6)
    } else {
        return to;
    };
    rgb([t[0], t[1] * g, t[2] * g], reach(to.map(s2l), t[0]))
}

/// Correction table from the network followed by look and sliders. Stored [b][g][r] as RGB triples.
pub fn bake(net: Option<&[f32]>, nn: usize, p: &P, like: Option<&Match>) -> Vec<[f32; 4]> {
    let mut out = Vec::with_capacity(N * N * N);
    let k = 1.0 / (N - 1) as f32;
    let amt = p.strength;
    let own = like.is_none() && p.look < 2.0;
    let white = net.map_or([0.0; 3], |t| sample(t, nn, [1.0; 3]));
    for bi in 0..N {
        for gi in 0..N {
            for ri in 0..N {
                let mut s = [ri as f32 * k, gi as f32 * k, bi as f32 * k];
                if let Some(t) = net {
                    let d = sample(t, nn, s);
                    let near = smooth(s[0].min(s[1]).min(s[2]), 0.80, 1.0); // white itself stays white
                    for i in 0..3 {
                        s[i] = (s[i] + amt * (d[i] - near * white[i])).clamp(0.0, 1.0);
                    }
                }
                if let Some(m) = like {
                    s = m.apply(s);
                }
                let mut o = finish(s, p);
                if own {
                    o = hold([ri as f32 * k, gi as f32 * k, bi as f32 * k], o, p);
                }
                out.push([o[0], o[1], o[2], 0.0]);
            }
        }
    }
    out
}

/// Trilinear read of a planar [3][n][n][n] table.
fn sample(t: &[f32], n: usize, s: [f32; 3]) -> [f32; 3] {
    let m = (n - 1) as f32;
    let f = |v: f32| {
        let x = v.clamp(0.0, 1.0) * m;
        let i = (x as usize).min(n - 2);
        (i, x - i as f32)
    };
    let ((r, fr), (g, fg), (b, fb)) = (f(s[0]), f(s[1]), f(s[2]));
    let mut o = [0f32; 3];
    for (c, o) in o.iter_mut().enumerate() {
        let at = |i: usize, j: usize, k: usize| t[((c * n + k) * n + j) * n + i];
        let l = |a: f32, b: f32, t: f32| a + (b - a) * t;
        let x0 = l(l(at(r, g, b), at(r + 1, g, b), fr), l(at(r, g + 1, b), at(r + 1, g + 1, b), fr), fg);
        let x1 = l(l(at(r, g, b + 1), at(r + 1, g, b + 1), fr), l(at(r, g + 1, b + 1), at(r + 1, g + 1, b + 1), fr), fg);
        *o = l(x0, x1, fb);
    }
    o
}

/// Tetrahedral lookup in the baked table.
#[inline(always)]
pub fn look_up(t: &[[f32; 4]], r: f32, g: f32, b: f32) -> [f32; 3] {
    let m = (N - 1) as f32;
    let (x, y, z) = (r.clamp(0.0, 1.0) * m, g.clamp(0.0, 1.0) * m, b.clamp(0.0, 1.0) * m);
    let (i, j, k) = ((x as usize).min(N - 2), (y as usize).min(N - 2), (z as usize).min(N - 2));
    let (fx, fy, fz) = (x - i as f32, y - j as f32, z - k as f32);
    let o = (k * N + j) * N + i;
    let (dx, dy, dz) = (1usize, N, N * N);
    let (a, bb, w) = if fx >= fy {
        if fy >= fz {
            (dx, dx + dy, [1.0 - fx, fx - fy, fy - fz, fz])
        } else if fx >= fz {
            (dx, dx + dz, [1.0 - fx, fx - fz, fz - fy, fy])
        } else {
            (dz, dz + dx, [1.0 - fz, fz - fx, fx - fy, fy])
        }
    } else if fz >= fy {
        (dz, dz + dy, [1.0 - fz, fz - fy, fy - fx, fx])
    } else if fz >= fx {
        (dy, dy + dz, [1.0 - fy, fy - fz, fz - fx, fx])
    } else {
        (dy, dy + dx, [1.0 - fy, fy - fx, fx - fz, fz])
    };
    let (p, q, s, u) = (&t[o], &t[o + a], &t[o + bb], &t[o + dx + dy + dz]);
    [
        p[0] * w[0] + q[0] * w[1] + s[0] * w[2] + u[0] * w[3],
        p[1] * w[0] + q[1] * w[1] + s[1] * w[2] + u[1] * w[3],
        p[2] * w[0] + q[2] * w[1] + s[2] * w[2] + u[2] * w[3],
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    fn neutral() -> P {
        P { strength: 0.0, look_amount: 0.0, look: 1.0, ..P::read(&[]) }
    }

    #[test]
    fn neutral_finish_is_the_identity() {
        for i in 0..4913 {
            let s = [i % 17, i / 17 % 17, i / 289].map(|v| v as f32 / 16.0);
            let o = finish(s, &neutral());
            // near black the engine deliberately calms strong colour
            let d = (0..3).map(|k| (o[k] - s[k]).abs()).fold(0.0, f32::max);
            assert!(d < if oklab(s)[0] < 0.17 { 0.09 } else { 0.012 }, "{s:?} -> {o:?}");
        }
    }

    #[test]
    fn every_look_is_monotone_on_greys_and_stays_in_range() {
        for look in 0..LOOKS.len() {
            for amount in [0.5, 1.0, 1.5] {
                let p = P { look: look as f32, look_amount: amount, ..P::read(&[]) };
                let mut last = -1.0;
                for i in 0..=255 {
                    let o = finish([i as f32 / 255.0; 3], &p);
                    let y = 0.2126 * o[0] + 0.7152 * o[1] + 0.0722 * o[2];
                    assert!(o.iter().all(|v| (0.0..=1.0).contains(v)));
                    assert!(y >= last - 1e-3, "look {look} x{amount} falls at {i}: {last} -> {y}");
                    last = y;
                }
                assert!(last > 0.90, "look {look} x{amount} white is {last}");
            }
        }
    }
}
