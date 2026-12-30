//! Framing: where to cut the photo so that it looks considered.
//!
//! A small network trained on how finished photos are framed judges candidate frames. Rules that
//! every photographer keeps to are applied on top: never cut into the subject, never leave it
//! touching a new edge, give up picture only for a clear gain.

use crate::engine::{Models, Planes, Session, View};
use crate::filters::scale;
use crate::nn::{Model, Tensor};
use crate::P;

const SIZE: usize = 112;
const EDGE: usize = 288;

struct Scene<'a> {
    net: &'a Model,
    p: Planes,
    sum: Vec<f64>, // summed area table of the subject, (w + 1) x (h + 1)
    trust: f32,
}

type Rect = [f32; 4];

impl Scene<'_> {
    fn judge(&self, r: Rect) -> f32 {
        let (w, h) = (self.p.w, self.p.h);
        let at = |v: f32, n: usize| ((v * n as f32).round() as usize).min(n);
        let (x0, y0) = (at(r[0], w).min(w - 8), at(r[1], h).min(h - 8));
        let (x1, y1) = (at(r[2], w).max(x0 + 8), at(r[3], h).max(y0 + 8));
        let mut data = Vec::with_capacity(3 * SIZE * SIZE);
        for c in &self.p.c {
            let part: Vec<f32> = (y0..y1).flat_map(|y| c[y * w + x0..y * w + x1].iter().cloned()).collect();
            data.extend(scale(&part, x1 - x0, y1 - y0, SIZE, SIZE).iter().map(|v| (v - 0.45) / 0.25));
        }
        self.net.run(vec![Tensor { shape: vec![1, 3, SIZE, SIZE], data }])[0].data[0]
    }
    fn mass(&self, r: Rect) -> f32 {
        let (w, h) = (self.p.w, self.p.h);
        let at = |v: f32, n: usize| ((v * n as f32).round() as usize).min(n);
        let (x0, y0, x1, y1) = (at(r[0], w), at(r[1], h), at(r[2], w), at(r[3], h));
        let s = |x: usize, y: usize| self.sum[y * (w + 1) + x];
        (s(x1, y1) - s(x0, y1) - s(x1, y0) + s(x0, y0)) as f32
    }
    /// What the rules take away from the judge's opinion.
    fn cost(&self, r: Rect, widest: f32) -> f32 {
        let area = (r[2] - r[0]) * (r[3] - r[1]) / widest;
        let mut cost = 1.1 * (1.0 - area) + 2.5 * (0.62 - area).max(0.0);
        let all = self.mass([0.0, 0.0, 1.0, 1.0]);
        if self.trust > 0.05 && all > 1.0 {
            let lost = 1.0 - self.mass(r) / all;
            // room between the subject and every new edge
            let g = 0.025;
            let tight = [r[0] + g * (r[0] > 0.001) as u8 as f32, r[1] + g * (r[1] > 0.001) as u8 as f32, r[2] - g * (r[2] < 0.999) as u8 as f32, r[3] - g * (r[3] < 0.999) as u8 as f32];
            let near = 1.0 - self.mass(tight) / all - lost;
            cost += self.trust * (24.0 * lost + 8.0 * near.max(0.0));
        }
        cost
    }
}

/// Best frame for the photo as turned by `p`. `ratio` is width / height, 0 keeps the photo's shape.
/// Returns the crop, how much better than the widest frame it is judged to be, and a mark that compares frames of any shape.
pub fn compose(s: &Session, m: &Models, p: &P, ratio: f32) -> Option<(Rect, f32, f32)> {
    let net = m.frame.as_ref()?;
    let (pw, ph) = (s.proxy.w, s.proxy.h);
    let whole = P { crop: [0.0, 0.0, 1.0, 1.0], ..*p };
    let v = View::new(pw, ph, &whole, EDGE);
    let small = s.proxy.resized(v.w.max(16), v.h.max(16));
    let place = |c: &[f32], w: usize, h: usize| crate::engine::remap(c, w, h, pw, ph, &v, v.w, v.h);
    let frame = Planes { w: v.w, h: v.h, c: std::array::from_fn(|i| place(&small.c[i], small.w, small.h)) };
    let subject = if s.subject.is_empty() { vec![0.0; v.w * v.h] } else { place(&s.subject, pw, ph) };
    let mut sum = vec![0f64; (v.w + 1) * (v.h + 1)];
    for y in 0..v.h {
        let mut line = 0.0;
        for x in 0..v.w {
            let q = subject[y * v.w + x];
            line += (q * q) as f64;
            sum[(y + 1) * (v.w + 1) + x + 1] = sum[y * (v.w + 1) + x + 1] + line;
        }
    }
    let scene = Scene { net, p: frame, sum, trust: s.subject_trust };
    let own = v.w as f32 / v.h as f32;
    let r = if ratio > 0.0 { ratio } else { own };
    let (bw, bh) = ((r / own).min(1.0), (own / r).min(1.0));
    let widest = bw * bh;
    let rect = |k: f32, x: f32, y: f32| {
        let (w, h) = (bw * k, bh * k);
        let (x, y) = (x.clamp(0.0, 1.0) * (1.0 - w), y.clamp(0.0, 1.0) * (1.0 - h));
        [x, y, x + w, y + h]
    };
    let mut seen: Vec<([f32; 3], f32)> = Vec::new();
    let mut plan: Vec<([f32; 3], f32)> = Vec::new();
    for k in [1.0f32, 0.92, 0.84, 0.76, 0.68] {
        let steps = |room: f32| if room < 0.015 { vec![0.5] } else if room < 0.12 { vec![0.0, 0.5, 1.0] } else { vec![0.0, 0.25, 0.5, 0.75, 1.0] };
        for y in steps(1.0 - bh * k) {
            for x in steps(1.0 - bw * k) {
                plan.push(([k, x, y], scene.cost(rect(k, x, y), widest)));
            }
        }
    }
    // frames that already break a rule are not worth a look
    plan.sort_by(|a, b| a.1.total_cmp(&b.1));
    let floor = plan[0].1;
    plan.retain(|t| t.1 < floor + 2.5);
    plan.truncate(44);
    for (t, cost) in plan {
        seen.push((t, scene.judge(rect(t[0], t[1], t[2])) - cost));
    }
    let top = |seen: &[([f32; 3], f32)]| seen.iter().cloned().fold(([1.0, 0.5, 0.5], f32::MIN), |a, b| if b.1 > a.1 { b } else { a });
    for d in [0.12f32, 0.06] {
        let (b, _) = top(&seen);
        for t in [[b[0], b[1] - d, b[2]], [b[0], b[1] + d, b[2]], [b[0], b[1], b[2] - d], [b[0], b[1], b[2] + d], [b[0] - d / 3.0, b[1], b[2]], [b[0] + d / 3.0, b[1], b[2]]] {
            let t = [t[0].clamp(0.6, 1.0), t[1].clamp(0.0, 1.0), t[2].clamp(0.0, 1.0)];
            let q = rect(t[0], t[1], t[2]);
            seen.push((t, scene.judge(q) - scene.cost(q, widest)));
        }
    }
    let base = seen.iter().filter(|t| t.0[0] == 1.0).map(|t| t.1).fold(f32::MIN, f32::max);
    let (b, v) = top(&seen);
    let best = rect(b[0], b[1], b[2]);
    Some((best, v - base.max(-99.0), v + scene.cost(best, widest) - scene.cost(best, 1.0)))
}
