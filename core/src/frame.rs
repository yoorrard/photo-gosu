//! Framing: where to cut the photo so that it looks considered.
//!
//! A small network trained on how finished photos are framed judges candidate frames. Rules that
//! every photographer keeps to are applied on top: never cut into the subject, never leave it
//! touching a new edge, give up picture only for a clear gain.

use crate::engine::{Models, Planes, Session, View};
use crate::filters::{scale, smooth};
use crate::nn::{Model, Tensor};
use crate::P;

const SIZE: usize = 112;
const EDGE: usize = 288;
type Rect = [f32; 4];
const MIN: f32 = 0.55; // the closest crop, as a share of the widest one's sides
const WHOLE: Rect = [0.0, 0.0, 1.0, 1.0];

struct Scene<'a> {
    net: &'a Model,
    p: Planes,
    sum: Vec<f64>, // summed area table of the subject, (w + 1) x (h + 1)
    trust: f32,
    held: [bool; 4], // sides where the photo itself already cuts the subject
    loose: f32,      // 0 the photo is framed with care .. 1 taken in passing
    body: Option<Rect>, // what the subject spans
}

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
    /// Share of the subject left of, above, right of and below a frame.
    fn beyond(&self, r: Rect) -> [f32; 4] {
        let all = self.mass(WHOLE).max(1e-6);
        [[0.0, 0.0, r[0], 1.0], [0.0, 0.0, 1.0, r[1]], [r[2], 0.0, 1.0, 1.0], [0.0, r[3], 1.0, 1.0]].map(|q| self.mass(q) / all)
    }
    /// How much of the frame belongs to the subject: lost in the picture at 0, well present from 1.
    fn presence(&self, r: Rect) -> f32 {
        let size = ((r[2] - r[0]) * (r[3] - r[1]) * (self.p.w * self.p.h) as f32).max(1.0);
        smooth(self.mass(r) / size, 0.03, 0.32)
    }
    /// What the rules take away from the judge's opinion.
    fn cost(&self, r: Rect, widest: f32) -> f32 {
        let area = (r[2] - r[0]) * (r[3] - r[1]) / widest;
        let mut cost = 1.1 * (1.0 - area) + 2.5 * (1.0 - 0.6 * self.loose) * (0.62 - area).max(0.0);
        // enough of the photo has to be left to print it
        cost += 12.0 * (0.30 - area * widest).max(0.0);
        if self.trust > 0.05 && self.mass(WHOLE) > 1.0 {
            // room between the subject and every new edge
            let g = 0.025;
            let tight = [r[0] + g * (r[0] > 0.001) as u8 as f32, r[1] + g * (r[1] > 0.001) as u8 as f32, r[2] - g * (r[2] < 0.999) as u8 as f32, r[3] - g * (r[3] < 0.999) as u8 as f32];
            let (lost, near) = (self.beyond(r), self.beyond(tight));
            for i in 0..4 {
                let close = (near[i] - lost[i]).max(0.0);
                // a figure that already runs out of the picture may be cut a little higher, as for a half-length portrait
                cost += self.trust * if self.held[i] { 2.0 * lost[i] + 40.0 * (lost[i] - 0.25).max(0.0) } else { 24.0 * lost[i] + 8.0 * close };
            }
            // in a photo taken in passing the subject is lost among things that do not matter: go closer
            cost -= 4.5 * self.loose * self.trust * (self.presence(r) - self.presence(WHOLE)).max(0.0);
        }
        cost
    }
}

/// The photo as turned by `p`, with everything the judge and the rules need to know about it.
fn scene<'a>(s: &Session, m: &'a Models, p: &P) -> Option<Scene<'a>> {
    let net = m.frame.as_ref()?;
    let (pw, ph) = (s.proxy.w, s.proxy.h);
    let whole = P { crop: WHOLE, ..*p };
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
    let mut c = Scene { net, p: frame, sum, trust: s.subject_trust, held: [false; 4], loose: 0.0, body: None };
    c.loose = 1.0 - smooth(c.judge(WHOLE), -1.0, 2.0);
    let all = c.mass(WHOLE);
    if c.trust > 0.5 && all > 1.0 {
        // the outermost strip of a side is full of subject where the photo cuts it
        let e = 0.02;
        c.held = [[0.0, 0.0, e, 1.0], [0.0, 0.0, 1.0, e], [1.0 - e, 0.0, 1.0, 1.0], [0.0, 1.0 - e, 1.0, 1.0]].map(|q| c.mass(q) / all > 0.5 * e);
        let find = |f: &dyn Fn(f32) -> f32, part: f32| (0..=100).map(|i| i as f32 / 100.0).find(|t| f(*t) / all > part).unwrap_or(1.0);
        let (x, y) = (|t: f32| c.mass([0.0, 0.0, t, 1.0]), |t: f32| c.mass([0.0, 0.0, 1.0, t]));
        c.body = Some([find(&x, 0.015), find(&y, 0.015), find(&x, 0.985), find(&y, 0.985)]);
    }
    Some(c)
}

impl Scene<'_> {
    /// Best frame of one shape: crop, how much better than the widest frame it is judged to be, and a mark that compares frames of any shape.
    fn best(&self, ratio: f32) -> (Rect, f32, f32) {
        let own = self.p.w as f32 / self.p.h as f32;
        let r = if ratio > 0.0 { ratio } else { own };
        let (bw, bh) = ((r / own).min(1.0), (own / r).min(1.0));
        let widest = bw * bh;
        let rect = |[k, x, y]: [f32; 3]| {
            let (w, h) = (bw * k, bh * k);
            let (x, y) = (x.clamp(0.0, 1.0) * (1.0 - w), y.clamp(0.0, 1.0) * (1.0 - h));
            [x, y, x + w, y + h]
        };
        let mut plan: Vec<([f32; 3], f32)> = Vec::new();
        for k in [1.0f32, 0.92, 0.84, 0.76, 0.68] {
            let steps = |room: f32| if room < 0.015 { vec![0.5] } else if room < 0.12 { vec![0.0, 0.5, 1.0] } else { vec![0.0, 0.25, 0.5, 0.75, 1.0] };
            for y in steps(1.0 - bh * k) {
                for x in steps(1.0 - bw * k) {
                    plan.push(([k, x, y], self.cost(rect([k, x, y]), widest)));
                }
            }
        }
        // frames that already break a rule are not worth a look
        plan.sort_by(|a, b| a.1.total_cmp(&b.1));
        let floor = plan[0].1;
        plan.retain(|t| t.1 < floor + 2.5 || t.0[0] == 1.0);
        plan.truncate(44);
        if let (Some(b), true) = (self.body, self.loose > 0.3) {
            // frames made to measure for the subject: near the middle or a little beside it, air above, more of it below
            let at = |v: f32, room: f32| if room > 1e-3 { (v / room).clamp(0.0, 1.0) } else { 0.5 };
            for cut in if self.held[3] { &[0.0f32, 0.12, 0.22][..] } else { &[0.0][..] } {
                let foot = b[3] - cut * (b[3] - b[1]);
                for fill in [0.60f32, 0.72, 0.84] {
                    let k = ((foot - b[1]) / fill / bh).max((b[2] - b[0]) / (fill + 0.06) / bw);
                    if !(MIN..1.0).contains(&k) {
                        continue;
                    }
                    let air = bh * k - (foot - b[1]);
                    let top = b[1] - if self.held[3] { air } else { 0.45 * air };
                    for x in [0.5f32, 0.42, 0.58] {
                        let t = [k, at(0.5 * (b[0] + b[2]) - x * bw * k, 1.0 - bw * k), at(top, 1.0 - bh * k)];
                        plan.push((t, self.cost(rect(t), widest)));
                    }
                }
            }
        }
        let mut seen: Vec<([f32; 3], f32)> = plan.into_iter().map(|(t, cost)| (t, self.judge(rect(t)) - cost)).collect();
        let top = |seen: &[([f32; 3], f32)]| seen.iter().cloned().fold(([1.0, 0.5, 0.5], f32::MIN), |a, b| if b.1 > a.1 { b } else { a });
        for d in [0.12f32, 0.06] {
            let (b, _) = top(&seen);
            for t in [[b[0], b[1] - d, b[2]], [b[0], b[1] + d, b[2]], [b[0], b[1], b[2] - d], [b[0], b[1], b[2] + d], [b[0] - d / 3.0, b[1], b[2]], [b[0] + d / 3.0, b[1], b[2]]] {
                let t = [t[0].clamp(MIN, 1.0), t[1].clamp(0.0, 1.0), t[2].clamp(0.0, 1.0)];
                seen.push((t, self.judge(rect(t)) - self.cost(rect(t), widest)));
            }
        }
        let base = seen.iter().filter(|t| t.0[0] == 1.0).map(|t| t.1).fold(f32::MIN, f32::max);
        let (b, v) = top(&seen);
        let best = rect(b);
        (best, v - base, v + self.cost(best, widest) - self.cost(best, 1.0))
    }
}

/// Best frame for the photo as turned by `p`. `ratio` is width / height, 0 keeps the photo's shape.
/// Returns the crop, how much better than the widest frame it is judged to be, and a mark that compares frames of any shape.
pub fn compose(s: &Session, m: &Models, p: &P, ratio: f32) -> Option<(Rect, f32, f32)> {
    scene(s, m, p).map(|c| c.best(ratio))
}

/// The frame to use by itself: the photo's own shape where that gains enough, another shape only where it is clearly better still.
/// Returns the crop, the gain and the shape (0 for the photo's own).
pub fn framing(s: &Session, m: &Models, p: &P) -> Option<(Rect, f32, f32)> {
    let c = scene(s, m, p)?;
    let enough = 1.5 - 0.5 * c.loose;
    let (r, gain, mark) = c.best(0.0);
    let whole = mark - gain;
    let mut best = (gain >= enough).then_some((r, gain, 0.0));
    for ratio in if s.src.w >= s.src.h { [0.8, 1.0, 1.5, 16.0 / 9.0] } else { [0.8, 1.0, 2.0 / 3.0, 9.0 / 16.0] } {
        let (r, _, k) = c.best(ratio);
        let over = match best { Some(b) if b.2 > 0.0 => whole + b.1, _ => mark + 0.8 };
        if k - whole >= enough && k >= over {
            best = Some((r, k - whole, ratio));
        }
    }
    best
}
