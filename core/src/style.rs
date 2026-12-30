//! The manner of another photo, measured as a few numbers and carried over to this one.
//!
//! Only tone scale, toning, colour strength and hue leanings are kept. The picture itself cannot be rebuilt from them.

use crate::color::{oklab, rgb, reach_of};
use crate::filters::smooth;

/// quantiles of lightness, neutral point in four tonal zones, colour strength, six hue families
pub const SIZE: usize = 1 + Q.len() + 4 * 3 + 1 + HUES.len() * 3;
const VERSION: f32 = 1.0;
const Q: [f32; 9] = [0.01, 0.05, 0.15, 0.30, 0.50, 0.70, 0.85, 0.95, 0.99];
const HUES: [f32; 6] = [35.0, 80.0, 130.0, 190.0, 250.0, 330.0];

/// shadows, middle tones, lights: weights that add up to one
fn zones(l: f32) -> [f32; 3] {
    let (d, h) = (1.0 - smooth(l, 0.22, 0.52), smooth(l, 0.55, 0.85));
    [d, 1.0 - d - h, h]
}

fn apart(a: f32, b: f32) -> f32 {
    (a - b + 540.0).rem_euclid(360.0) - 180.0
}

/// Neighbouring families overlap so that no hue is treated abruptly.
fn family(h: f32) -> [f32; 6] {
    let mut w = HUES.map(|c| 1.0 - smooth(apart(h, c).abs(), 10.0, 62.0));
    let s: f32 = w.iter().sum::<f32>().max(1e-3);
    w.iter_mut().for_each(|v| *v /= s);
    w
}

/// Plain borders around a picture, as in screenshots, say nothing about it.
fn inside(px: &[[f32; 3]], w: usize, h: usize) -> [usize; 4] {
    let plain = |from: usize, step: usize, n: usize| {
        let first = px[from];
        let (lo, hi) = (first[0].min(first[1]).min(first[2]), first[0].max(first[1]).max(first[2]));
        (lo > 0.93 || hi < 0.07) && (0..n).all(|i| (0..3).all(|c| (px[from + i * step][c] - first[c]).abs() < 0.03))
    };
    let (mut x0, mut y0, mut x1, mut y1) = (0, 0, w, h);
    while y0 < h * 2 / 5 && plain(y0 * w, 1, w) { y0 += 1 }
    while y1 > h * 3 / 5 && plain((y1 - 1) * w, 1, w) { y1 -= 1 }
    while x0 < w * 2 / 5 && plain(y0 * w + x0, w, y1 - y0) { x0 += 1 }
    while x1 > w * 3 / 5 && plain(y0 * w + x1 - 1, w, y1 - y0) { x1 -= 1 }
    [x0, y0, x1, y1]
}

/// Measures a picture given as sRGB values.
pub fn measure(px: &[[f32; 3]], w: usize, h: usize) -> [f32; SIZE] {
    let [x0, y0, x1, y1] = inside(px, w, h);
    let lab: Vec<[f32; 3]> = (y0..y1).flat_map(|y| (x0..x1).map(move |x| y * w + x)).map(|i| oklab(px[i])).collect();
    let mut o = [0f32; SIZE];
    o[0] = VERSION;
    if lab.is_empty() {
        return o;
    }
    let n = lab.len() as f32;
    let mut l: Vec<f32> = lab.iter().map(|c| c[0]).collect();
    l.sort_unstable_by(f32::total_cmp);
    Q.iter().enumerate().for_each(|(i, q)| o[1 + i] = l[((n * q) as usize).min(l.len() - 1)]);
    // neutral points: strongly coloured things say more about the subject than about the toning
    let mut z = [[0f32; 3]; 4];
    for c in &lab {
        let g = 1.0 / (1.0 + (c[1] * c[1] + c[2] * c[2]) / 0.0012);
        let k = zones(c[0]);
        for (i, z) in z.iter_mut().enumerate() {
            let g = g * if i < 3 { k[i] } else { 1.0 };
            z[0] += g * c[1];
            z[1] += g * c[2];
            z[2] += g;
        }
    }
    let all = [z[3][0] / z[3][2].max(1e-6), z[3][1] / z[3][2].max(1e-6)];
    let base = 1 + Q.len();
    for (i, z) in z.iter().enumerate() {
        let hold = 0.03 * n; // zones with little in them follow the whole
        o[base + i * 3] = (z[0] + hold * all[0]) / (z[2] + hold);
        o[base + i * 3 + 1] = (z[1] + hold * all[1]) / (z[2] + hold);
        o[base + i * 3 + 2] = z[2] / n;
    }
    let mut strength = 0.0;
    let mut f = [[0f32; 3]; 6];
    for c in &lab {
        let t = neutral(&o, c[0]);
        let (a, b) = (c[1] - t[0], c[2] - t[1]);
        let v = (a * a + b * b).sqrt();
        strength += v;
        let m = smooth(v, 0.02, 0.05);
        if m > 0.0 {
            let k = family(b.atan2(a).to_degrees());
            for (f, k) in f.iter_mut().zip(k) {
                f[0] += m * k * a / v;
                f[1] += m * k * b / v;
                f[2] += m * k;
            }
        }
    }
    let base = base + 12;
    o[base] = strength / n;
    for (i, f) in f.iter().enumerate() {
        o[base + 1 + i * 3] = f[0] / f[2].max(1e-6);
        o[base + 2 + i * 3] = f[1] / f[2].max(1e-6);
        o[base + 3 + i * 3] = f[2] / n;
    }
    o
}

fn neutral(s: &[f32; SIZE], l: f32) -> [f32; 2] {
    let (z, k) = (&s[1 + Q.len()..], zones(l));
    [0, 1].map(|c| (0..3).map(|i| k[i] * z[i * 3 + c]).sum())
}

/// How to bring one photo to the manner of another.
#[derive(Clone)]
pub struct Match {
    from: [f32; SIZE],
    tone: Vec<[f32; 3]>, // x, y, slope
    shift: [[f32; 2]; 3],
    gain: f32,
    rot: [f32; 6],
}

impl Match {
    pub fn new(from: [f32; SIZE], to: &[f32], amount: f32) -> Option<Match> {
        if to.len() != SIZE || to[0] != VERSION || to.iter().any(|v| !v.is_finite() || v.abs() > 4.0) {
            return None;
        }
        let z = amount.clamp(0.0, 1.5);
        // tone: towards the other scale, never so far that the photo falls apart
        let k = 0.70 * z;
        let mut pts = vec![[0.0, (k * to[1]).clamp(0.0, 0.11) * smooth(to[1], 0.03, 0.12)]];
        for i in 0..Q.len() {
            let x = from[1 + i];
            let y = x + (k * (to[1 + i] - x)).clamp(-0.17, 0.17);
            let last = pts[pts.len() - 1];
            if x - last[0] > 0.025 && x < 0.975 {
                let d = x - last[0];
                let steep = if pts.len() == 1 { 0.0 } else { 0.35 };
                pts.push([x, y.clamp(last[1] + steep * d, last[1] + 2.1 * d)]);
            }
        }
        pts.push([1.0, 1.0 - (k * (1.0 - to[Q.len()])).clamp(0.0, 0.07)]);
        let n = pts.len();
        for i in (1..n - 1).rev() {
            let d = pts[i + 1][0] - pts[i][0];
            pts[i][1] = pts[i][1].clamp(pts[i + 1][1] - 2.4 * d, pts[i + 1][1]);
        }
        let d: Vec<f32> = pts.windows(2).map(|p| (p[1][1] - p[0][1]).max(0.0) / (p[1][0] - p[0][0])).collect();
        let tone = (0..n)
            .map(|i| {
                // harmonic means of the neighbouring slopes keep the curve monotone
                let s = if i == 0 { d[0] } else if i == n - 1 { d[n - 2] } else { 2.0 * d[i - 1] * d[i] / (d[i - 1] + d[i]).max(1e-6) };
                [pts[i][0], pts[i][1], s]
            })
            .collect();
        let at = 1 + Q.len();
        // where hardly anything is neutral, the colour belongs to the things shown and not to the light
        let sure = 0.35 + 0.65 * smooth(to[at + 11], 0.10, 0.45);
        let shift = [0, 1, 2].map(|i| {
            let v = [0, 1].map(|c| 0.90 * sure * z * (to[at + i * 3 + c] - from[at + i * 3 + c]));
            let r = (v[0] * v[0] + v[1] * v[1]).sqrt();
            let t = 0.050 * (r / 0.050).tanh() / r.max(1e-6);
            v.map(|v| v * t)
        });
        let at = at + 12;
        let (a, b) = (from[at], to[at]);
        let ratio = ((b + 0.010) / (a + 0.010)).powf(0.65).clamp(0.45 + 0.20 * smooth(b, 0.015, 0.040), 1.45);
        let ratio = ratio * smooth(b, 0.004, 0.012); // black and white stays black and white
        let gain = (1.0 + z * (ratio - 1.0)).max(0.0);
        let rot = std::array::from_fn(|i| {
            let (f, t) = (&from[at + 1 + i * 3..], &to[at + 1 + i * 3..]);
            let sure = smooth(f[2].min(t[2]), 0.004, 0.04);
            z.min(1.0) * 0.75 * sure * apart(t[1].atan2(t[0]).to_degrees(), f[1].atan2(f[0]).to_degrees()).clamp(-24.0, 24.0)
        });
        Some(Match { from, tone, shift, gain, rot })
    }

    fn scale(&self, l: f32) -> f32 {
        let i = self.tone.windows(2).position(|p| l <= p[1][0]).unwrap_or(self.tone.len() - 2);
        let ([x0, y0, m0], [x1, y1, m1]) = (self.tone[i], self.tone[i + 1]);
        let h = x1 - x0;
        let t = ((l - x0) / h).clamp(0.0, 1.0);
        let (t2, t3) = (t * t, t * t * t);
        (2.0 * t3 - 3.0 * t2 + 1.0) * y0 + (t3 - 2.0 * t2 + t) * h * m0 + (3.0 * t2 - 2.0 * t3) * y1 + (t3 - t2) * h * m1
    }

    pub fn apply(&self, s: [f32; 3]) -> [f32; 3] {
        let [l, a, b] = oklab(s);
        let c0 = (a * a + b * b).sqrt();
        let hue = b.atan2(a).to_degrees();
        let skin = (1.0 - smooth(apart(hue, 50.0).abs(), 13.0, 38.0)) * smooth(c0, 0.02, 0.05) * (1.0 - smooth(c0, 0.14, 0.20)) * smooth(l, 0.35, 0.55);
        let skin = skin * smooth(self.gain, 0.15, 0.4); // nothing to protect in black and white
        let t = neutral(&self.from, l);
        let (u, v) = (a - t[0], b - t[1]);
        let c = (u * u + v * v).sqrt();
        let k = family(v.atan2(u).to_degrees());
        let r = (smooth(c, 0.015, 0.06) * (1.0 - 0.75 * skin) * k.iter().zip(&self.rot).map(|(k, r)| k * r).sum::<f32>()).to_radians();
        let muted = 1.0 - smooth(c, 0.08, 0.22);
        let g = if self.gain > 1.0 { 1.0 + (self.gain - 1.0) * (0.35 + 0.65 * muted) * (1.0 - 0.6 * skin) } else { self.gain + (1.0 - self.gain) * 0.25 * skin };
        let (u, v) = (g * (u * r.cos() - v * r.sin()), g * (u * r.sin() + v * r.cos()));
        let y = self.scale(l);
        let z = zones(l);
        let ends = smooth(y, 0.02, 0.20) * (1.0 - smooth(y, 0.93, 1.0));
        let near = self.gain.min(1.0); // the photo's own cast goes with its colour
        // what is left of the photo's own cast fades with its colour, the other one's toning takes over
        let keep = |i: usize| {
            let add: f32 = (0..3).map(|q| z[q] * self.shift[q][i]).sum::<f32>() + (1.0 - near) * t[i];
            near * t[i] + (1.0 - 0.40 * skin) * ends * add
        };
        let deep = smooth(y, 0.0, 0.16);
        rgb([y, (u + keep(0)) * deep, (v + keep(1)) * deep], reach_of(s, l))
    }
}
