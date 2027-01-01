//! Session state, analysis and the full-resolution renderer.
//!
//! Source photo -> `Frame` (rotated, cropped, resized) -> strips -> output.
//! Decisions (network, masks, horizon) are taken once on small copies of the photo, so the
//! preview and the export always agree.

use crate::color::{self, bake, look_up};
use crate::filters::*;
use crate::io::{Image, Px};
use crate::lens;
use crate::nn::{Model, Tensor};
use crate::{style, P, PARAMS};

pub const PROXY: usize = 1024;
const NET: usize = 192;
pub const BINS: usize = 8;
pub const GRID: usize = 12;
const LUT_N: usize = 17;
const LUT_K: usize = 12;

#[derive(Default)]
pub struct Models {
    pub tone: Option<Model>,
    pub basis: Vec<f32>, // LUT_K * 3 * 17^3
    pub subject: Option<Model>,
    pub depth: Vec<(usize, usize, Model)>,
    pub frame: Option<Model>, // judge of framing
    pub level: Option<Level>,
    pub turn: Option<Model>, // reads how far the camera was turned
    pub aim: Option<Model>,  // reads how the finished photo should measure
    pub glare: Option<Model>, // finds the light that lamps spread through the lens
}

/// Three planes of encoded values.
#[derive(Clone, Default)]
pub struct Planes {
    pub w: usize,
    pub h: usize,
    pub c: [Vec<f32>; 3],
}

#[derive(Clone, Default)]
pub struct Decision {
    pub wb: [f32; 3],
    pub grid: Vec<f32>, // [bin][gy][gx] in stops
    pub lut: Vec<f32>,  // [3][17][17][17]
}

pub struct Session {
    pub src: Image,
    pub proxy: Planes,
    pub made: Decision,
    pub noise: f32,
    pub soft: f32,
    pub angle: f32,
    pub angle_trust: f32,
    pub up: (f32, f32, f32), // tip, roll, trust
    pub subject: Vec<f32>, // same size as proxy, empty when absent
    pub subject_trust: f32,
    pub depth: Vec<f32>, // same size as proxy, 0 far .. 1 near
    pub aim: Option<[f32; 8]>, // what the finished photo should measure, see `measure`
    pub veil: Option<(usize, usize, [Vec<f32>; 3])>, // light that lamps and flames spread over their surroundings, linear
    pub clipped: f32,
    pub mono: bool,
    pub cut: [Option<Cut>; 3], // thumbnails, quick preview, full preview
    pub set: [f32; PARAMS],    // suggested settings
    like: Vec<f32>,            // manner of another photo
    own: Option<[f32; style::SIZE]>,
}

pub fn reduce(im: &Image, edge: usize) -> Planes {
    let k = (edge as f32 / im.w.max(im.h) as f32).min(1.0);
    let (w, h) = (((im.w as f32 * k).round() as usize).max(1), ((im.h as f32 * k).round() as usize).max(1));
    let (xs, ys) = (spans(im.w, w), spans(im.h, h));
    let mut c = [vec![0f32; w * h], vec![0f32; w * h], vec![0f32; w * h]];
    let mut line = [vec![0f32; im.w], vec![0f32; im.w], vec![0f32; im.w]];
    let mut have = usize::MAX;
    let mut small = [vec![0f32; w], vec![0f32; w], vec![0f32; w]];
    for (oy, (y0, ws)) in ys.iter().enumerate() {
        for (i, q) in ws.iter().enumerate() {
            let y = y0 + i;
            if have != y {
                let [r, g, b] = &mut line;
                im.row(y, r, g, b);
                for (l, s) in line.iter().zip(small.iter_mut()) {
                    for ((x0, wx), o) in xs.iter().zip(s.iter_mut()) {
                        *o = wx.iter().zip(&l[*x0..]).map(|(a, b)| a * b).sum();
                    }
                }
                have = y;
            }
            for (p, s) in c.iter_mut().zip(&small) {
                p[oy * w..(oy + 1) * w].iter_mut().zip(s).for_each(|(o, v)| *o += q * v);
            }
        }
    }
    Planes { w, h, c }
}

impl Planes {
    pub fn luma(&self) -> Vec<f32> {
        let [r, g, b] = &self.c;
        r.iter().zip(g).zip(b).map(|((r, g), b)| 0.2126 * r + 0.7152 * g + 0.0722 * b).collect()
    }
    pub fn resized(&self, w: usize, h: usize) -> Planes {
        Planes { w, h, c: std::array::from_fn(|i| scale(&self.c[i], self.w, self.h, w, h)) }
    }
    fn tensor(&self, mean: [f32; 3], std: [f32; 3]) -> Tensor {
        let mut data = Vec::with_capacity(self.w * self.h * 3);
        for i in 0..3 {
            data.extend(self.c[i].iter().map(|v| (v - mean[i]) / std[i]));
        }
        Tensor { shape: vec![1, 3, self.h, self.w], data }
    }
}

fn stats(p: &Planes) -> Tensor {
    let y = p.luma();
    let n = y.len() as f32;
    let mut h = vec![0f32; 24];
    for v in &y {
        let x = v.clamp(0.0, 1.0) * 23.0;
        let i = (x as usize).min(22);
        h[i] += 1.0 - (x - i as f32);
        h[i + 1] += x - i as f32;
    }
    let mut data: Vec<f32> = h.iter().map(|v| v * 4.0 / n).collect();
    data.extend(p.c.iter().map(|c| c.iter().sum::<f32>() / n));
    data.extend(p.c.iter().map(|c| c.iter().map(|v| v * (1.0 - v)).sum::<f32>() / n));
    Tensor { shape: vec![1, 30], data }
}

/// Value below which the given share of the numbers lies.
pub fn at(v: &[f32], share: f32) -> f32 {
    let mut v = v.to_vec();
    let i = ((v.len() - 1) as f32 * share).round() as usize;
    *v.select_nth_unstable_by(i, f32::total_cmp).1
}

/// Five tones from dark to bright, mean a and b and mean colourfulness (CIE Lab) of interleaved encoded values.
pub fn measure(v: &[f32]) -> [f32; 8] {
    let y: Vec<f32> = v.chunks_exact(3).map(|c| 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]).collect();
    let mut o = [0f32; 8];
    for (o, q) in o.iter_mut().zip([0.03, 0.15, 0.50, 0.85, 0.97]) {
        *o = at(&y, q);
    }
    for c in v.chunks_exact(3) {
        let l = [s2l(c[0]), s2l(c[1]), s2l(c[2])];
        let f = |m: [f32; 3], white: f32| {
            let t = (m[0] * l[0] + m[1] * l[1] + m[2] * l[2]) / white;
            if t > 0.008856 { t.cbrt() } else { 7.787 * t + 16.0 / 116.0 }
        };
        let (x, y, z) = (f([0.4124, 0.3576, 0.1805], 0.9505), f([0.2126, 0.7152, 0.0722], 1.0), f([0.0193, 0.1192, 0.9505], 1.089));
        let (a, b) = (500.0 * (x - y), 200.0 * (y - z));
        o[5] += a;
        o[6] += b;
        o[7] += a.hypot(b);
    }
    let n = y.len() as f32;
    (5..8).for_each(|i| o[i] /= n);
    o
}

/// What the network expects the finished photo to measure.
fn aim(net: &Model, p: &Planes) -> Option<[f32; 8]> {
    const SIZE: usize = 128;
    const BINS: usize = 24;
    const SCALE: [f32; 8] = [10.0, 10.0, 10.0, 10.0, 10.0, 0.1, 0.1, 0.06];
    let c = p.c.each_ref().map(|c| scale(c, p.w, p.h, SIZE, SIZE));
    let flat: Vec<f32> = (0..SIZE * SIZE).flat_map(|i| [c[0][i], c[1][i], c[2][i]]).collect();
    let now = measure(&flat);
    let y: Vec<f32> = flat.chunks_exact(3).map(|c| 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]).collect();
    let mut facts: Vec<f32> = (0..BINS)
        .map(|i| y.iter().map(|y| ((i + 1) as f32 - y * BINS as f32 + 0.5).clamp(0.0, 1.0)).sum::<f32>() / y.len() as f32)
        .collect();
    facts.extend(now.iter().zip(SCALE).map(|(v, s)| v * s * 0.2));
    let data = c.iter().flatten().map(|v| (v - 0.45) / 0.25).collect();
    let out = net.run(vec![Tensor { shape: vec![1, 3, SIZE, SIZE], data }, Tensor { shape: vec![1, BINS + 8], data: facts }]);
    let d = &out.first()?.data;
    let o: [f32; 8] = std::array::from_fn(|i| now[i] + d.get(i).copied().unwrap_or(0.0) / SCALE[i]);
    o.iter().all(|v| v.is_finite()).then_some(o)
}

/// A network that is unsure answers with the average, which is too little for most photos: a fifth more is as close to what
/// retouchers do, and easier to see.
const BOLD: f32 = 1.2;

pub fn decide(m: &Models, p: &Planes) -> Decision {
    let mut d = Decision { wb: [0.0; 3], grid: vec![0.0; BINS * GRID * GRID], lut: vec![0.0; 3 * LUT_N * LUT_N * LUT_N] };
    let Some(net) = &m.tone else { return d };
    let s = p.resized(NET, NET);
    let out = net.run(vec![s.tensor([0.45; 3], [0.25; 3]), stats(&s)]);
    let (h, loc) = (&out[0].data, &out[1].data);
    // Only what it says about light is used. Its idea of colour took the warmth out of candle light; `aim` judges that better.
    let cell = LUT_N * LUT_N * LUT_N * 3;
    if m.basis.len() == cell * LUT_K {
        for k in 0..LUT_K {
            let q = BOLD * h[3 + k];
            d.lut.iter_mut().zip(&m.basis[k * cell..(k + 1) * cell]).for_each(|(o, v)| *o += q * v);
        }
        let n = cell / 3;
        for i in 0..n {
            let grey = 0.2126 * d.lut[i] + 0.7152 * d.lut[n + i] + 0.0722 * d.lut[2 * n + i];
            (0..3).for_each(|k| d.lut[k * n + i] = grey);
        }
    }
    for b in 0..BINS {
        let g = h[3 + LUT_K + b];
        for i in 0..GRID * GRID {
            d.grid[b * GRID * GRID + i] = BOLD * 2.6 * ((g + loc[b * GRID * GRID + i]) / 2.6).tanh();
        }
    }
    d
}

/// Noise deviation of encoded luma from the quietest textured-free patches, at source scale.
pub fn noise(im: &Image) -> f32 {
    const T: usize = 48;
    if im.w < T + 2 || im.h < T + 2 {
        return 0.0;
    }
    let (nx, ny) = ((im.w / T).min(22), (im.h / T).min(16));
    let mut est = Vec::new();
    let mut rows = [vec![0f32; im.w], vec![0f32; im.w], vec![0f32; im.w]];
    for j in 0..ny {
        let y0 = (im.h - T) * j / ny.max(2).saturating_sub(1).max(1);
        let y0 = y0.min(im.h - T);
        let mut strip = vec![0f32; im.w * T];
        for y in 0..T {
            let [r, g, b] = &mut rows;
            im.row(y0 + y, r, g, b);
            for x in 0..im.w {
                strip[y * im.w + x] = 0.2126 * r[x] + 0.7152 * g[x] + 0.0722 * b[x];
            }
        }
        for i in 0..nx {
            let x0 = ((im.w - T) * i / (nx - 1).max(1)).min(im.w - T);
            let at = |x: usize, y: usize| strip[y * im.w + x0 + x];
            let mut m = 0f32;
            for y in 0..T {
                for x in 0..T {
                    m += at(x, y);
                }
            }
            m /= (T * T) as f32;
            if !(0.06..0.93).contains(&m) {
                continue;
            }
            // low-frequency structure in the patch, measured on 6 px means
            let mut lo = f32::MAX;
            let mut hi = f32::MIN;
            for by in 0..T / 6 {
                for bx in 0..T / 6 {
                    let mut s = 0.0;
                    for y in 0..6 {
                        for x in 0..6 {
                            s += at(bx * 6 + x, by * 6 + y);
                        }
                    }
                    lo = lo.min(s / 36.0);
                    hi = hi.max(s / 36.0);
                }
            }
            let mut v = Vec::with_capacity(T * T);
            for y in 1..T - 1 {
                for x in 1..T - 1 {
                    let d = at(x - 1, y - 1) - 2.0 * at(x, y - 1) + at(x + 1, y - 1) - 2.0 * at(x - 1, y) + 4.0 * at(x, y)
                        - 2.0 * at(x + 1, y)
                        + at(x - 1, y + 1)
                        - 2.0 * at(x, y + 1)
                        + at(x + 1, y + 1);
                    v.push(d.abs());
                }
            }
            let mid = v.len() / 2;
            v.select_nth_unstable_by(mid, |a, b| a.total_cmp(b));
            // MAD of the Laplacian-difference mask, whose gain on white noise is 6
            est.push((hi - lo, v[mid] * 1.4826 / 6.0));
        }
    }
    if est.len() < 4 {
        return 0.0;
    }
    est.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut q: Vec<f32> = est[..(est.len() / 4).max(3)].iter().map(|e| e.1).collect();
    q.sort_by(|a, b| a.total_cmp(b));
    q[q.len() / 2].min(0.12)
}

/// 0 = crisp at pixel level, 1 = clearly soft. Ratio of fine to medium detail on real edges.
pub fn softness(im: &Image) -> f32 {
    const T: usize = 128;
    if im.w < T || im.h < T {
        return 0.5;
    }
    let mut r = Vec::new();
    let mut l = [vec![0f32; im.w], vec![0f32; im.w], vec![0f32; im.w]];
    for j in 0..5 {
        let y0 = (im.h - T) * j / 4;
        let mut strip = vec![0f32; im.w * T];
        for y in 0..T {
            let [a, b, c] = &mut l;
            im.row(y0 + y, a, b, c);
            for x in 0..im.w {
                strip[y * im.w + x] = 0.2126 * a[x] + 0.7152 * b[x] + 0.0722 * c[x];
            }
        }
        for i in 0..6 {
            let x0 = (im.w - T) * i / 5;
            let t: Vec<f32> = (0..T).flat_map(|y| strip[y * im.w + x0..y * im.w + x0 + T].to_vec()).collect();
            let g1 = binomial(&t, T, T);
            let mut g2 = g1.clone();
            for _ in 0..5 {
                g2 = binomial(&g2, T, T);
            }
            let (mut a, mut b, mut n) = (0f32, 0f32, 0);
            for k in 0..T * T {
                let m = (t[k] - g2[k]).abs();
                if m > 0.05 {
                    a += (t[k] - g1[k]).abs();
                    b += m;
                    n += 1;
                }
            }
            if n > 120 {
                r.push(a / b);
            }
        }
    }
    if r.len() < 3 {
        return 0.5;
    }
    r.sort_by(|a, b| a.total_cmp(b));
    // the sharpest third of the patches tells what the lens and focus delivered
    1.0 - smooth(r[r.len() * 2 / 3], 0.12, 0.42)
}

/// Dominant tilt from long, consistent, nearly level or upright edges. Returns (degrees, trust 0..1).
pub fn horizon(p: &Planes) -> (f32, f32) {
    let k = 480.0 / p.w.max(p.h) as f32;
    let (w, h) = ((p.w as f32 * k) as usize, (p.h as f32 * k) as usize);
    if w < 64 || h < 64 {
        return (0.0, 0.0);
    }
    let l = blur(&scale(&p.luma(), p.w, p.h, w, h), w, h, 1.0);
    let mut pts: [Vec<(f32, f32, f32)>; 2] = [Vec::new(), Vec::new()];
    // Sub-pixel jitter: without it every edge sits on whole rows and 0 degrees always wins.
    let mut seed = 0x2545_f491u32;
    let mut jit = move || {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        (seed >> 8) as f32 / (1u32 << 24) as f32 - 0.5
    };
    for y in 2..h - 2 {
        for x in 2..w - 2 {
            let gx = l[y * w + x + 1] - l[y * w + x - 1];
            let gy = l[(y + 1) * w + x] - l[(y - 1) * w + x];
            let m = (gx * gx + gy * gy).sqrt();
            if m < 0.035 {
                continue;
            }
            let (px, py) = (x as f32 - w as f32 / 2.0 + jit(), y as f32 - h as f32 / 2.0 + jit());
            if gx.abs() < 0.22 * gy.abs() {
                pts[0].push((px, py, m.min(0.2)));
            } else if gy.abs() < 0.22 * gx.abs() {
                pts[1].push((py, -px, m.min(0.2)));
            }
        }
    }
    let mut best = (0.0, 0.0);
    let mut found: Vec<(f32, f32)> = Vec::new();
    for (axis, q) in pts.iter().enumerate() {
        if q.len() < 200 {
            continue;
        }
        let q: Vec<_> = if q.len() > 9000 { q.iter().step_by(q.len() / 9000 + 1).cloned().collect() } else { q.clone() };
        let r = (w + h) as f32;
        let bins = (r * 2.0) as usize + 4;
        let total: f32 = q.iter().map(|t| t.2).sum();
        let score = |deg: f32| {
            let (s, c) = deg.to_radians().sin_cos();
            let mut acc = vec![0f32; bins];
            for &(u, v, m) in &q {
                let d = v * c - u * s + r;
                let i = d as usize;
                let f = d - i as f32;
                acc[i] += m * (1.0 - f);
                acc[i + 1] += m * f;
            }
            acc.iter().map(|a| a * a).sum::<f32>() / (total * total)
        };
        let curve: Vec<f32> = (-40..=40).map(|i| score(i as f32 * 0.25)).collect();
        let (i, top) = curve.iter().cloned().enumerate().fold((0, 0.0), |a, b| if b.1 > a.1 { b } else { a });
        let mut sorted = curve.clone();
        sorted.sort_by(|a, b| a.total_cmp(b));
        let med = sorted[sorted.len() / 2];
        if i == 0 || i == 80 {
            continue;
        }
        let (a, b, c) = (curve[i - 1], curve[i], curve[i + 1]);
        let off = 0.5 * (a - c) / (a - 2.0 * b + c).min(-1e-9);
        let deg = (i as f32 - 40.0 + off.clamp(-0.5, 0.5)) * 0.25;
        let trust = smooth(top / med, 1.35, 2.6) * smooth(top, 0.012, 0.035);
        found.push((deg, trust));
        let _ = axis;
        if trust > best.1 {
            best = (deg, trust);
        }
    }
    if found.len() == 2 {
        let agree = (found[0].0 - found[1].0).abs();
        if agree < 0.7 && found[0].1.min(found[1].1) > 0.15 {
            let (a, b) = (found[0], found[1]);
            let d = (a.0 * a.1 + b.0 * b.1) / (a.1 + b.1);
            return (d, (a.1 + b.1).min(1.0));
        }
        // Level and upright structure disagree: most likely perspective, not a tilted camera.
        if agree > 1.5 && found[0].1.min(found[1].1) > 0.3 {
            return (best.0, best.1 * 0.3);
        }
    }
    best
}

const ANGLES: usize = 49; // -12 to 12 degrees in halves
const FINE: usize = 61; // -15 to 15
const WIDE: usize = 128;
/// Layers of the level reader in file order: outputs, inputs, reach along the angle, step.
const LEVEL: [(usize, usize, usize, usize); 7] = [(128, 432, 1, 1), (WIDE + ANGLES, 128, 1, 1), (WIDE, 144, 5, 1), (WIDE, WIDE, 7, 2), (WIDE, WIDE, 7, 4), (WIDE, WIDE, 5, 1), (1, WIDE, 1, 1)];

/// The network of training/level.py: a few one-dimensional filters along the angle.
pub struct Level(Vec<(Vec<f32>, Vec<f32>)>);

impl Level {
    pub fn parse(b: &[u8]) -> Option<Level> {
        let size: usize = LEVEL.iter().map(|l| l.0 * l.1 * l.2 + l.0).sum();
        if b.len() != 4 + size * 2 || &b[..4] != b"GLV1" {
            return None;
        }
        let mut v = b[4..].chunks_exact(2).map(|c| crate::nn::half(u16::from_le_bytes([c[0], c[1]])));
        Some(Level(LEVEL.iter().map(|l| (v.by_ref().take(l.0 * l.1 * l.2).collect(), v.by_ref().take(l.0).collect())).collect()))
    }

    /// One layer over n places, zeros beyond both ends.
    fn layer(&self, i: usize, x: &[f32], n: usize) -> Vec<f32> {
        let ((o, c, k, step), (w, b)) = (LEVEL[i], &self.0[i]);
        let mut y = vec![0f32; o * n];
        for (j, y) in y.chunks_exact_mut(n).enumerate() {
            y.fill(b[j]);
            for (c, x) in x.chunks_exact(n).enumerate().take(c) {
                for t in 0..k {
                    let g = w[(j * LEVEL[i].1 + c) * k + t];
                    let d = (t as isize - (k / 2) as isize) * step as isize;
                    let (from, to) = ((-d).max(0) as usize, (n as isize - d.max(0)).max(0) as usize);
                    for q in from..to {
                        y[q] += g * x[(q as isize + d) as usize];
                    }
                }
            }
        }
        y
    }

    fn run(&self, fine: &[f32], coarse: &[f32]) -> Vec<f32> {
        let act = |v: Vec<f32>| v.into_iter().map(|x| x * ((x + 3.0) / 6.0).clamp(0.0, 1.0)).collect::<Vec<f32>>();
        let know = self.layer(1, &act(self.layer(0, coarse, 1)), 1);
        let mut x = act(self.layer(2, fine, FINE));
        for i in 3..6 {
            for (k, v) in act(self.layer(i, &x, FINE)).iter().enumerate() {
                x[k] += v * if i == 3 { 1.0 / (1.0 + (-know[k / FINE]).exp()) } else { 1.0 };
            }
        }
        let out = self.layer(6, &x, FINE);
        (0..ANGLES).map(|i| out[i + (FINE - ANGLES) / 2] + know[WIDE + i]).collect()
    }
}

/// Directions of all edges, counted over 180 degrees in halves for 6 x 6 parts of the photo.
/// 0 is an upright edge, 180 a level one. Same as `evidence` in training/level.py.
fn directions(p: &Planes) -> Vec<f32> {
    let k = 400.0 / p.w.max(p.h) as f32;
    let (w, h) = ((p.w as f32 * k).round() as usize, (p.h as f32 * k).round() as usize);
    let soft = |v: &[f32], w: usize, h: usize, sigma: f32| {
        let r = (sigma * 2.5 + 0.5) as isize;
        let k: Vec<f32> = (-r..=r).map(|i| (-(i * i) as f32 / (2.0 * sigma * sigma)).exp()).collect();
        let sum: f32 = k.iter().sum();
        let along = |v: &[f32], w: usize, h: usize, dx: isize, dy: isize| {
            let mut o = vec![0f32; w * h];
            for y in 0..h as isize {
                for x in 0..w as isize {
                    let mut t = 0.0;
                    for (i, k) in (-r..=r).zip(&k) {
                        let (a, b) = ((x + i * dx).clamp(0, w as isize - 1), (y + i * dy).clamp(0, h as isize - 1));
                        t += k * v[b as usize * w + a as usize];
                    }
                    o[y as usize * w + x as usize] = t / sum;
                }
            }
            o
        };
        along(&along(v, w, h, 1, 0), w, h, 0, 1)
    };
    let l = soft(&scale(&p.luma(), p.w, p.h, w, h), w, h, 0.8);
    let (iw, ih) = (w - 2, h - 2);
    let (mut xx, mut yy, mut xy) = (vec![0f32; iw * ih], vec![0f32; iw * ih], vec![0f32; iw * ih]);
    for y in 0..ih {
        for x in 0..iw {
            let c = (y + 1) * w + x + 1;
            let (gx, gy) = (l[c + 1] - l[c - 1], l[c + w] - l[c - w]);
            let i = y * iw + x;
            (xx[i], yy[i], xy[i]) = (gx * gx, gy * gy, gx * gy);
        }
    }
    let (xx, yy, xy) = (soft(&xx, iw, ih, 1.6), soft(&yy, iw, ih, 1.6), soft(&xy, iw, ih, 1.6));
    let mut out = vec![0f32; 36 * 360];
    for y in 0..ih {
        for x in 0..iw {
            let i = y * iw + x;
            let (e, a, b) = (xx[i] + yy[i], xx[i] - yy[i], 2.0 * xy[i]);
            let d = (a * a + b * b).sqrt();
            let weight = (d / (e + 1e-5)).powi(2) * e / (e + 0.003);
            let at = (0.5 * b.atan2(a)).to_degrees() * 2.0;
            let f = at - at.floor();
            let k = (at.floor() as isize).rem_euclid(360) as usize;
            let cell = ((y * 6 / ih) * 6 + x * 6 / iw) * 360;
            out[cell + k] += weight * (1.0 - f);
            out[cell + (k + 1) % 360] += weight * f;
        }
    }
    let area = (iw * ih) as f32 / 36.0;
    out.iter().map(|v| (v / area * 30.0).sqrt()).collect()
}

/// Turn of the camera as read by the level network. Returns (degrees that set it right, belief 0..1).
fn level(net: &Level, p: &Planes) -> Option<(f32, f32)> {
    if p.w.min(p.h) < 64 {
        return None;
    }
    let e = directions(p);
    let mut fine = Vec::with_capacity(144 * FINE);
    for base in [330, 150] {
        for c in 0..36 {
            fine.extend((0..FINE).map(|i| e[c * 360 + (base + i) % 360]));
        }
    }
    let share: Vec<f32> = fine.chunks_exact(FINE).flat_map(|v| v.iter().map(|x| x / (v.iter().cloned().fold(0.0, f32::max) + 0.1))).collect();
    fine.extend(share);
    let coarse: Vec<f32> = (0..36 * 12).map(|i| (0..30).map(|j| e[i / 12 * 360 + (i % 12 * 30 + j + 345) % 360]).sum::<f32>() / 30.0).collect();
    let v = net.run(&fine, &coarse);
    let top = v.iter().cloned().fold(f32::MIN, f32::max);
    let all: f32 = v.iter().map(|x| (x - top).exp()).sum();
    let q: Vec<f32> = v.iter().map(|x| (x - top).exp() / all).collect();
    let near = |k: usize| q[k.saturating_sub(2)..(k + 3).min(ANGLES)].iter().sum::<f32>();
    let k = (0..ANGLES).fold(0, |a, b| if near(b) > near(a) { b } else { a });
    let sure = near(k);
    let deg = (k.saturating_sub(2)..(k + 3).min(ANGLES)).map(|i| q[i] * (i as f32 * 0.5 - 12.0)).sum::<f32>() / sure.max(1e-6);
    Some((deg, sure))
}

/// How far the camera was tipped back or down, from upright edges that lean towards each other.
/// Returns (tip in degrees, roll in degrees, trust 0..1).
pub fn upright(p: &Planes) -> (f32, f32, f32) {
    let k = 480.0 / p.w.max(p.h) as f32;
    let (w, h) = ((p.w as f32 * k) as usize, (p.h as f32 * k) as usize);
    if w < 96 || h < 96 {
        return (0.0, 0.0, 0.0);
    }
    let l = blur(&scale(&p.luma(), p.w, p.h, w, h), w, h, 1.0);
    let mut q: Vec<[f32; 5]> = Vec::new(); // position, direction and weight of upright edges
    for y in 2..h - 2 {
        for x in 2..w - 2 {
            let gx = l[y * w + x + 1] - l[y * w + x - 1];
            let gy = l[(y + 1) * w + x] - l[(y - 1) * w + x];
            let m = (gx * gx + gy * gy).sqrt();
            if m >= 0.035 && gy.abs() < 0.42 * gx.abs() {
                q.push([x as f32 + 0.5 - w as f32 / 2.0, y as f32 + 0.5 - h as f32 / 2.0, gx / m, gy / m, m.min(0.2)]);
            }
        }
    }
    if q.len() < 500 {
        return (0.0, 0.0, 0.0);
    }
    let q: Vec<_> = q.iter().step_by(q.len() / 5000 + 1).cloned().collect();
    let total: f32 = q.iter().map(|t| t[4]).sum();
    let f = FOCAL * ((w * w + h * h) as f32).sqrt();
    let mid = w as f32;
    let mut acc = vec![0f32; w * 2 + 4];
    let mut score = |up: f32, roll: f32| {
        let ((su, cu), (s, c)) = (up.to_radians().sin_cos(), roll.to_radians().sin_cos());
        acc.fill(0.0);
        for &[x, y, gx, gy, m] in &q {
            let (a, b) = (x * c + y * s, -x * s + y * c);
            let z = b * su + f * cu;
            let u = f * a / z;
            // gradient of u in the photo must agree with the edge
            let (ua, ub) = (1.0, -a * su / z);
            let (nx, ny) = (ua * c - ub * s, ua * s + ub * c);
            let off = (nx * gy - ny * gx).abs() / (nx * nx + ny * ny).sqrt();
            let fit = 1.0 - off * (1.0 / 0.055);
            let d = u + mid;
            if fit > 0.0 && d >= 0.0 && d < (2 * w) as f32 {
                let i = d as usize;
                let r = d - i as f32;
                acc[i] += m * fit * (1.0 - r);
                acc[i + 1] += m * fit * r;
            }
        }
        acc.iter().map(|a| a * a).sum::<f32>() / (total * total)
    };
    let (mut best, mut all) = ((0.0, 0.0, 0.0), Vec::new());
    for i in -12..=12i32 {
        for j in -8..=8i32 {
            let v = score(i as f32 * 2.0, j as f32);
            all.push(v);
            if v > best.2 {
                best = (i as f32 * 2.0, j as f32, v);
            }
        }
    }
    let c = best;
    for i in -4..=4i32 {
        for j in -4..=4i32 {
            let t = (c.0 + i as f32 * 0.4, c.1 + j as f32 * 0.2);
            let v = score(t.0, t.1);
            if v > best.2 {
                best = (t.0, t.1, v);
            }
        }
    }
    all.sort_by(|a, b| a.total_cmp(b));
    let med = all[all.len() / 2];
    if best.0.abs() > 23.0 || best.1.abs() > 7.5 {
        return (0.0, 0.0, 0.0);
    }
    // one leaning pole says nothing about the camera; several upright lines across the frame do
    score(best.0, best.1);
    let (mut a1, mut a2, mut a4, mut m1, mut m2) = (1e-9f32, 1e-9f32, 1e-12f32, 0f32, 0f32);
    let line: Vec<f32> = blur(&acc, w * 2 + 4, 1, 1.0);
    for (i, v) in line.iter().enumerate() {
        let (e, x) = (v * v, i as f32 / w as f32);
        a1 += v;
        a2 += e;
        a4 += e * e;
        m1 += e * x;
        m2 += e * x * x;
    }
    let lines = a2 * a2 / a4 / 3.0;
    let spread = (m2 / a2 - (m1 / a2).powi(2)).max(0.0).sqrt();
    let trust = smooth(best.2 / med, 2.0, 3.0) * smooth(a1 / total, 0.095, 0.115) * smooth(lines, 5.0, 8.0) * smooth(spread, 0.06, 0.12);
    (best.0, best.1, trust)
}

impl Session {
    pub fn open(src: Image, m: &Models) -> Session {
        let proxy = reduce(&src, PROXY);
        let made = decide(m, &proxy);
        let (mut hot, mut col) = (0usize, 0f32);
        let [r, g, b] = &proxy.c;
        for i in 0..r.len() {
            hot += (r[i].min(g[i]).min(b[i]) > 0.985) as usize;
            col += r[i].max(g[i]).max(b[i]) - r[i].min(g[i]).min(b[i]);
        }
        let n = r.len() as f32;
        let (mut angle, mut angle_trust) = horizon(&proxy);
        if let Some((deg, sure)) = m.level.as_ref().and_then(|net| level(net, &proxy)) {
            // long edges are exact when they mean the same thing; on their own they are easily fooled by a slope
            if (deg - angle).abs() > 1.2 || angle_trust < 0.3 {
                angle = deg;
            }
            angle_trust = sure;
        }
        let mut s = Session {
            noise: noise(&src),
            soft: softness(&src),
            made,
            angle,
            angle_trust,
            up: upright(&proxy),
            subject: Vec::new(),
            subject_trust: 0.0,
            depth: Vec::new(),
            aim: m.aim.as_ref().and_then(|net| aim(net, &proxy)),
            veil: m.glare.as_ref().and_then(|net| veil(net, &proxy)),
            clipped: hot as f32 / n,
            mono: col / n < 0.006,
            cut: [None, None, None],
            set: P::read(&[]).write(),
            like: Vec::new(),
            own: None,
            src,
            proxy,
        };
        s.find_subject(m);
        s
    }

    /// Takes over the manner of another photo for look 32. False when the numbers are not usable.
    pub fn follow(&mut self, v: &[f32]) -> bool {
        self.like = v.to_vec();
        if self.own.is_none() {
            // this photo as corrected, before any look and any colour slider
            let p = P { look: 1.0, contrast: 0.0, warmth: 0.0, tint: 0.0, saturation: 0.0, blur: 0.0, glow: 0.0, grain: 0.0, ..P::read(&self.set) };
            let kept = self.cut[0].take();
            let im = render(self, &p, 160, false);
            self.cut[0] = kept;
            if let Px::U8(v) = &im.px {
                let px: Vec<[f32; 3]> = v.chunks_exact(3).map(|c| [c[0], c[1], c[2]].map(|v| v as f32 / 255.0)).collect();
                self.own = Some(style::measure(&px, im.w, im.h));
            }
        }
        self.manner(&P { look: color::LIKE as f32, ..P::read(&[]) }).is_some()
    }

    fn manner(&self, p: &P) -> Option<style::Match> {
        self.own.filter(|_| p.look as usize == color::LIKE).and_then(|own| style::Match::new(own, &self.like, p.look_amount))
    }

    fn find_subject(&mut self, m: &Models) {
        let Some(net) = &m.subject else { return };
        const S: usize = 320;
        let t = self.proxy.resized(S, S);
        let top = t.c.iter().flatten().cloned().fold(1e-3, f32::max);
        let norm = Planes { w: S, h: S, c: std::array::from_fn(|i| t.c[i].iter().map(|v| v / top).collect()) };
        let out = net.run(vec![norm.tensor([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])]);
        let mask = &out[0].data;
        let (lo, hi) = mask.iter().fold((f32::MAX, f32::MIN), |a, &v| (a.0.min(v), a.1.max(v)));
        let n = mask.len() as f32;
        let area = mask.iter().sum::<f32>() / n;
        // how decided the map is: pixels near 0 or 1 versus hesitation in between
        let sure = 1.0 - mask.iter().map(|v| 4.0 * v * (1.0 - v)).sum::<f32>() / n / (4.0 * area * (1.0 - area)).max(0.05);
        self.subject_trust = (smooth(hi, 0.55, 0.92) * smooth(sure, 0.25, 0.75) * smooth(area, 0.008, 0.03) * (1.0 - smooth(area, 0.62, 0.85))).clamp(0.0, 1.0);
        let m: Vec<f32> = mask.iter().map(|v| (v - lo) / (hi - lo).max(1e-3)).collect();
        let (w, h) = (self.proxy.w, self.proxy.h);
        self.subject = snap(&m, &t.luma(), S, S, &self.proxy.luma(), w, h, 0.07);
    }

    pub fn find_depth(&mut self, m: &Models) -> bool {
        if !self.depth.is_empty() {
            return true;
        }
        let ar = self.proxy.w as f32 / self.proxy.h as f32;
        let Some((w, h, net)) = m.depth.iter().min_by(|a, b| {
            let f = |t: &&(usize, usize, Model)| (t.0 as f32 / t.1 as f32 / ar).ln().abs();
            f(a).total_cmp(&f(b))
        }) else {
            return false;
        };
        let t = self.proxy.resized(*w, *h);
        let out = net.run(vec![t.tensor([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])]);
        let mut v = out[0].data.clone();
        let mut q = v.clone();
        q.sort_by(|a, b| a.total_cmp(b));
        let (lo, hi) = (q[q.len() / 200], q[q.len() - 1 - q.len() / 200]);
        v.iter_mut().for_each(|x| *x = ((*x - lo) / (hi - lo).max(1e-4)).clamp(0.0, 1.0));
        let (pw, ph) = (self.proxy.w, self.proxy.h);
        self.depth = snap(&v, &t.luma(), *w, *h, &self.proxy.luma(), pw, ph, 0.07);
        true
    }

    /// Centre of what the photo is about, in 0..1 coordinates.
    pub fn focus(&self) -> (f32, f32) {
        let (w, h) = (self.proxy.w, self.proxy.h);
        if self.subject.is_empty() || self.subject_trust < 0.2 {
            return (0.5, 0.5);
        }
        let (mut s, mut sx, mut sy) = (1e-6f32, 0f32, 0f32);
        for y in 0..h {
            for x in 0..w {
                let v = self.subject[y * w + x];
                let v = v * v;
                s += v;
                sx += v * x as f32;
                sy += v * y as f32;
            }
        }
        (sx / s / w as f32, sy / s / h as f32)
    }
}

/// Mapping from output pixels back to the source photo: a camera that is turned level again.
#[derive(Clone, Copy)]
pub struct View {
    pub w: usize,
    pub h: usize,
    m: [f32; 9],
    flat: bool,  // no perspective, the last row of `m` is 0 0 1
    plain: bool, // the photo as it is
}

/// Focal length in units of the photo's diagonal, between a phone's wide and a normal lens.
const FOCAL: f32 = 0.72;

fn mul(a: &[f32; 9], b: &[f32; 9]) -> [f32; 9] {
    std::array::from_fn(|i| (0..3).map(|k| a[i / 3 * 3 + k] * b[k * 3 + i % 3]).sum())
}
fn apply(m: &[f32; 9], x: f32, y: f32) -> (f32, f32) {
    let z = m[6] * x + m[7] * y + m[8];
    ((m[0] * x + m[1] * y + m[2]) / z, (m[3] * x + m[4] * y + m[5]) / z)
}

impl View {
    pub fn new(sw: usize, sh: usize, p: &P, edge: usize) -> View {
        let (w, h) = (sw as f32, sh as f32);
        let (s, c) = p.angle.clamp(-15.0, 15.0).to_radians().sin_cos();
        let level = [c, -s, w / 2.0, s, c, h / 2.0, 0.0, 0.0, 1.0];
        let up = p.upright.clamp(-20.0, 20.0).to_radians();
        // full frame of the turned photo: scale `k` of the photo's shape around (0, v0)
        let (turn, k, v0) = if up == 0.0 {
            // largest frame of the same shape that stays inside the rotated photo
            (level, (1.0 / (c + s.abs() * h / w)).min(1.0 / (c + s.abs() * w / h)), 0.0)
        } else {
            let f = FOCAL * (w * w + h * h).sqrt();
            let (su, cu) = up.sin_cos();
            // a point of the upright picture seen by the camera that was tilted back by `up`
            let turn = mul(&level, &[f, 0.0, 0.0, 0.0, f * cu, f * f * su, 0.0, -su, f * cu]);
            let inside = |k: f32, v: f32| {
                [(-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0), (1.0, 1.0)].iter().all(|(a, b)| {
                    let (x, y) = (a * w * k / 2.0, v + b * h * k / 2.0);
                    let (px, py) = apply(&turn, x, y);
                    f * cu - y * su > 0.2 * f && px >= 0.0 && py >= 0.0 && px <= w && py <= h
                })
            };
            let mut best = (0.02, -f * su / cu);
            for i in -12..=12i32 {
                let v = -f * su / cu + i as f32 / 24.0 * h;
                let (mut lo, mut hi) = (0.0, 1.0);
                for _ in 0..12 {
                    let k = (lo + hi) / 2.0;
                    if inside(k, v) { lo = k } else { hi = k }
                }
                if lo > best.0 {
                    best = (lo, v);
                }
            }
            (turn, best.0, best.1)
        };
        let (fw, fh) = (w * k, h * k);
        let cl = |v: f32| v.clamp(0.0, 1.0);
        let (x0, y0, x1, y1) = (cl(p.crop[0]), cl(p.crop[1]), cl(p.crop[2]), cl(p.crop[3]));
        let (x1, y1) = (x1.max(x0 + 0.02), y1.max(y0 + 0.02));
        let (cw, ch) = (fw * (x1 - x0), fh * (y1 - y0));
        let z = if edge == 0 { 1.0 } else { (edge as f32 / cw.max(ch)).min(1.0) };
        let (ow, oh) = ((cw * z).round().max(1.0), (ch * z).round().max(1.0));
        let (dx, dy) = (cw / ow, ch / oh);
        let place = [dx, 0.0, (x0 - 0.5) * fw + dx / 2.0, 0.0, dy, v0 + (y0 - 0.5) * fh + dy / 2.0, 0.0, 0.0, 1.0];
        let m = mul(&turn, &place);
        // scaled so that the middle of the frame divides by one
        let mid = m[6] * ow / 2.0 + m[7] * oh / 2.0 + m[8];
        View {
            w: ow as usize,
            h: oh as usize,
            m: m.map(|v| v / mid),
            flat: up == 0.0,
            plain: up == 0.0 && s == 0.0 && z == 1.0 && x0 == 0.0 && y0 == 0.0 && x1 == 1.0 && y1 == 1.0,
        }
    }
    /// Pixel centre in source pixel-centre coordinates + 0.5
    pub fn at(&self, x: f32, y: f32) -> (f32, f32) {
        let m = &self.m;
        if self.flat {
            return (m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]);
        }
        apply(m, x, y)
    }
    /// Source pixels per output pixel in the middle of the frame, and whether the photo is turned.
    fn step(&self) -> (f32, bool) {
        let (x, y) = (self.w as f32 / 2.0, self.h as f32 / 2.0);
        let (a, b) = (self.at(x, y), self.at(x + 1.0, y));
        ((b.0 - a.0).hypot(b.1 - a.1), !self.flat || self.m[3] != 0.0)
    }
    /// The same mapping from 0..1 in the frame to 0..1 in the photo.
    pub fn unit(&self, sw: usize, sh: usize) -> [f32; 9] {
        let to = [self.w as f32, 0.0, -0.5, 0.0, self.h as f32, -0.5, 0.0, 0.0, 1.0];
        mul(&[1.0 / sw as f32, 0.0, 0.0, 0.0, 1.0 / sh as f32, 0.0, 0.0, 0.0, 1.0], &mul(&self.m, &to))
    }
}

/// Resample a proxy-sized plane into a view-shaped plane of size ow x oh.
pub fn remap(p: &[f32], pw: usize, ph: usize, sw: usize, sh: usize, v: &View, ow: usize, oh: usize) -> Vec<f32> {
    let mut out = Vec::with_capacity(ow * oh);
    let (kx, ky) = (pw as f32 / sw as f32, ph as f32 / sh as f32);
    let (gx, gy) = (v.w as f32 / ow as f32, v.h as f32 / oh as f32);
    for y in 0..oh {
        for x in 0..ow {
            let (sx, sy) = v.at((x as f32 + 0.5) * gx - 0.5, (y as f32 + 0.5) * gy - 0.5);
            out.push(bilinear(p, pw, ph, sx * kx - 0.5, sy * ky - 0.5));
        }
    }
    out
}

pub fn bilinear(p: &[f32], w: usize, h: usize, x: f32, y: f32) -> f32 {
    let (x, y) = (x.clamp(0.0, (w - 1) as f32), y.clamp(0.0, (h - 1) as f32));
    let (i, j) = (x as usize, y as usize);
    let (i1, j1) = ((i + 1).min(w - 1), (j + 1).min(h - 1));
    let (u, v) = (x - i as f32, y - j as f32);
    let a = p[j * w + i] + (p[j * w + i1] - p[j * w + i]) * u;
    let b = p[j1 * w + i] + (p[j1 * w + i1] - p[j1 * w + i]) * u;
    a + (b - a) * v
}

/// Photo cut to the requested geometry, 16 bit when resampled.
pub fn reframe(src: &Image, v: &View) -> Image {
    if v.plain {
        return src.clone();
    }
    let (shrink, turned) = v.step();
    // Reduce first when the output is much smaller, then rotate on the smaller copy.
    if shrink > 1.35 || turned && shrink > 1.05 {
        let edge = ((src.w.max(src.h) as f32 / shrink).round() as usize).max(1);
        let p = reduce(src, edge);
        let (kx, ky) = (p.w as f32 / src.w as f32, p.h as f32 / src.h as f32);
        return sample_view(p.w, p.h, v, kx, ky, |y, o| (0..3).for_each(|i| o[i].copy_from_slice(&p.c[i][y * p.w..(y + 1) * p.w])));
    }
    sample_view(src.w, src.h, v, 1.0, 1.0, |y, o| {
        let [r, g, b] = o;
        src.row(y, r, g, b)
    })
}

fn cubic(t: f32) -> [f32; 4] {
    // Mitchell-like kernel (B=0.1, C=0.45): crisp without visible ringing
    let (b, c) = (0.1f32, 0.45f32);
    let near = |x: f32| ((12.0 - 9.0 * b - 6.0 * c) * x * x * x + (-18.0 + 12.0 * b + 6.0 * c) * x * x + (6.0 - 2.0 * b)) / 6.0;
    let far = |x: f32| ((-b - 6.0 * c) * x * x * x + (6.0 * b + 30.0 * c) * x * x + (-12.0 * b - 48.0 * c) * x + (8.0 * b + 24.0 * c)) / 6.0;
    [far(1.0 + t), near(t), near(1.0 - t), far(2.0 - t)]
}

fn sample_view(sw: usize, sh: usize, v: &View, kx: f32, ky: f32, mut load: impl FnMut(usize, &mut [Vec<f32>; 3])) -> Image {
    let mut out = Vec::with_capacity(v.w * v.h * 3);
    // consecutive source rows; the window only ever moves down
    let mut cache: std::collections::VecDeque<[Vec<f32>; 3]> = Default::default();
    let mut first = 0;
    for y in 0..v.h {
        // rows of the source needed for this output row
        let (_, a) = v.at(0.0, y as f32);
        let (_, b) = v.at((v.w - 1) as f32, y as f32);
        let lo = ((a.min(b) * ky - 0.5).floor() as isize - 1).max(0) as usize;
        let hi = ((a.max(b) * ky - 0.5).floor() as isize + 2).clamp(0, sh as isize - 1) as usize;
        while first < lo && !cache.is_empty() {
            cache.pop_front();
            first += 1;
        }
        if cache.is_empty() {
            first = lo;
        }
        while first + cache.len() <= hi {
            let mut row = [vec![0f32; sw], vec![0f32; sw], vec![0f32; sw]];
            load(first + cache.len(), &mut row);
            cache.push_back(row);
        }
        for x in 0..v.w {
            let (sx, sy) = v.at(x as f32, y as f32);
            let (sx, sy) = (sx * kx - 0.5, sy * ky - 0.5);
            let (ix, iy) = (sx.floor(), sy.floor());
            let (wx, wy) = (cubic(sx - ix), cubic(sy - iy));
            let mut c = [0f32; 3];
            for (j, qy) in wy.iter().enumerate() {
                let r = (iy as isize + j as isize - 1).clamp(lo as isize, hi as isize) as usize;
                let row = &cache[r - first];
                for (i, qx) in wx.iter().enumerate() {
                    let q = qx * qy;
                    let k = (ix as isize + i as isize - 1).clamp(0, sw as isize - 1) as usize;
                    for t in 0..3 {
                        c[t] += q * row[t][k];
                    }
                }
            }
            out.extend(c.iter().map(|v| (v.clamp(0.0, 1.0) * 65535.0 + 0.5) as u16));
        }
    }
    Image { w: v.w, h: v.h, px: Px::U16(out) }
}

/// Work that only depends on geometry, kept between renders so sliders stay responsive.
pub struct Cut {
    key: [u32; 8],
    shrink: f32, // photo pixels per pixel here, a crop alone does not change it
    veil: Option<[Vec<f32>; 3]>,
    img: Image,
    w: usize,
    h: usize,
    rgb: [Vec<f32>; 3],
    span: f32, // long side of the whole photo in map pixels
    y: Vec<f32>,
    a: Vec<f32>,
    b: Vec<f32>,
    a2: Vec<f32>,
    b2: Vec<f32>,
    subject: Vec<f32>,
    depth: Vec<f32>,
    grid: Vec<f32>, // [gy][gx][bin]
    clean: Option<([u32; 2], Vec<Slab>)>,
    lens: Option<([u32; 3], Option<lens::Layer>)>,
}

struct Maps<'a> {
    cut: &'a Cut,
    ev: Vec<f32>,
    bg: Option<lens::Layer>,
    glow: Option<(f32, [Vec<f32>; 3])>,
    sheen: Option<(f32, [Vec<f32>; 5])>,
}

const SLAB: usize = 192;
const EDGE: usize = 16;
const KNEE: f32 = 0.86;

fn cut(s: &Session, view: &View, key: [u32; 8], unveil: f32) -> Cut {
    let img = reframe(&s.src, view);
    let mut proxy = if view.plain { s.proxy.clone() } else { reduce(&img, PROXY) };
    let veil = s.veil.as_ref().filter(|_| unveil > 0.0).map(|(w, h, v)| {
        let v = v.each_ref().map(|v| remap(v, *w, *h, s.src.w, s.src.h, view, proxy.w, proxy.h).iter().map(|v| v * unveil).collect::<Vec<f32>>());
        for i in 0..proxy.w * proxy.h {
            let c = clear([0, 1, 2].map(|k| proxy.c[k][i]), [0, 1, 2].map(|k| v[k][i]));
            (0..3).for_each(|k| proxy.c[k][i] = c[k]);
        }
        v
    });
    let y = proxy.luma();
    let (pw, ph) = (proxy.w, proxy.h);
    let r = |f: f32| (((pw as f32 * f).round() as usize).max(1), ((ph as f32 * f).round() as usize).max(1));
    let (rx, ry) = r(12.0 / 256.0);
    let (a, b) = guided(&y, pw, ph, rx, ry, 0.008);
    let q = (pw.max(ph) as f32 * 0.010).round().max(1.0) as usize;
    let (a2, b2) = guided(&y, pw, ph, q, q, 0.0025);
    let place = |v: &[f32]| if v.is_empty() { Vec::new() } else { remap(v, s.proxy.w, s.proxy.h, s.src.w, s.src.h, view, pw, ph) };
    let mut grid = vec![0f32; GRID * GRID * BINS];
    for z in 0..BINS {
        let g = remap(&s.made.grid[z * GRID * GRID..(z + 1) * GRID * GRID], GRID, GRID, s.src.w, s.src.h, view, GRID, GRID);
        for i in 0..GRID * GRID {
            grid[i * BINS + z] = g[i];
        }
    }
    let span = s.src.w.max(s.src.h) as f32 / view.step().0 * pw as f32 / img.w as f32;
    Cut { key, shrink: view.step().0.max(1.0), rgb: proxy.c, span, w: pw, h: ph, subject: place(&s.subject), depth: place(&s.depth), img, y, a, b, a2, b2, grid, veil, clean: None, lens: None }
}

pub fn render(s: &mut Session, p: &P, edge: usize, deep: bool) -> Image {
    let view = View::new(s.src.w, s.src.h, p, edge);
    let key = [
        p.angle.to_bits(), p.upright.to_bits(), p.crop[0].to_bits(), p.crop[1].to_bits(), p.crop[2].to_bits(), p.crop[3].to_bits(),
        (edge as u32) << 1 | !s.depth.is_empty() as u32, p.glow.min(0.0).to_bits(),
    ];
    let slot = match edge {
        1..=400 => 0,
        401..=1000 => 1,
        _ => 2,
    };
    let mut c = match s.cut[slot].take() {
        Some(c) if c.key == key => c,
        _ => cut(s, &view, key, -p.glow.min(0.0)),
    };
    let im = render_cut(s, &mut c, p, deep);
    // keeping a full-size copy would double the memory held after an export
    if edge != 0 {
        s.cut[slot] = Some(c);
    }
    im
}

fn render_cut(s: &Session, c: &mut Cut, p: &P, deep: bool) -> Image {
    let (w, h) = (c.img.w, c.img.h);
    let shrink = c.shrink;
    let sigma = s.noise / shrink.min(4.0);
    let soft = if shrink > 1.3 { s.soft * 0.35 } else { s.soft };
    let look = color::look(p);
    let grain = (p.grain + look.grain * p.look_amount).clamp(0.0, 1.0);
    let like = s.manner(p);
    let table = bake(Some(&s.made.lut), LUT_N, p, like.as_ref());

    // previews keep their cleaned strips, exports process and drop one strip at a time
    let keep = w * h <= 4_000_000;
    let tag = [p.denoise.to_bits(), p.sharpen.to_bits()];
    let mut strips = match c.clean.take() {
        Some((t, v)) if t == tag => v,
        _ => Vec::new(),
    };
    let ready = !strips.is_empty();
    let ev = light(p, s, &c.subject, &c.y, c.w, c.h);
    let bg = if p.blur > 0.0 && (!c.depth.is_empty() || !c.subject.is_empty()) {
        let tag = [p.blur.to_bits(), p.focus[0].to_bits(), p.focus[1].to_bits()];
        match c.lens.take() {
            Some((t, v)) if t == tag => v,
            _ => lens::defocus(&c.img, &c.depth, &c.subject, s.subject_trust, c.w, c.h, p),
        }
    } else {
        None
    };
    let g = (p.glow.max(0.0) + look.glow * p.look_amount).clamp(0.0, 1.0);
    let glow = (g > 0.0).then(|| (0.42 * g, scatter(c)));
    let sheen = (p.sheen > 0.0).then(|| (p.sheen, surface(c)));
    let maps = Maps { cut: c, ev, bg, glow, sheen };
    let mut o8: Vec<u8> = Vec::new();
    let mut o16: Vec<u16> = Vec::new();
    if deep { o16.reserve_exact(w * h * 3) } else { o8.reserve_exact(w * h * 3) }
    let tile = if grain > 0.0 { grain_tile() } else { Vec::new() };
    let mut y0 = 0;
    while y0 < h {
        let y1 = (y0 + SLAB).min(h);
        let (t0, t1) = (y0.saturating_sub(EDGE), (y1 + EDGE).min(h));
        if !ready {
            let mut slab = load(&maps.cut.img, t0, t1);
            if let Some(v) = &maps.cut.veil {
                lift_veil(&mut slab, v, maps.cut, w, h, t0);
            }
            denoise(&mut slab, w, t1 - t0, sigma, p.denoise);
            sharpen(&mut slab, w, t1 - t0, sigma, soft, p.sharpen, shrink);
            if !keep {
                strips.clear();
            }
            strips.push(slab);
        }
        let slab = if keep { &strips[y0 / SLAB] } else { &strips[0] };
        develop(slab, w, h, t0, y0, y1, &maps, &table, s, p, |x, yy, c| {
            let mut c = c;
            if grain > 0.0 {
                let z = 2400.0 / w.max(h) as f32;
                let l = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
                let n = grain_at(&tile, x as f32 * z.max(0.35), yy as f32 * z.max(0.35)) * grain * 0.075 * (0.25 + 3.0 * l * (1.0 - l));
                c = c.map(|v| v + n);
            }
            if deep {
                o16.extend(c.iter().map(|v| (v.clamp(0.0, 1.0) * 65535.0 + 0.5) as u16));
            } else {
                // triangular dither hides banding in skies
                let d = dither(x, yy);
                o8.extend(c.iter().map(|v| (v.clamp(0.0, 1.0) * 255.0 + 0.5 + d).clamp(0.0, 255.0) as u8));
            }
        });
        y0 = y1;
    }
    let bg = maps.bg;
    if keep {
        c.clean = Some((tag, strips));
        c.lens = Some(([p.blur.to_bits(), p.focus[0].to_bits(), p.focus[1].to_bits()], bg));
    }
    Image { w, h, px: if deep { Px::U16(o16) } else { Px::U8(o8) } }
}

fn dither(x: usize, y: usize) -> f32 {
    // interleaved gradient noise, remapped to a triangle of +-0.5
    let n = (52.982_918 * ((0.067_110_56 * x as f32 + 0.005_837_15 * y as f32).fract())).fract();
    let t = 2.0 * n - 1.0;
    0.5 * t.signum() * (1.0 - (1.0 - t.abs()).max(0.0).sqrt())
}

const TILE: usize = 256;
fn grain_tile() -> Vec<f32> {
    let mut s = 0x9e37_79b9_7f4a_7c15u64;
    let mut u = || {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        (s >> 40) as f32 / (1u64 << 24) as f32
    };
    let raw: Vec<f32> = (0..TILE * TILE).map(|_| u() + u() + u() + u() - 2.0).collect();
    let mut t = vec![0f32; TILE * TILE];
    for y in 0..TILE {
        for x in 0..TILE {
            let at = |i: usize, j: usize| raw[(j % TILE) * TILE + i % TILE];
            let (l, r, a, b) = (x + TILE - 1, x + 1, y + TILE - 1, y + 1);
            t[y * TILE + x] = 0.75 * at(x, y) + 0.22 * (at(l, y) + at(r, y) + at(x, a) + at(x, b));
        }
    }
    t
}
fn grain_at(t: &[f32], x: f32, y: f32) -> f32 {
    let (i, j) = (x as usize, y as usize);
    let (u, v) = (x - i as f32, y - j as f32);
    let at = |i: usize, j: usize| t[(j % TILE) * TILE + i % TILE];
    let a = at(i, j) + (at(i + 1, j) - at(i, j)) * u;
    let b = at(i, j + 1) + (at(i + 1, j + 1) - at(i, j + 1)) * u;
    a + (b - a) * v
}

/// Where light lands that a mist filter or the film base throws sideways, in linear light.
fn scatter(c: &Cut) -> [Vec<f32>; 3] {
    let [r, g, b] = &c.rgb;
    // what reached full scale was brighter than the file can say
    let over: Vec<f32> = r.iter().zip(g).zip(b).map(|((r, g), b)| 1.0 + 2.0 * smooth((r + g + b) / 3.0, 0.90, 1.0)).collect();
    // long waves travel furthest through the film, so the wide part of the halo is a little warmer
    const FAR: [f32; 3] = [1.08, 1.0, 0.86];
    std::array::from_fn(|i| {
        let l: Vec<f32> = c.rgb[i].iter().zip(&over).map(|(v, o)| s2l(*v) * o).collect();
        let (near, far) = (blur(&l, c.w, c.h, 0.006 * c.span), blur(&l, c.w, c.h, 0.032 * c.span));
        near.iter().zip(&far).map(|(n, f)| 0.55 * n + 0.45 * f * FAR[i]).collect()
    })
}

/// The light that lamps, signs, flames and windows spread over what surrounds them, per channel and linear, in a small map.
/// The lens added it to the photo, so it can be taken off again. None when nothing glares.
fn veil(net: &Model, p: &Planes) -> Option<(usize, usize, [Vec<f32>; 3])> {
    const SIZE: usize = 192;
    let k = SIZE as f32 / p.w.max(p.h) as f32;
    let (w, h) = (((p.w as f32 * k).round() as usize).clamp(8, SIZE), ((p.h as f32 * k).round() as usize).clamp(8, SIZE));
    let small = p.c.each_ref().map(|c| scale(c, p.w, p.h, w, h));
    // the net looks at a square: what is missing is filled with the mirrored photo
    let turn = |i: usize, n: usize| if (i / n) % 2 == 0 { i % n } else { n - 1 - i % n };
    let data = small.iter().flat_map(|c| (0..SIZE * SIZE).map(move |i| (c[turn(i / SIZE, h) * w + turn(i % SIZE, w)] - 0.45) / 0.25)).collect();
    let out = net.run(vec![Tensor { shape: vec![1, 3, SIZE, SIZE], data }]);
    let d = &out.first().filter(|t| t.data.len() == 3 * SIZE * SIZE / 4)?.data;
    let (ow, oh, half) = (w.div_ceil(2), h.div_ceil(2), SIZE / 2);
    let map: [Vec<f32>; 3] = std::array::from_fn(|c| (0..ow * oh).map(|i| d[(c * half + i / ow) * half + i % ow].max(0.0).powi(2) * 1.7).collect()); // where unsure the net says too little
    map.iter().flatten().any(|v| *v > 0.004).then_some((ow, oh, map))
}

/// Takes the veil off one encoded colour. The lamp itself keeps its light and nothing falls below black. Next to the lamp,
/// where there is more veil than picture, at least the colour the lens gave it goes.
fn clear(c: [f32; 3], v: [f32; 3]) -> [f32; 3] {
    let k = 1.0 - smooth(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2], 0.80, 0.98);
    let low = v[0].min(v[1]).min(v[2]);
    std::array::from_fn(|i| {
        let d = k * low + (v[i] - low) * (0.4 + 0.6 * k);
        if d <= 1e-5 {
            return c[i];
        }
        let l = s2l(c[i]).max(1e-5);
        let q = d / l;
        l2s(l * (1.0 - q / (1.0 + q * q * q).cbrt()))
    })
}

fn lift_veil(s: &mut Slab, v: &[Vec<f32>; 3], c: &Cut, w: usize, h: usize, t0: usize) {
    for (j, ((l, u), q)) in s.l.chunks_exact_mut(w).zip(s.u.chunks_exact_mut(w)).zip(s.v.chunks_exact_mut(w)).enumerate() {
        let y = (t0 + j) as f32 + 0.5;
        for x in 0..w {
            let (fx, fy) = ((x as f32 + 0.5) * c.w as f32 / w as f32 - 0.5, y * c.h as f32 / h as f32 - 0.5);
            let far = [0, 1, 2].map(|k| bilinear(&v[k], c.w, c.h, fx, fy));
            if far[0] + far[1] + far[2] < 3e-5 {
                continue;
            }
            let (a, b) = (q[x] + l[x], u[x] + l[x]);
            let o = clear([a, l[x] - (0.2126 * q[x] + 0.0722 * u[x]) / 0.7152, b], far);
            l[x] = 0.2126 * o[0] + 0.7152 * o[1] + 0.0722 * o[2];
            u[x] = o[2] - l[x];
            q[x] = o[0] - l[x];
        }
    }
}

/// How full a colour is: 1/3 for grey, more for anything coloured. White light on top pulls it down.
fn fullness(l: [f32; 3]) -> (f32, f32) {
    let sum = l[0] + l[1] + l[2] + 1e-4;
    (l[0].max(l[1]).max(l[2]) / sum, sum)
}

/// Share of red and green in the colour once its white part is taken out.
fn hue(l: [f32; 3]) -> [f32; 2] {
    let low = l[0].min(l[1]).min(l[2]);
    let d = l[0] + l[1] + l[2] - 3.0 * low + 1e-3;
    [(l[0] - low) / d, (l[1] - low) / d]
}

/// The colour surfaces have around every place, told by their darker and fuller parts: fullness, how sure, light, hue.
fn surface(c: &Cut) -> [Vec<f32>; 5] {
    let n = c.w * c.h;
    let r = (c.w.min(c.h) / 24).max(4);
    let lin: Vec<[f32; 3]> = (0..n).map(|i| [0, 1, 2].map(|k| s2l(c.rgb[k][i]))).collect();
    let light: Vec<f32> = lin.iter().map(|l| (l[0] + l[1] + l[2]) / 3.0).collect();
    let near = boxf(&light, c.w, c.h, r, r);
    let mut own: [Vec<f32>; 4] = std::array::from_fn(|_| vec![0.0; n]);
    for i in 0..n {
        let f = fullness(lin[i]).0;
        let w = ((f - 0.36) / 0.06).clamp(0.0, 1.0) * (1.4 - light[i] / (near[i] + 1e-3)).clamp(0.02, 1.0) * (light[i] / 0.01).min(1.0);
        let h = hue(lin[i]);
        for (o, v) in own.iter_mut().zip([w, w * f, w * h[0], w * h[1]]) {
            o[i] = v;
        }
    }
    let [w, f, a, b] = own.map(|v| boxf(&v, c.w, c.h, r, r));
    let per = |v: Vec<f32>| v.iter().zip(&w).map(|(v, w)| v / (w + 1e-6)).collect::<Vec<f32>>();
    let (f, a, b) = (per(f), per(a), per(b));
    [f, w.iter().map(|w| (w / 0.12).min(1.0)).collect(), boxf(&light, c.w, c.h, 2 * r, 2 * r), a, b]
}

/// Takes the white reflection off a coloured surface, as a polarising filter would. `m` is what `surface` says here.
fn matte(c: [f32; 3], m: [f32; 5], amount: f32) -> [f32; 3] {
    let l = c.map(s2l);
    let (own, sum) = fullness(l);
    let full = own.max(m[0]);
    let low = l[0].min(l[1]).min(l[2]);
    let h = hue(l);
    let other = (h[0] - m[3]).abs() + (h[1] - m[4]).abs() + (h[0] + h[1] - m[3] - m[4]).abs();
    // only what is brighter than its surroundings and has their colour
    let k = amount * m[1] * ((sum / 3.0 / (m[2] + 1e-3) - 1.0) / 0.5).clamp(0.0, 1.0) * (1.0 - other / 0.5).clamp(0.0, 1.0);
    if k <= 0.0 || full < 0.35 {
        return c;
    }
    let white = ((full * sum - own * sum) / (3.0 * full - 1.0)).clamp(0.0, 0.92 * low);
    l.map(|v| l2s((v - k * white).max(0.0)))
}

/// EXIF style turn that stands the photo up, 1 unless it clearly lies on its side.
pub fn standing(im: &Image, net: &Model) -> u8 {
    const SIZE: usize = 112;
    let p = reduce(im, 2 * SIZE);
    let see = |mirror: bool| {
        let mut data = Vec::with_capacity(3 * SIZE * SIZE);
        for c in &p.c {
            let mut v = crate::filters::scale(c, p.w, p.h, SIZE, SIZE);
            if mirror {
                v.chunks_mut(SIZE).for_each(|r| r.reverse());
            }
            data.extend(v.iter().map(|v| (v - 0.45) / 0.25));
        }
        let o = net.run(vec![crate::nn::Tensor { shape: vec![1, 3, SIZE, SIZE], data }]);
        [o[0].data[0], o[0].data[1], o[0].data[2], o[0].data[3]]
    };
    // the mirror image has to agree; upside down is not believed, nobody holds a camera that way
    let (a, b) = (see(false), see(true));
    let (ccw, cw) = ((a[1] * b[3]).sqrt(), (a[3] * b[1]).sqrt());
    if ccw > SURE { 6 } else if cw > SURE { 8 } else { 1 }
}
const SURE: f32 = 0.90;

/// Light, in stops, that brings the lit part of a subject to where photographers leave it: read off 170 photos finished by one.
/// What is dark by nature stays dark, a dim face comes up, a bright one is held back.
pub fn well_lit(now: f32) -> f32 {
    let want = now + 0.12 * smooth(now, 0.10, 0.36) * (1.0 - smooth(now, 0.50, 0.70)) - 0.05 * smooth(now, 0.68, 0.88);
    2.4 * ((want + 0.055) / (now + 0.055)).log2()
}

/// Light direction a retoucher would add: lift the subject, quiet the surroundings, hold the corners.
fn light(p: &P, s: &Session, subject: &[f32], y: &[f32], w: usize, h: usize) -> Vec<f32> {
    let look = color::look(p);
    let mut ev = vec![0f32; w * h];
    // seen with the exposure it is given, so that a photo taken too dark is treated like the same one taken well
    let gain = exp2(p.exposure / 2.4);
    let y: Vec<f32> = y.iter().map(|v| ((v + 0.055) * gain - 0.055).clamp(0.0, 1.0)).collect();
    let y = &y[..];
    let (mut fx, mut fy) = (0.5f32, 0.5f32);
    let strength = p.subject * s.subject_trust;
    if !subject.is_empty() && s.subject_trust > 0.05 {
        let (mut n, mut m, mut on, mut off, mut sx, mut sy) = (1e-6f32, 1e-6f32, 0f32, 0f32, 0f32, 0f32);
        for j in 0..h {
            for i in 0..w {
                let k = j * w + i;
                let q = subject[k];
                n += q;
                m += 1.0 - q;
                on += q * y[k];
                off += (1.0 - q) * y[k];
                sx += q * i as f32;
                sy += q * j as f32;
            }
        }
        let (on, off) = (on / n, off / m);
        let t = s.subject_trust;
        fx += (sx / n / w as f32 - 0.5) * 0.8 * t;
        fy += (sy / n / h as f32 - 0.5) * 0.8 * t;
        if strength > 0.0 {
            // a dark subject on a bright ground needs light, a bright one only a calmer ground
            let against = smooth(off - on, 0.02, 0.30);
            let short = 2.4 * (0.50 / (on + 0.055)).log2();
            let lift = 0.16 + against * (0.25 + 0.19 * short.clamp(0.0, 2.0).powi(2));
            // the lit part of it, a face above a black coat, sets how far the light may go
            let mut tones = [0f32; 64];
            for k in 0..w * h {
                tones[((y[k] * 63.0) as usize).min(63)] += subject[k];
            }
            let mut left = 0.15 * n;
            let lit = (0..64).rev().find(|i| { left -= tones[*i]; left <= 0.0 }).unwrap_or(0) as f32 / 63.0;
            let lift = lift.min(well_lit(lit).max(0.0));
            // beside a dark subject the quiet ground itself would read as a glow around it
            let calm = (0.30 + 0.18 * smooth(off, 0.45, 0.8)) * (1.0 - 0.60 * against);
            // light follows the outline closely, the quiet around it fades in too slowly to be seen as a glow
            let edge = w.max(h) as f32;
            let near = blur(subject, w, h, edge * 0.008);
            let far = blur(subject, w, h, edge * 0.12);
            // bright patches at the border pull the eye out of the picture: printers burn them in
            let patch = blur(y, w, h, edge * 0.02);
            let soft = blur(y, w, h, edge * 0.008);
            let rim = 0.14 * w.min(h) as f32;
            for k in 0..w * h {
                // nothing outside the outline gets brighter: a thin dark edge goes unseen, a bright one does not
                let q = 0.9 * smooth(subject[k], 0.25, 0.85) + 0.1 * smooth(near[k], 0.5, 1.0);
                let ground = (1.0 - q) * (1.0 - (0.9 * far[k]).min(1.0));
                // paper white stays white
                let tone = smooth(y[k], 0.05, 0.4) * (1.0 - smooth(y[k], 0.70, 0.90));
                let (i, j) = (k % w, k / w);
                let side = 1.0 - smooth(i.min(w - 1 - i).min(j).min(h - 1 - j) as f32 / rim, 0.1, 1.0);
                let pull = side * smooth(patch[k] - on.max(off), 0.04, 0.28);
                // light only up to where a face is well lit: a black coat in the sum is no reason to bleach the skin above it
                let lift = lift.min(2.0 * (0.56 / (soft[k] + 0.02)).max(1.0).log2());
                ev[k] += strength * (lift * q - (calm + 0.30 * pull) * ground * tone);
            }
        }
    }
    let v = p.vignette + look.vignette * p.look_amount;
    if v != 0.0 {
        let (cx, cy) = (fx * w as f32, fy * h as f32);
        let d = 1.0 / (0.5 * ((w * w + h * h) as f32).sqrt());
        for j in 0..h {
            for i in 0..w {
                let r = (((i as f32 - cx) * d).powi(2) + ((j as f32 - cy) * d).powi(2)).sqrt();
                let k = j * w + i;
                let white = if v > 0.0 { 1.0 - 0.8 * smooth(y[k], 0.78, 0.96) } else { 1.0 };
                ev[k] -= v * 1.15 * smooth(r, 0.35, 1.25) * white;
            }
        }
    }
    ev
}

/// Y, Cb-like, Cr-like planes of rows t0..t1
struct Slab {
    l: Vec<f32>,
    u: Vec<f32>,
    v: Vec<f32>,
}

fn load(im: &Image, t0: usize, t1: usize) -> Slab {
    let w = im.w;
    let n = w * (t1 - t0);
    let mut s = Slab { l: vec![0.0; n], u: vec![0.0; n], v: vec![0.0; n] };
    for (j, y) in (t0..t1).enumerate() {
        let k = j * w..(j + 1) * w;
        let (r, g, b) = (&mut s.l[k.clone()], &mut s.u[k.clone()], &mut s.v[k]);
        im.row(y, r, g, b);
        for ((r, g), b) in r.iter_mut().zip(g).zip(b) {
            let l = 0.2126 * *r + 0.7152 * *g + 0.0722 * *b;
            *g = *b - l;
            *b = *r - l;
            *r = l;
        }
    }
    s
}

fn denoise(s: &mut Slab, w: usize, h: usize, sigma: f32, amount: f32) {
    let k = amount * smooth(sigma, 0.0022, 0.0075);
    if k < 0.02 || h < 4 || w < 12 {
        return;
    }
    // sensor noise is stronger in the shadows after gamma encoding
    let sig: Vec<f32> = s.l.iter().map(|l| sigma * (1.45 - 0.75 * l)).collect();
    let keep = s.l.clone();
    let mut l = s.l.clone();
    nlm(&mut l, &mut s.u, &mut s.v, &sig, w, h, 0.55 + 0.75 * k.min(1.2));
    chroma(&mut s.u, &mut s.v, &l, w, h, 0.03 + 2.5 * sigma, 0.006 + 2.2 * sigma);
    // leave a trace of the original texture so surfaces never look like plastic
    let q = (0.90 * k).min(0.94);
    for ((o, a), b) in s.l.iter_mut().zip(&keep).zip(&l) {
        *o = a + (b - a) * q;
    }
}

fn sharpen(s: &mut Slab, w: usize, h: usize, sigma: f32, soft: f32, amount: f32, shrink: f32) {
    if amount <= 0.0 || w < 4 || h < 4 {
        return;
    }
    let g1 = binomial(&s.l, w, h);
    let g2 = binomial(&binomial(&g1, w, h), w, h);
    let after = sigma * 0.35;
    let (lo, hi) = (0.004 + 1.6 * after, 0.016 + 4.5 * after);
    let k1 = amount * (0.55 + 1.15 * soft) * if shrink > 1.3 { 0.8 } else { 1.0 };
    let k2 = amount * (0.20 + 0.95 * soft);
    let src = s.l.clone();
    for y in 0..h {
        let (a, b, c) = (y.saturating_sub(1) * w, y * w, (y + 1).min(h - 1) * w);
        for x in 0..w {
            let i = b + x;
            let f = src[i] - g1[i];
            let m = g1[i] - g2[i];
            let e = (0.5 * f.abs() + m.abs()).max((g1[i] - g2[i]).abs());
            let gate = smooth(e, lo, hi) * smooth(src[i], 0.02, 0.14);
            let d = gate * (k1 * f + k2 * m);
            // stay inside the neighbourhood range plus a sliver, which rules out halos
            let (l, r) = (x.saturating_sub(1), (x + 1).min(w - 1));
            let n = [src[a + l], src[a + x], src[a + r], src[b + l], src[b + r], src[c + l], src[c + x], src[c + r]];
            let (mut mn, mut mx) = (src[i], src[i]);
            for v in n {
                mn = mn.min(v);
                mx = mx.max(v);
            }
            let room = 0.10 * (mx - mn);
            s.l[i] = (src[i] + d).clamp(mn - room, mx + room);
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn develop(
    s: &Slab, w: usize, h: usize, t0: usize, y0: usize, y1: usize, m: &Maps, table: &[[f32; 4]], ses: &Session, p: &P,
    mut put: impl FnMut(usize, usize, [f32; 3]),
) {
    const G: f32 = 1.0 / 2.4;
    let wb: [f32; 3] = std::array::from_fn(|i| (ses.made.wb[i] * p.strength * G).exp());
    let (mw, mh) = (m.cut.w, m.cut.h);
    let c = m.cut;
    // horizontal interpolation positions into the maps
    let hx: Vec<(usize, usize, f32)> = (0..w)
        .map(|x| {
            let f = ((x as f32 + 0.5) * mw as f32 / w as f32 - 0.5).clamp(0.0, (mw - 1) as f32);
            let i = f as usize;
            (i, (i + 1).min(mw - 1), f - i as f32)
        })
        .collect();
    let gx: Vec<(usize, usize, f32)> = (0..w)
        .map(|x| {
            let f = ((x as f32 + 0.5) * GRID as f32 / w as f32 - 0.5).clamp(0.0, (GRID - 1) as f32);
            let i = f as usize;
            (i, (i + 1).min(GRID - 1), f - i as f32)
        })
        .collect();
    // where the photo was blown out completely the paper shows, whatever the surroundings needed
    let paper = l2s(exp2(p.exposure.min(0.0) + 0.9 * p.highlights.min(0.0)).min(1.0));
    let hold = 0.95 * p.strength.min(1.0);
    let mut rows = vec![vec![0f32; mw]; 5];
    let mut col = vec![[0f32; BINS + 1]; GRID];
    let mut line = vec![[0f32; 4]; w]; // base, base2, ev
    let mut skin = vec![vec![0f32; mw]; if m.sheen.is_some() { 5 } else { 0 }];
    let mut mist = vec![vec![0f32; mw]; if m.glow.is_some() { 3 } else { 0 }];
    for y in y0..y1 {
        let f = ((y as f32 + 0.5) * mh as f32 / h as f32 - 0.5).clamp(0.0, (mh - 1) as f32);
        let (j, v) = (f as usize, f.fract());
        let j1 = (j + 1).min(mh - 1);
        for (o, q) in rows.iter_mut().zip([&c.a, &c.b, &c.a2, &c.b2, &m.ev]) {
            for ((o, a), b) in o.iter_mut().zip(&q[j * mw..(j + 1) * mw]).zip(&q[j1 * mw..(j1 + 1) * mw]) {
                *o = a + (b - a) * v;
            }
        }
        if let Some((_, g)) = &m.sheen {
            for (o, q) in skin.iter_mut().zip(g) {
                for ((o, a), b) in o.iter_mut().zip(&q[j * mw..(j + 1) * mw]).zip(&q[j1 * mw..(j1 + 1) * mw]) {
                    *o = a + (b - a) * v;
                }
            }
        }
        if let Some((_, g)) = &m.glow {
            for (o, q) in mist.iter_mut().zip(g) {
                for ((o, a), b) in o.iter_mut().zip(&q[j * mw..(j + 1) * mw]).zip(&q[j1 * mw..(j1 + 1) * mw]) {
                    *o = a + (b - a) * v;
                }
            }
        }
        let f = ((y as f32 + 0.5) * GRID as f32 / h as f32 - 0.5).clamp(0.0, (GRID - 1) as f32);
        let (gj, gv) = (f as usize, f.fract());
        let gj1 = (gj + 1).min(GRID - 1);
        for (i, o) in col.iter_mut().enumerate() {
            for z in 0..BINS {
                let a = c.grid[(gj * GRID + i) * BINS + z];
                let b = c.grid[(gj1 * GRID + i) * BINS + z];
                o[z] = a + (b - a) * gv;
            }
            o[BINS] = o[BINS - 1];
        }
        let k = (y - t0) * w;
        let (l, u, vv) = (&s.l[k..k + w], &s.u[k..k + w], &s.v[k..k + w]);
        for x in 0..w {
            let (i, i1, t) = hx[x];
            let li = |r: &Vec<f32>| r[i] + (r[i1] - r[i]) * t;
            let base = li(&rows[0]) * l[x] + li(&rows[1]);
            let base2 = li(&rows[2]) * l[x] + li(&rows[3]);
            let e = li(&rows[4]);
            let z = base.clamp(0.0, 1.0) * (BINS - 1) as f32;
            let b0 = z as usize;
            let zt = z - b0 as f32;
            let (g0, g1, gt) = gx[x];
            let c0 = col[g0][b0] + (col[g0][b0 + 1] - col[g0][b0]) * zt;
            let c1 = col[g1][b0] + (col[g1][b0 + 1] - col[g1][b0]) * zt;
            // a moderate brightening is careful with highlights, what goes beyond it is taken literally
            let careful = p.exposure.clamp(0.0, 0.6);
            let mut ev = (c0 + (c1 - c0) * gt) * p.strength + e + careful;
            // light may be added only until bright areas, or their strongest colour, approach paper white
            let full = base + 0.8 * vv[x].max(u[x]).max(0.0);
            if ev > 0.0 && full > 0.4 {
                let room = ((0.945 / full).log2() * 2.4).max(0.02);
                let q = ev / room;
                ev /= (1.0 + q * q * q * q).sqrt().sqrt();
            }
            ev += p.exposure - careful;
            ev += p.shadows * 1.1 * (1.0 - smooth(base, 0.12, 0.62)) * smooth(base, 0.0, 0.06).max(0.35);
            ev += p.highlights * 0.9 * smooth(base, 0.45, 0.92);
            line[x] = [base, base2, ev, 0.0];
        }
        for x in 0..w {
            let [base, base2, ev, _] = line[x];
            let l0 = l[x];
            // medium-scale structure, the part of contrast the eye reads as depth
            let mid = base2 - base;
            let clar = p.clarity * 0.85 * mid * (1.0 - smooth(mid.abs(), 0.10, 0.30)) * smooth(l0, 0.03, 0.2) * (1.0 - smooth(l0, 0.88, 1.0));
            // tone curves flatten near white, so texture there gets the difference back
            let lace = (l0 - base) * 0.55 * p.strength.min(1.0) * smooth(base, 0.70, 0.90);
            let l1 = (l0 + clar + lace).max(0.0);
            let k = if l0 > 1e-3 { (l1 / l0).clamp(0.5, 2.0) } else { 1.0 };
            let (cb, cr) = (u[x], vv[x]);
            let mut c = [cr + l0, l0 - (0.2126 * cr + 0.0722 * cb) / 0.7152, cb + l0];
            c = c.map(|v| (v * k).clamp(0.0, 1.0));
            if let Some(bg) = &m.bg {
                c = bg.mix(c, x, y, w, h);
            }
            if let Some((k, _)) = &m.sheen {
                let (i, i1, t) = hx[x];
                c = matte(c, std::array::from_fn(|n| skin[n][i] + (skin[n][i1] - skin[n][i]) * t), *k);
            }
            if let Some((k, _)) = &m.glow {
                let (i, i1, t) = hx[x];
                let far: [f32; 3] = std::array::from_fn(|n| mist[n][i] + (mist[n][i1] - mist[n][i]) * t);
                // haze from ordinary surroundings is held back so that blacks stay black
                let lit = 0.25 + 0.75 * smooth(0.2126 * far[0] + 0.7152 * far[1] + 0.0722 * far[2], 0.12, 0.60);
                for n in 0..3 {
                    let e = s2l(c[n]);
                    let d = far[n] - e;
                    c[n] = l2s((e + k * d * if d > 0.0 { lit } else { 0.6 }).min(1.0));
                }
            }
            let g = exp2(ev * G);
            let mut o = [0f32; 3];
            for i in 0..3 {
                let gi = g * wb[i];
                let e = c[i];
                // exposure in linear light, written directly for encoded values
                let v = if e > 0.045 && gi * (e + 0.055) > 0.1 {
                    (e + 0.055) * gi - 0.055
                } else {
                    l2s(s2l(e) * gi.powf(2.4))
                };
                o[i] = if v <= KNEE {
                    v
                } else {
                    // white pushed to `top` lands on 1; with no added light this is the identity
                    let top = if gi > 1.0 { 1.055 * gi - 0.055 } else { 1.0 };
                    let m = ((top - KNEE) / (1.0 - KNEE)).max(1.0);
                    let q = (v - KNEE) / (1.0 - KNEE);
                    KNEE + (1.0 - KNEE) * q * (1.0 + q / (m * m)) / (1.0 + q)
                };
            }
            let blown = c[0].min(c[1]).min(c[2]);
            if blown > 0.92 {
                let q = hold * smooth(blown, 0.92, 1.0);
                o = o.map(|v| v + q * (paper - v).max(0.0));
            }
            put(x, y, look_up(table, o[0], o[1], o[2]));
        }
    }
}
