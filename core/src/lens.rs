//! Optional shallow depth of field. A disc-shaped aperture is integrated in linear light and
//! weighted by each pixel's own defocus, so a sharp subject never smears into its background.

use crate::engine::{bilinear, reduce};
use crate::filters::*;
use crate::io::Image;
use crate::P;

const WORK: usize = 1600;

pub struct Layer {
    w: usize,
    h: usize,
    c: [Vec<f32>; 3], // blurred, encoded
    t: Vec<f32>,      // 0 keep the sharp pixel, 1 use the blurred layer
}

impl Layer {
    pub fn mix(&self, c: [f32; 3], x: usize, y: usize, w: usize, h: usize) -> [f32; 3] {
        let fx = (x as f32 + 0.5) * self.w as f32 / w as f32 - 0.5;
        let fy = (y as f32 + 0.5) * self.h as f32 / h as f32 - 0.5;
        let t = bilinear(&self.t, self.w, self.h, fx, fy);
        if t < 0.004 {
            return c;
        }
        std::array::from_fn(|i| c[i] + (bilinear(&self.c[i], self.w, self.h, fx, fy) - c[i]) * t)
    }
}

/// Defocus per proxy pixel, 0 in focus .. 1 fully open.
fn circle(depth: &[f32], subject: &[f32], trust: f32, w: usize, h: usize, p: &P) -> Vec<f32> {
    let point = (p.focus[0] >= 0.0 && p.focus[1] >= 0.0)
        .then(|| (p.focus[0].min(1.0) * (w - 1) as f32, p.focus[1].min(1.0) * (h - 1) as f32));
    let masked = !subject.is_empty() && trust > 0.25;
    // does the tapped point belong to the detected subject?
    let use_mask = masked && point.map_or(true, |(x, y)| bilinear(subject, w, h, x, y) > 0.5);
    if depth.is_empty() {
        if !use_mask {
            return vec![0.0; w * h];
        }
        // without a depth map assume a floor rising to a distant wall
        let mut foot = 0;
        for y in 0..h {
            if subject[y * w..(y + 1) * w].iter().filter(|v| **v > 0.6).count() > w / 60 {
                foot = y;
            }
        }
        return (0..w * h)
            .map(|k| {
                let up = (foot as f32 - (k / w) as f32) / h as f32;
                (1.0 - smooth(subject[k], 0.15, 0.75)) * (0.25 + 0.75 * smooth(up.abs(), 0.02, 0.35))
            })
            .collect();
    }
    let mut v: Vec<f32> = if use_mask {
        (0..w * h).filter(|&k| subject[k] > 0.75).map(|k| depth[k]).collect()
    } else {
        let (x, y) = point.unwrap_or(((w / 2) as f32, (h / 2) as f32));
        let r = (w.min(h) / 24).max(2) as isize;
        let mut v = Vec::new();
        for j in -r..=r {
            for i in -r..=r {
                let (a, b) = (x as isize + i, y as isize + j);
                if a >= 0 && b >= 0 && a < w as isize && b < h as isize {
                    v.push(depth[b as usize * w + a as usize]);
                }
            }
        }
        v
    };
    if v.is_empty() {
        return vec![0.0; w * h];
    }
    v.sort_by(|a, b| a.total_cmp(b));
    let n = v.len();
    let (near, far) = (v[n * 9 / 10], v[n / 8]);
    (0..w * h)
        .map(|k| {
            let d = depth[k];
            let back = smooth(far - d, 0.02, 0.42);
            let front = 0.8 * smooth(d - near, 0.05, 0.40);
            let c = back.max(front);
            if use_mask {
                // Trust the mask inside the subject and near its outline, depth everywhere else.
                c * (1.0 - smooth(subject[k], 0.25, 0.80))
            } else {
                c
            }
        })
        .collect()
}

/// Weighted disc average of premultiplied planes [r*q, g*q, b*q, q].
fn disc(src: &[Vec<f32>; 4], w: usize, h: usize, r: f32) -> [Vec<f32>; 4] {
    let ri = r.ceil() as isize;
    let mut out: [Vec<f32>; 4] = std::array::from_fn(|_| vec![0f32; w * h]);
    let spans: Vec<(isize, f32)> = (-ri..=ri)
        .map(|d| (d, (r * r - (d * d) as f32).max(0.0).sqrt()))
        .filter(|s| s.1 > 0.0 || s.0 == 0)
        .collect();
    let mut sum = vec![0f32; w + 1];
    for (s, o) in src.iter().zip(out.iter_mut()) {
        for y in 0..h {
            let mut acc = 0f64;
            for x in 0..w {
                sum[x] = acc as f32;
                acc += s[y * w + x] as f64;
            }
            sum[w] = acc as f32;
            for &(d, half) in &spans {
                let t = y as isize + d;
                if t < 0 || t >= h as isize {
                    continue;
                }
                let m = half as usize;
                let edge = half - m as f32;
                let row = &s[y * w..(y + 1) * w];
                let dst = &mut o[t as usize * w..(t as usize + 1) * w];
                for (x, v) in dst.iter_mut().enumerate() {
                    let a = x.saturating_sub(m);
                    let b = (x + m + 1).min(w);
                    let mut q = sum[b] - sum[a];
                    if a > 0 {
                        q += row[a - 1] * edge;
                    }
                    if b < w {
                        q += row[b] * edge;
                    }
                    *v += q;
                }
            }
        }
    }
    out
}

pub fn defocus(img: &Image, depth: &[f32], subject: &[f32], trust: f32, pw: usize, ph: usize, p: &P) -> Option<Layer> {
    let coc = circle(depth, subject, trust, pw, ph, p);
    if coc.iter().cloned().fold(0.0, f32::max) < 0.05 {
        return None;
    }
    let s = reduce(img, WORK);
    let (w, h) = (s.w, s.h);
    let coc = scale(&coc, pw, ph, w, h);
    let top = p.blur.clamp(0.0, 1.0) * w.max(h) as f32 * 0.020;
    let lin: [Vec<f32>; 3] = std::array::from_fn(|i| s.c[i].iter().map(|v| s2l(*v)).collect());
    let y = s.luma();
    let levels = [0.16f32, 0.36, 0.66, 1.0];
    let mut acc: [Vec<f32>; 3] = std::array::from_fn(|i| lin[i].clone());
    let mut prev = 0.0;
    for q in levels {
        let r = (q * top).max(0.7);
        let mut pre: [Vec<f32>; 4] = std::array::from_fn(|_| vec![0f32; w * h]);
        for k in 0..w * h {
            // bright points dominate the disc, as they do through a wide aperture
            let hot = smooth(y[k], 0.80, 1.0);
            let m = (coc[k] / q).min(1.0).powi(2) * (1.0 + 7.0 * hot * hot) + 1e-4;
            for i in 0..3 {
                pre[i][k] = lin[i][k] * m;
            }
            pre[3][k] = m;
        }
        let b = disc(&pre, w, h, r);
        for k in 0..w * h {
            let t = ((coc[k] - prev) / (q - prev)).clamp(0.0, 1.0);
            if t > 0.0 {
                let n = 1.0 / b[3][k].max(1e-9);
                for i in 0..3 {
                    acc[i][k] += (b[i][k] * n - acc[i][k]) * t;
                }
            }
        }
        prev = q;
    }
    let full = img.w.max(img.h) as f32 / w.max(h) as f32;
    let t = coc.iter().map(|c| smooth(c * top, 0.15 + 0.25 * (full - 1.0).min(1.5), 0.8 + 0.8 * (full - 1.0).min(1.5))).collect();
    let c = acc.map(|a| a.into_iter().map(l2s).collect());
    Some(Layer { w, h, c, t })
}
