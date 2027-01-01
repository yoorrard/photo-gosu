//! Photo Gosu imaging core.
//!
//! The module has no imports: it cannot open files, sockets or read a clock. The host passes
//! bytes in, asks for a render and copies bytes out.

pub mod color;
pub mod engine;
pub mod filters;
pub mod frame;
pub mod io;
pub mod lens;
pub mod nn;
pub mod style;

use engine::{Models, Session};
use std::cell::RefCell;

/// Render settings. The order of `P::read` is the wire format shared with `web/engine.js`.
#[derive(Clone, Copy, Debug)]
pub struct P {
    pub strength: f32,
    pub exposure: f32,
    pub contrast: f32,
    pub highlights: f32,
    pub shadows: f32,
    pub warmth: f32,
    pub tint: f32,
    pub saturation: f32,
    pub clarity: f32,
    pub sharpen: f32,
    pub denoise: f32,
    pub subject: f32,
    pub vignette: f32,
    pub blur: f32,
    pub focus: [f32; 2],
    pub look: f32,
    pub look_amount: f32,
    pub grain: f32,
    pub angle: f32,
    pub crop: [f32; 4],
    pub upright: f32,
    pub glow: f32, // light around bright things: added above 0, taken away below
    pub sheen: f32, // how much of the white reflection on coloured surfaces is taken away
}

pub const PARAMS: usize = 27;

impl P {
    pub fn read(v: &[f32]) -> P {
        let g = |i: usize, lo: f32, hi: f32, d: f32| match v.get(i) {
            Some(x) if x.is_finite() => x.clamp(lo, hi),
            _ => d,
        };
        P {
            strength: g(0, 0.0, 1.5, 1.0),
            exposure: g(1, -3.0, 3.0, 0.0),
            contrast: g(2, -1.0, 1.0, 0.0),
            highlights: g(3, -1.0, 1.0, 0.0),
            shadows: g(4, -1.0, 1.0, 0.0),
            warmth: g(5, -1.0, 1.0, 0.0),
            tint: g(6, -1.0, 1.0, 0.0),
            saturation: g(7, -1.0, 1.0, 0.0),
            clarity: g(8, -1.0, 1.5, 0.0),
            sharpen: g(9, 0.0, 2.0, 0.0),
            denoise: g(10, 0.0, 1.5, 0.0),
            subject: g(11, 0.0, 1.5, 0.0),
            vignette: g(12, -1.0, 1.0, 0.0),
            blur: g(13, 0.0, 1.0, 0.0),
            focus: [g(14, -1.0, 1.0, -1.0), g(15, -1.0, 1.0, -1.0)],
            look: g(16, 0.0, 32.0, 0.0),
            look_amount: g(17, 0.0, 1.5, 0.0),
            grain: g(18, 0.0, 1.0, 0.0),
            angle: g(19, -15.0, 15.0, 0.0),
            crop: [g(20, 0.0, 1.0, 0.0), g(21, 0.0, 1.0, 0.0), g(22, 0.0, 1.0, 1.0), g(23, 0.0, 1.0, 1.0)],
            upright: g(24, -20.0, 20.0, 0.0),
            glow: g(25, -1.0, 1.0, 0.0),
            sheen: g(26, 0.0, 1.0, 0.0),
        }
    }
    pub fn write(&self) -> [f32; PARAMS] {
        [
            self.strength, self.exposure, self.contrast, self.highlights, self.shadows, self.warmth, self.tint,
            self.saturation, self.clarity, self.sharpen, self.denoise, self.subject, self.vignette, self.blur,
            self.focus[0], self.focus[1], self.look, self.look_amount, self.grain, self.angle, self.crop[0],
            self.crop[1], self.crop[2], self.crop[3], self.upright, self.glow, self.sheen,
        ]
    }
}

/// Settings a careful retoucher would start from for this photo. The network that reads the finished state says where its tones
/// and its colour should lie; the photo is printed small, compared with that and corrected until it gets there.
pub fn auto(s: &mut Session) -> P {
    let mut p = first(s);
    let view = engine::View::new(s.src.w, s.src.h, &p, PROOF);
    let was = values(&engine::reframe(&s.src, &view));
    let base = engine::measure(&was);
    let aim = s.aim.unwrap_or(base);
    s.made.wb = balance(&was, &base, &aim);
    let (mut aim, mut weight) = (enrich(aim), WEIGHT);
    // Half a photo of pure white is paper or a studio wall. There is nothing in it to bring back and grey would look dirty, and it
    // shows how light the rest was: what stands on it is not made darker.
    if base[2] > 0.98 {
        for i in 0..5 {
            (aim[i], weight[i]) = if base[i] > 0.98 { (base[i], 20.0) } else { (aim[i].max(0.95 * base[i]), WEIGHT[i]) };
        }
    }
    // the subject as it stands in the small print: its bright parts must keep their detail
    let body = if s.subject_trust > 0.5 && s.subject.len() == s.proxy.w * s.proxy.h {
        engine::remap(&s.subject, s.proxy.w, s.proxy.h, s.src.w, s.src.h, &view, view.w, view.h)
    } else {
        Vec::new()
    };
    let lit = |v: &[f32]| {
        let own: Vec<f32> = v.chunks_exact(3).zip(&body).filter(|t| *t.1 > 0.6).map(|t| luma(t.0)).collect();
        if own.len() * 150 > v.len() { engine::at(&own, 0.97) } else { 0.0 }
    };
    // a subject may not be lit beyond this: faces first, but white fur on a sunny day may be white
    let own = lit(&was);
    let top = own.max(0.84 + 0.5 * (aim[4] - 0.84).max(0.0));
    // print, compare, correct; a correction that made things worse is taken back and tried again at a smaller step
    let (mut best, mut mark, mut plain, mut step) = (p, (f32::MAX, [0f32; 8], 0f32), None, 1.0);
    for turn in 0..5 {
        let now = values(&engine::render(s, &p, PROOF, false));
        let m = engine::measure(&now);
        let face = if own > 0.0 { lit(&now) } else { 0.0 };
        let over = if face > top { stops(face, top) } else { 0.0 };
        let off = (0..5).map(|i| weight[i] * stops(aim[i], m[i]).clamp(-3.0, 3.0).powi(2)).sum::<f32>() + FACE * over * over;
        if off < mark.0 {
            (best, mark) = (p, (off, m, face));
        } else {
            step *= 0.5;
        }
        if turn == 4 {
            break;
        }
        let plain = plain.get_or_insert(m);
        p = best;
        steer(&mut p, plain, &mark.1, &aim, &weight, (mark.2, top), step);
    }
    p = best;
    p
}

fn values(im: &io::Image) -> Vec<f32> {
    match &im.px {
        io::Px::U8(v) => v.iter().map(|v| *v as f32 / 255.0).collect(),
        io::Px::U16(v) => v.iter().map(|v| *v as f32 / 65535.0).collect(),
    }
}

/// White balance, as natural logarithms of the gains. Cameras mostly get it right and the reader of the finished state is unsure by a few
/// units, so the warmth of a candle or a lamp stays as it is and only what goes clearly beyond that is taken back.
fn balance(v: &[f32], now: &[f32; 8], aim: &[f32; 8]) -> [f32; 3] {
    let far = |d: f32, free: f32| d.signum() * (d.abs() - free).max(0.0) * 0.85;
    let (a, b) = (far(aim[5] - now[5], 1.8), far(aim[6] - now[6], 3.2));
    let mut g = [0f32; 3];
    if a == 0.0 && b == 0.0 {
        return g;
    }
    for _ in 0..8 {
        let k = g.map(|g| (g / 2.4).exp());
        let w: Vec<f32> = v.iter().enumerate().map(|(i, v)| ((v + 0.055) * k[i % 3] - 0.055).clamp(0.0, 1.0)).collect();
        let m = engine::measure(&w);
        g[2] -= 0.8 * (now[6] + b - m[6]) / 47.0;
        g[0] += 0.8 * (now[5] + a - m[5]) / 26.0;
        let light = 0.2126 * g[0] + 0.7152 * g[1] + 0.0722 * g[2];
        g = g.map(|g| (g - light).clamp(-0.8, 0.8));
    }
    g
}

/// Stops between two encoded brightnesses.
fn stops(a: f32, b: f32) -> f32 {
    2.4 * ((a.max(0.0) + 0.055) / (b.max(0.0) + 0.055)).log2()
}

/// One correction towards the aim. What each slider does to each tone is known, so the four of them are solved for together
/// (least squares, small settings preferred). `base` are the tones of the photo itself, `now` those of the print.
/// A finished photo, printed with the depth of a good print: the dark tones deeper and the light ones clearer, pivoting on the
/// middle so that the photo stays as bright as it was meant. Flat photos get more of it than harsh ones.
fn enrich(mut aim: [f32; 8]) -> [f32; 8] {
    let k = 1.0 + 0.32 - 0.18 * filters::smooth(aim[4] - aim[0], 0.55, 0.92);
    let mid = aim[2].clamp(0.05, 0.60);
    for v in &mut aim[..5] {
        *v = if *v < mid { mid * (*v / mid).max(0.0).powf(k) } else { 1.0 - (1.0 - mid) * ((1.0 - *v).max(0.0) / (1.0 - mid)).powf(k) };
    }
    aim[7] *= 1.0 + 0.08 * (1.0 - filters::smooth(aim[7], 20.0, 36.0));
    aim
}

fn steer(p: &mut P, base: &[f32; 8], now: &[f32; 8], aim: &[f32; 8], weight: &[f32; 5], (face, top): (f32, f32), step: f32) {
    use filters::smooth;
    const SMALL: [f32; 4] = [0.01, 0.25, 0.12, 0.12];
    let set = [p.exposure, p.contrast, p.highlights, p.shadows];
    let (mut a, mut b) = ([[0f32; 4]; 4], [0f32; 4]);
    let mut ask = |weight: f32, t: f32, now: f32, aim: f32| {
        let l = filters::s2l(now).max(1e-4).cbrt();
        // what each setting does to a tone, in stops
        let act = [
            1.0,
            0.7 * 2.6 * (l - 0.55) * (1.0 - l) * 3.0 / std::f32::consts::LN_2,
            0.9 * smooth(t, 0.45, 0.92),
            1.1 * (1.0 - smooth(t, 0.12, 0.62)) * smooth(t, 0.0, 0.06).max(0.35),
        ];
        let off = stops(aim, now).clamp(-3.0, 3.0);
        for j in 0..4 {
            b[j] += weight * act[j] * off;
            for k in 0..4 {
                a[j][k] += weight * act[j] * act[k];
            }
        }
    };
    for i in 0..5 {
        ask(weight[i], base[i], now[i], aim[i]);
    }
    if face > top {
        ask(FACE, face, face, top);
    }
    for j in 0..4 {
        a[j][j] += SMALL[j];
        b[j] -= SMALL[j] * set[j];
    }
    // elimination; the added diagonal keeps it well behaved
    for j in 0..4 {
        for k in j + 1..4 {
            let q = a[k][j] / a[j][j];
            for m in j..4 {
                a[k][m] -= q * a[j][m];
            }
            b[k] -= q * b[j];
        }
    }
    let mut d = [0f32; 4];
    for j in (0..4).rev() {
        d[j] = (b[j] - (j + 1..4).map(|k| a[j][k] * d[k]).sum::<f32>()) / a[j][j];
    }
    d.iter_mut().for_each(|d| *d *= step);
    p.exposure = (p.exposure + d[0].clamp(-2.0, 2.0)).clamp(-2.0, 3.0);
    p.contrast = (p.contrast + d[1]).clamp(-0.5, 0.6);
    p.highlights = (p.highlights + d[2]).clamp(-0.95, 0.4);
    p.shadows = (p.shadows + d[3]).clamp(-0.5, 0.8);
    p.saturation = (p.saturation + 0.7 * (aim[7] / now[7].max(1.0)).ln().clamp(-0.5, 0.5)).clamp(-0.4, 0.5);
}


const PROOF: usize = 160;
const WEIGHT: [f32; 5] = [0.35, 0.7, 1.4, 1.2, 1.4]; // how much each of the five tones matters
const FACE: f32 = 4.0; // and a subject that burns

fn luma(c: &[f32]) -> f32 {
    0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}

fn first(s: &Session) -> P {
    use filters::smooth;
    let noisy = smooth(s.noise, 0.006, 0.03);
    let tilt = s.angle.abs();
    // a small slip is put right; a strong slant is taken as meant unless everything in the picture leans the same way
    let level = tilt > 0.8 && (s.angle_trust > 0.55 && tilt < 7.0 || s.angle_trust > 0.9 && tilt < 12.0);
    // leaning buildings are set upright; a camera pointed far up or down was meant that way
    let (tip, roll, sure) = s.up;
    // and only where the level agrees, or a row of birds passes for a street of houses
    let tall = sure > 0.5 && (1.2..=14.0).contains(&tip.abs()) && s.angle_trust > 0.5 && (roll - s.angle).abs() < 1.5;
    P {
        clarity: 0.75 * (1.0 - 0.6 * noisy),
        sharpen: 0.70 * (1.0 - 0.5 * noisy),
        denoise: 1.0,
        subject: 0.90,
        vignette: 0.26 * (1.0 - smooth(s.clipped, 0.10, 0.25)), // white paper has no corners to darken
        glow: if s.veil.is_some() { -0.95 } else { 0.0 },
        look: 0.0,
        look_amount: 1.0,
        angle: if tall { roll } else if level { s.angle } else { 0.0 },
        upright: if tall { 0.9 * tip } else { 0.0 },
        ..P::read(&[])
    }
}

#[derive(Default)]
struct State {
    models: Models,
    session: Option<Session>,
    out: Vec<u8>,
    dims: (usize, usize),
    info: Vec<f32>,
    map: [f32; 9],
    frame: [f32; 6],
    style: Vec<f32>,
}

thread_local! {
    static STATE: RefCell<State> = RefCell::new(State::default());
}

fn with<T>(f: impl FnOnce(&mut State) -> T) -> T {
    STATE.with(|s| f(&mut s.borrow_mut()))
}

/// # Safety
/// `p` must come from `g_alloc(n)` and hold `n` initialised bytes.
unsafe fn view<'a>(p: *const u8, n: usize) -> &'a [u8] {
    if p.is_null() || n == 0 { &[] } else { std::slice::from_raw_parts(p, n) }
}

#[no_mangle]
pub extern "C" fn g_alloc(n: usize) -> *mut u8 {
    // f32 alignment lets the host place parameter arrays in the same buffers
    let v = vec![0u32; n.div_ceil(4).max(1)].into_boxed_slice();
    Box::into_raw(v) as *mut u8
}

/// # Safety
/// `p` must come from `g_alloc` with the same `n` and must not be used afterwards.
#[no_mangle]
pub unsafe extern "C" fn g_free(p: *mut u8, n: usize) {
    if !p.is_null() {
        drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(p as *mut u32, n.div_ceil(4).max(1))));
    }
}

/// kind: 0 tone network, 1 colour basis, 2 subject network, 3 depth network for a w x h input, 4 framing judge
/// # Safety
/// See `view`.
#[no_mangle]
pub unsafe extern "C" fn g_model(kind: u32, p: *const u8, n: usize, w: usize, h: usize) -> i32 {
    let b = view(p, n);
    with(|s| {
        match kind {
            0 => s.models.tone = nn::Model::parse(b),
            1 => {
                s.models.basis = b
                    .chunks_exact(2)
                    .map(|c| i16::from_le_bytes([c[0], c[1]]) as f32 * (1.0 / 32767.0))
                    .collect()
            }
            2 => s.models.subject = nn::Model::parse(b),
            4 => s.models.frame = nn::Model::parse(b),
            5 => s.models.level = engine::Level::parse(b),
            6 => s.models.turn = nn::Model::parse(b),
            7 => s.models.aim = nn::Model::parse(b),
            8 => s.models.glare = nn::Model::parse(b),
            3 => {
                if let Some(m) = nn::Model::parse(b) {
                    s.models.depth.push((w, h, m));
                    return 0;
                }
                return 1;
            }
            _ => return 1,
        }
        match kind {
            0 => s.models.tone.is_none() as i32,
            2 => s.models.subject.is_none() as i32,
            4 => s.models.frame.is_none() as i32,
            5 => s.models.level.is_none() as i32,
            6 => s.models.turn.is_none() as i32,
            _ => 0,
        }
    })
}

fn start(r: Result<io::Image, io::Error>, turn: u32) -> i32 {
    match r {
        Ok(im) => with(|s| {
            s.session = None;
            // 0 leaves it to the photo: one that clearly lies on its side is stood up
            let turn = if turn == 0 { s.models.turn.as_ref().map_or(1, |m| engine::standing(&im, m)) } else { turn as u8 };
            let im = io::upright(im, turn);
            let mut ses = Session::open(im, &s.models);
            let set = auto(&mut ses);
            ses.set = set.write();
            let (fx, fy) = ses.focus();
            s.info = vec![
                ses.src.w as f32, ses.src.h as f32, ses.noise, ses.soft, ses.angle, ses.angle_trust, ses.subject_trust,
                fx, fy, ses.clipped, ses.mono as u8 as f32, ses.src.deep() as u8 as f32, ses.up.0, ses.up.2, turn.max(1) as f32,
            ];
            s.info.extend(set.write());
            s.session = Some(ses);
            0
        }),
        Err(e) => e as i32,
    }
}

/// turn: extra EXIF style orientation 1..8 chosen by the user, applied after the stored one; 0 decides from the photo
/// # Safety
/// See `view`.
#[no_mangle]
pub unsafe extern "C" fn g_open(p: *const u8, n: usize, turn: u32) -> i32 {
    start(io::decode(view(p, n)), turn)
}

/// # Safety
/// See `view`.
#[no_mangle]
pub unsafe extern "C" fn g_open_rgba(p: *const u8, n: usize, w: usize, h: usize, turn: u32) -> i32 {
    start(io::from_rgba(w, h, view(p, n)), turn)
}

/// 15 facts about the open photo followed by `PARAMS` suggested settings.
#[no_mangle]
pub extern "C" fn g_info() -> *const f32 {
    with(|s| s.info.as_ptr())
}

/// Runs the depth network once. 0 when a depth map is available.
#[no_mangle]
pub extern "C" fn g_depth() -> i32 {
    with(|s| {
        let State { models, session, .. } = s;
        match session {
            Some(q) => !q.find_depth(models) as i32,
            None => io::Error::Empty as i32,
        }
    })
}

/// Measures the manner of a picture given as RGBA: `style::SIZE` numbers.
/// # Safety
/// See `view`.
#[no_mangle]
pub unsafe extern "C" fn g_measure(p: *const u8, n: usize, w: usize, h: usize) -> *const f32 {
    let b = view(p, n);
    if w == 0 || h == 0 || w.checked_mul(h).and_then(|v| v.checked_mul(4)) != Some(n) {
        return std::ptr::null();
    }
    let px: Vec<[f32; 3]> = b.chunks_exact(4).map(|c| [c[0], c[1], c[2]].map(|v| v as f32 / 255.0)).collect();
    with(|s| {
        s.style = style::measure(&px, w, h).to_vec();
        s.style.as_ptr()
    })
}
#[no_mangle]
pub extern "C" fn g_style_size() -> usize {
    style::SIZE
}

/// The manner that look 32 follows from now on. 1 when the numbers are not usable.
/// # Safety
/// See `view`; `p` holds `n` f32 values.
#[no_mangle]
pub unsafe extern "C" fn g_style(p: *const u8, n: usize) -> i32 {
    let v: Vec<f32> = view(p, n * 4).chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
    with(|s| match &mut s.session {
        Some(q) => !q.follow(&v) as i32,
        None => io::Error::Empty as i32,
    })
}

/// format: 0 RGBA pixels, 1 JPEG, 2 PNG 8 bit, 3 PNG 16 bit, 4 RGBA of the untouched photo in the same frame
/// # Safety
/// See `view`; `p` holds `n` f32 values.
#[no_mangle]
pub unsafe extern "C" fn g_render(p: *const f32, n: usize, edge: usize, format: u32, quality: u32) -> i32 {
    let v: Vec<f32> = view(p as *const u8, n * 4).chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
    let set = P::read(&v);
    with(|s| {
        let Some(ses) = &mut s.session else { return io::Error::Empty as i32 };
        s.out = Vec::new();
        let view = engine::View::new(ses.src.w, ses.src.h, &set, edge);
        s.map = view.unit(ses.src.w, ses.src.h);
        let im = if format == 4 {
            engine::reframe(&ses.src, &view)
        } else {
            engine::render(ses, &set, edge, format == 3)
        };
        s.dims = (im.w, im.h);
        let done = match format {
            0 | 4 => {
                let mut o = Vec::with_capacity(im.w * im.h * 4);
                match &im.px {
                    io::Px::U8(v) => v.chunks_exact(3).for_each(|c| o.extend_from_slice(&[c[0], c[1], c[2], 255])),
                    io::Px::U16(v) => v.chunks_exact(3).for_each(|c| {
                        o.extend_from_slice(&[(c[0] as u32 * 255 / 65535) as u8, (c[1] as u32 * 255 / 65535) as u8, (c[2] as u32 * 255 / 65535) as u8, 255])
                    }),
                }
                Ok(o)
            }
            1 => io::encode(&im, io::Format::Jpeg(quality.clamp(40, 100) as u8)),
            _ => io::encode(&im, io::Format::Png),
        };
        match done {
            Ok(o) => {
                s.out = o;
                0
            }
            Err(e) => e as i32,
        }
    })
}

#[no_mangle]
pub extern "C" fn g_out() -> *const u8 {
    with(|s| s.out.as_ptr())
}
#[no_mangle]
pub extern "C" fn g_out_len() -> usize {
    with(|s| s.out.len())
}
#[no_mangle]
pub extern "C" fn g_out_w() -> usize {
    with(|s| s.dims.0)
}
/// Suggested crop for the photo as turned by the settings. `ratio` is width / height, 0 keeps the photo's shape.
/// Returns x0 y0 x1 y1, how much better it is judged than the widest frame and a mark that compares frames of any
/// shape, or null without the judge. Below 0 the shape is open as well: the crop to use by itself, its gain and its shape
/// (0 for the photo's own), or null where the photo is best left alone.
/// # Safety
/// See `view`; `p` holds `n` f32 values.
#[no_mangle]
pub unsafe extern "C" fn g_compose(p: *const f32, n: usize, ratio: f32) -> *const f32 {
    let v: Vec<f32> = view(p as *const u8, n * 4).chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
    let open = ratio < 0.0;
    let ratio = if ratio.is_finite() && ratio > 0.0 { ratio.clamp(0.2, 5.0) } else { 0.0 };
    with(|s| {
        let State { models, session, .. } = s;
        let find = |q: &Session| if open { frame::framing(q, models, &P::read(&v)) } else { frame::compose(q, models, &P::read(&v), ratio) };
        let Some((c, gain, mark)) = session.as_ref().and_then(find) else { return std::ptr::null() };
        s.frame = [c[0], c[1], c[2], c[3], gain, mark];
        s.frame.as_ptr()
    })
}

/// Row-major 3 x 3 matrix of the last render: 0..1 in the frame to 0..1 in the upright photo.
#[no_mangle]
pub extern "C" fn g_map() -> *const f32 {
    with(|s| s.map.as_ptr())
}

#[no_mangle]
pub extern "C" fn g_out_h() -> usize {
    with(|s| s.dims.1)
}

/// Wipe the photo and every derived buffer from memory.
#[no_mangle]
pub extern "C" fn g_close() {
    with(|s| {
        if let Some(q) = &mut s.session {
            match &mut q.src.px {
                io::Px::U8(v) => v.fill(0),
                io::Px::U16(v) => v.fill(0),
            }
            q.proxy.c.iter_mut().for_each(|c| c.fill(0.0));
        }
        s.out.fill(0);
        s.out = Vec::new();
        s.session = None;
        s.info.clear();
    })
}
