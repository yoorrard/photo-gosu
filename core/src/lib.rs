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
    pub glow: f32,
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
            glow: g(25, 0.0, 1.0, 0.0),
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

/// Settings a careful retoucher would start from for this photo.
pub fn auto(s: &mut Session) -> P {
    use filters::smooth;
    let mut p = first(s);
    // look at a small print of that, then decide how much light and colour it still needs
    let im = engine::render(s, &p, 160, false);
    let io::Px::U8(v) = &im.px else { return p };
    let was = engine::reframe(&s.src, &engine::View::new(s.src.w, s.src.h, &p, 160));
    let o: Vec<f32> = match &was.px {
        io::Px::U8(o) => o.iter().map(|v| *v as f32 / 255.0).collect(),
        io::Px::U16(o) => o.iter().map(|v| *v as f32 / 65535.0).collect(),
    };
    let luma = |c: [f32; 3]| 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    let mut chroma = 0.0;
    let mut l: Vec<f32> = Vec::with_capacity(v.len() / 3);
    let mut pair = Vec::with_capacity(v.len() / 3); // before and after, without the paper-white parts
    for (c, o) in v.chunks_exact(3).zip(o.chunks_exact(3)) {
        let (c, o) = ([c[0], c[1], c[2]].map(|v| v as f32 / 255.0), luma([o[0], o[1], o[2]]));
        let [_, a, b] = color::oklab(c);
        chroma += (a * a + b * b).sqrt();
        l.push(luma(c));
        if o < 0.9 {
            pair.push([o, luma(c)]);
        }
    }
    let heart = heart(s, &l, im.w, im.h);
    l.sort_unstable_by(f32::total_cmp);
    let n = l.len() as f32;
    let (mean, chroma) = (l.iter().sum::<f32>() / n, chroma / n);
    let part = |t: f32| l.partition_point(|v| *v < t) as f32 / n;
    let (dark, bright) = (part(0.12), 1.0 - part(0.93));
    let night = (1.0 - smooth(l[l.len() / 2], 0.12, 0.22)) * (1.0 - smooth(mean, 0.20, 0.32));
    // what the photo is about decides, not a bright window or cloud beside it; the renderer itself keeps those from burning out
    let day = (1.0 - night) * ((0.50 - 0.7 * heart - 0.3 * mean) * 2.4).clamp(0.0, 0.8) * (1.0 - 0.3 * smooth(bright, 0.07, 0.22));
    let lamp = night * ((0.25 / mean.max(0.02)).log2() * 0.75).clamp(0.0, 1.0);
    p.shadows = (1.9 * (dark - 0.06)).clamp(0.0, 0.7) * (1.0 - 0.5 * night);
    // glare and pale skies come down to where they show something; what was paper white in the photo stays white
    let glare = pair.iter().filter(|p| p[1] > 0.86).count() as f32 / n;
    let paper = 1.0 - pair.len() as f32 / n;
    p.highlights = -0.6 * smooth(glare, 0.05, 0.30) * (1.0 - smooth(paper, 0.03, 0.20));
    // on a white ground the network can take a dark thing for the dark end of an overexposed photo
    let mut lost = 0.0;
    if pair.len() > l.len() / 50 {
        let mid = pair.len() / 2;
        let [a, b] = [0, 1].map(|i| {
            pair.select_nth_unstable_by(mid, |x, y| x[i].total_cmp(&y[i]));
            pair[mid][i]
        });
        lost = (2.4 * ((0.90 * a + 0.055) / (b + 0.055)).log2()).clamp(0.0, 1.2) * (1.0 - smooth(a, 0.45, 0.62));
    }
    p.exposure = (day + lamp).max(lost) * (1.0 - 0.5 * smooth(s.noise, 0.01, 0.04));
    // dull colour gets some density back, a photo that is nearly grey on purpose stays so
    p.saturation = (1.0 - night) * ((0.075 - chroma) * 5.0).clamp(0.0, 0.25) * smooth(chroma, 0.008, 0.03);
    p
}

/// Mean brightness of the middle of the picture, and of the subject where one is found.
fn heart(s: &Session, l: &[f32], w: usize, h: usize) -> f32 {
    let (pw, ph) = (s.proxy.w, s.proxy.h);
    let known = s.subject.len() == pw * ph && s.subject_trust > 0.5;
    let (mut mid, mut own) = ([0f32, 1e-6], [0f32, 1e-6]);
    for y in 0..h {
        for x in 0..w {
            let v = l[y * w + x];
            if x * 5 >= w && x * 5 < w * 4 && y * 5 >= h && y * 5 < h * 4 {
                mid = [mid[0] + v, mid[1] + 1.0];
            }
            if known {
                let m = s.subject[(y * ph / h) * pw + x * pw / w];
                own = [own[0] + m * v, own[1] + m];
            }
        }
    }
    let mid = mid[0] / mid[1];
    // a subject too small to see says nothing about the whole
    if known && own[1] > 0.03 * (w * h) as f32 { 0.5 * mid + 0.5 * own[0] / own[1] } else { mid }
}

fn first(s: &Session) -> P {
    use filters::smooth;
    let noisy = smooth(s.noise, 0.006, 0.03);
    let tilt = s.angle.abs();
    // a small slip is put right, a strong slant is taken as meant
    let level = s.angle_trust > 0.55 && tilt > 0.8 && tilt < 7.0;
    // leaning buildings are set upright; a camera pointed far up or down was meant that way
    let (tip, roll, sure) = s.up;
    // and only where the level agrees, or a row of birds passes for a street of houses
    let tall = sure > 0.5 && (1.2..=14.0).contains(&tip.abs()) && s.angle_trust > 0.5 && (roll - s.angle).abs() < 1.5;
    P {
        clarity: 0.55 * (1.0 - 0.6 * noisy),
        sharpen: 0.70 * (1.0 - 0.5 * noisy),
        denoise: 1.0,
        subject: 0.90,
        vignette: 0.18,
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
/// shape, or null without the judge.
/// # Safety
/// See `view`; `p` holds `n` f32 values.
#[no_mangle]
pub unsafe extern "C" fn g_compose(p: *const f32, n: usize, ratio: f32) -> *const f32 {
    let v: Vec<f32> = view(p as *const u8, n * 4).chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
    let ratio = if ratio.is_finite() && ratio > 0.0 { ratio.clamp(0.2, 5.0) } else { 0.0 };
    with(|s| {
        let State { models, session, .. } = s;
        let Some((c, gain, mark)) = session.as_ref().and_then(|q| frame::compose(q, models, &P::read(&v), ratio)) else { return std::ptr::null() };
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
