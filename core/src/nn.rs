//! Tiny static-graph inference runtime. No allocation tricks, no unsafe outside the SIMD kernel.
//! Models are converted by `training/convert.py` into the "GSU1" container.

const MAGIC: &[u8; 4] = b"GSU1";

#[derive(Clone)]
struct Node {
    op: u8,
    inputs: Vec<u32>,
    output: u32,
    attr: Vec<i32>,
    fattr: Vec<f32>,
}

#[derive(Clone, Default)]
pub struct Tensor {
    pub shape: Vec<usize>,
    pub data: Vec<f32>,
}

pub struct Model {
    consts: Vec<(u32, Tensor)>,
    nodes: Vec<Node>,
    inputs: Vec<u32>,
    outputs: Vec<u32>,
    slots: usize,
}

struct Rd<'a> {
    b: &'a [u8],
    p: usize,
}
impl<'a> Rd<'a> {
    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let e = self.p.checked_add(n)?;
        let s = self.b.get(self.p..e)?;
        self.p = e;
        Some(s)
    }
    fn u32(&mut self) -> Option<u32> {
        Some(u32::from_le_bytes(self.take(4)?.try_into().ok()?))
    }
    fn u8(&mut self) -> Option<u8> {
        Some(self.take(1)?[0])
    }
    fn f32(&mut self) -> Option<f32> {
        Some(f32::from_le_bytes(self.take(4)?.try_into().ok()?))
    }
    fn list(&mut self) -> Option<Vec<u32>> {
        let n = self.u32()? as usize;
        if n > 65536 {
            return None;
        }
        (0..n).map(|_| self.u32()).collect()
    }
}

pub(crate) fn half(h: u16) -> f32 {
    let s = ((h >> 15) as u32) << 31;
    let e = ((h >> 10) & 31) as u32;
    let m = (h & 1023) as u32;
    if e == 0 {
        let v = m as f32 * (1.0 / 16_777_216.0);
        return if s != 0 { -v } else { v };
    }
    f32::from_bits(s | ((e + 112) << 23) | (m << 13))
}

impl Model {
    pub fn parse(b: &[u8]) -> Option<Model> {
        let mut r = Rd { b, p: 0 };
        if r.take(4)? != MAGIC {
            return None;
        }
        let slots = r.u32()? as usize;
        if slots > 65536 {
            return None;
        }
        let inputs = r.list()?;
        let outputs = r.list()?;
        let nc = r.u32()?;
        let mut consts = Vec::new();
        for _ in 0..nc {
            let id = r.u32()?;
            let shape: Vec<usize> = r.list()?.into_iter().map(|v| v as usize).collect();
            let n = shape.iter().try_fold(1usize, |a, &v| a.checked_mul(v))?;
            let kind = r.u8()?;
            let data = match kind {
                0 => r
                    .take(n.checked_mul(4)?)?
                    .chunks_exact(4)
                    .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
                    .collect(),
                1 => r
                    .take(n.checked_mul(2)?)?
                    .chunks_exact(2)
                    .map(|c| half(u16::from_le_bytes([c[0], c[1]])))
                    .collect(),
                2 => {
                    // int8 with one scale per slice along the first axis
                    let rows = *shape.first()?;
                    let sc: Vec<f32> = (0..rows).map(|_| r.f32()).collect::<Option<_>>()?;
                    let q = r.take(n)?;
                    let per = n / rows.max(1);
                    q.iter()
                        .enumerate()
                        .map(|(i, &v)| v as i8 as f32 * sc[i / per.max(1)])
                        .collect()
                }
                _ => return None,
            };
            if id as usize >= slots {
                return None;
            }
            consts.push((id, Tensor { shape, data }));
        }
        let nn = r.u32()?;
        let mut nodes = Vec::new();
        for _ in 0..nn {
            let op = r.u8()?;
            let inputs = r.list()?;
            let output = r.u32()?;
            let attr = r.list()?.into_iter().map(|v| v as i32).collect();
            let fattr = r.list()?.into_iter().map(f32::from_bits).collect();
            if output as usize >= slots || inputs.iter().any(|&i| i as usize >= slots) {
                return None;
            }
            nodes.push(Node { op, inputs, output, attr, fattr });
        }
        Some(Model { consts, nodes, inputs, outputs, slots })
    }

    pub fn run(&self, feeds: Vec<Tensor>) -> Vec<Tensor> {
        let mut v: Vec<Option<Tensor>> = vec![None; self.slots];
        let mut cref: Vec<Option<&Tensor>> = vec![None; self.slots];
        for (id, t) in &self.consts {
            cref[*id as usize] = Some(t);
        }
        for (id, t) in self.inputs.iter().zip(feeds) {
            v[*id as usize] = Some(t);
        }
        let mut last = vec![usize::MAX; self.slots];
        for (i, n) in self.nodes.iter().enumerate() {
            for &x in &n.inputs {
                last[x as usize] = i;
            }
        }
        for &o in &self.outputs {
            last[o as usize] = usize::MAX;
        }
        for (i, n) in self.nodes.iter().enumerate() {
            // Elementwise unary ops and reshapes reuse the buffer of a dying input.
            let first = n.inputs[0] as usize;
            let out = if (20..40).contains(&n.op) && last[first] == i && v[first].is_some() {
                let mut t = v[first].take().unwrap();
                unary(n, &mut t);
                t
            } else {
                let ins: Vec<&Tensor> = n
                    .inputs
                    .iter()
                    .map(|&x| {
                        v[x as usize]
                            .as_ref()
                            .or(cref[x as usize])
                            .expect("graph order")
                    })
                    .collect();
                if (20..40).contains(&n.op) {
                    let mut t = ins[0].clone();
                    unary(n, &mut t);
                    t
                } else {
                    exec(n, &ins)
                }
            };
            for &x in &n.inputs {
                if last[x as usize] == i {
                    v[x as usize] = None;
                }
            }
            v[n.output as usize] = Some(out);
        }
        self.outputs
            .iter()
            .map(|&o| v[o as usize].take().unwrap_or_default())
            .collect()
    }
}

fn unary(n: &Node, t: &mut Tensor) {
    let d = &mut t.data;
    match n.op {
        20 => d.iter_mut().for_each(|x| *x = x.max(0.0)),
        21 => d.iter_mut().for_each(|x| *x = *x * ((*x + 3.0).clamp(0.0, 6.0) / 6.0)),
        22 => d.iter_mut().for_each(|x| *x = (*x / 6.0 + 0.5).clamp(0.0, 1.0)),
        23 => d.iter_mut().for_each(|x| *x = 1.0 / (1.0 + (-*x).exp())),
        24 => d.iter_mut().for_each(|x| *x = gelu(*x)),
        25 => t.shape = n.attr.iter().map(|&a| a as usize).collect(),
        26 => d.iter_mut().for_each(|x| *x = x.tanh()),
        27 => {
            let w = *t.shape.last().unwrap_or(&1);
            for r in d.chunks_exact_mut(w.max(1)) {
                let m = r.iter().cloned().fold(f32::MIN, f32::max);
                let mut s = 0.0;
                for x in r.iter_mut() {
                    *x = fexp(*x - m);
                    s += *x;
                }
                let k = 1.0 / s;
                r.iter_mut().for_each(|x| *x *= k);
            }
        }
        28 => {
            let (a, b) = (n.fattr[0], n.fattr[1]);
            d.iter_mut().for_each(|x| *x = *x * a + b)
        }
        _ => unreachable!(),
    }
}

/// exp accurate to ~2e-6 relative over the range used by softmax; branch-free so it vectorises.
#[inline(always)]
fn fexp(x: f32) -> f32 {
    let x = x.max(-87.0).min(88.0) * std::f32::consts::LOG2_E;
    let f = x.floor();
    let t = x - f;
    let p = 1.0
        + t * (0.693_147_2
            + t * (0.240_226_5 + t * (0.055_504_1 + t * (0.009_618_1 + t * 0.001_333_4 + t * t * 0.000_154))));
    f32::from_bits(((f as i32 + 127) << 23) as u32) * p
}

#[inline(always)]
fn gelu(x: f32) -> f32 {
    // Exact GELU with an Abramowitz-Stegun erf approximation (|e| < 2e-7).
    let z = x * std::f32::consts::FRAC_1_SQRT_2;
    let a = z.abs();
    let t = 1.0 / (1.0 + 0.327_591_1 * a);
    let y = 1.0
        - (((((1.061_405_4 * t - 1.453_152_1) * t) + 1.421_413_8) * t - 0.284_496_74) * t + 0.254_829_6)
            * t
            * fexp(-a * a);
    0.5 * x * (1.0 + if z < 0.0 { -y } else { y })
}

fn exec(n: &Node, x: &[&Tensor]) -> Tensor {
    match n.op {
        1 => conv(x[0], x[1], x.get(2).copied(), &n.attr),
        2 => broadcast(x[0], x[1], |a, b| a + b),
        3 => broadcast(x[0], x[1], |a, b| a * b),
        4 => concat(x, n.attr[0] as usize),
        5 => maxpool(x[0], &n.attr),
        6 => global_mean(x[0]),
        7 => resize(x[0], n.attr[0] as usize, n.attr[1] as usize, n.attr[2] != 0),
        8 => matmul(x[0], x[1]),
        9 => transpose(x[0], &n.attr),
        10 => layernorm(x[0], x[1], x[2], n.fattr[0]),
        11 => conv_transpose(x[0], x[1], x.get(2).copied(), n.attr[0] as usize),
        12 => slice(x[0], n.attr[0] as usize, n.attr[1] as usize, n.attr[2] as usize),
        _ => unreachable!(),
    }
}

fn broadcast(a: &Tensor, b: &Tensor, f: impl Fn(f32, f32) -> f32 + Copy) -> Tensor {
    if a.shape == b.shape {
        return Tensor {
            shape: a.shape.clone(),
            data: a.data.iter().zip(&b.data).map(|(&x, &y)| f(x, y)).collect(),
        };
    }
    if b.data.len() == 1 {
        let y = b.data[0];
        return Tensor { shape: a.shape.clone(), data: a.data.iter().map(|&x| f(x, y)).collect() };
    }
    let r = a.shape.len().max(b.shape.len());
    let pad = |s: &[usize]| {
        let mut v = vec![1; r - s.len()];
        v.extend_from_slice(s);
        v
    };
    let (sa, sb) = (pad(&a.shape), pad(&b.shape));
    let so: Vec<usize> = sa.iter().zip(&sb).map(|(&p, &q)| p.max(q)).collect();
    let stride = |s: &[usize]| {
        let mut st = vec![0; r];
        let mut k = 1;
        for i in (0..r).rev() {
            st[i] = if s[i] == 1 { 0 } else { k };
            k *= s[i];
        }
        st
    };
    let (ta, tb) = (stride(&sa), stride(&sb));
    let n: usize = so.iter().product();
    let w = so[r - 1];
    let mut data = Vec::with_capacity(n);
    let mut idx = vec![0usize; r];
    for _ in 0..n / w.max(1) {
        let (mut p, mut q) = (0, 0);
        for i in 0..r - 1 {
            p += idx[i] * ta[i];
            q += idx[i] * tb[i];
        }
        for k in 0..w {
            data.push(f(a.data[p + k * ta[r - 1]], b.data[q + k * tb[r - 1]]));
        }
        for i in (0..r - 1).rev() {
            idx[i] += 1;
            if idx[i] < so[i] {
                break;
            }
            idx[i] = 0;
        }
    }
    Tensor { shape: so, data }
}

fn concat(x: &[&Tensor], axis: usize) -> Tensor {
    let mut shape = x[0].shape.clone();
    shape[axis] = x.iter().map(|t| t.shape[axis]).sum();
    let outer: usize = shape[..axis].iter().product();
    let mut data = Vec::with_capacity(shape.iter().product());
    for o in 0..outer {
        for t in x {
            let k: usize = t.shape[axis..].iter().product();
            data.extend_from_slice(&t.data[o * k..(o + 1) * k]);
        }
    }
    Tensor { shape, data }
}

fn slice(x: &Tensor, axis: usize, start: usize, end: usize) -> Tensor {
    let mut shape = x.shape.clone();
    let k: usize = shape[axis + 1..].iter().product();
    let full = shape[axis];
    let outer: usize = shape[..axis].iter().product();
    shape[axis] = end - start;
    let mut data = Vec::with_capacity(shape.iter().product());
    for o in 0..outer {
        data.extend_from_slice(&x.data[(o * full + start) * k..(o * full + end) * k]);
    }
    Tensor { shape, data }
}

fn transpose(x: &Tensor, perm: &[i32]) -> Tensor {
    let r = perm.len();
    let mut st = vec![1usize; r];
    for i in (0..r - 1).rev() {
        st[i] = st[i + 1] * x.shape[i + 1];
    }
    let shape: Vec<usize> = perm.iter().map(|&p| x.shape[p as usize]).collect();
    let s: Vec<usize> = perm.iter().map(|&p| st[p as usize]).collect();
    let mut data = Vec::with_capacity(x.data.len());
    let mut idx = vec![0usize; r];
    let w = shape[r - 1];
    for _ in 0..x.data.len() / w.max(1) {
        let p: usize = (0..r - 1).map(|i| idx[i] * s[i]).sum();
        for k in 0..w {
            data.push(x.data[p + k * s[r - 1]]);
        }
        for i in (0..r - 1).rev() {
            idx[i] += 1;
            if idx[i] < shape[i] {
                break;
            }
            idx[i] = 0;
        }
    }
    Tensor { shape, data }
}

fn maxpool(x: &Tensor, a: &[i32]) -> Tensor {
    // kernel, stride, ceil
    let (k, s, ceil) = (a[0] as usize, a[1] as usize, a[2] != 0);
    let (c, h, w) = (x.shape[1], x.shape[2], x.shape[3]);
    let o = |n: usize| if ceil { (n - k + s - 1) / s + 1 } else { (n - k) / s + 1 };
    let (oh, ow) = (o(h), o(w));
    let mut data = Vec::with_capacity(c * oh * ow);
    for ch in 0..c {
        let p = &x.data[ch * h * w..(ch + 1) * h * w];
        for y in 0..oh {
            for xx in 0..ow {
                let mut m = f32::MIN;
                for j in y * s..(y * s + k).min(h) {
                    for i in xx * s..(xx * s + k).min(w) {
                        m = m.max(p[j * w + i]);
                    }
                }
                data.push(m);
            }
        }
    }
    Tensor { shape: vec![1, c, oh, ow], data }
}

fn global_mean(x: &Tensor) -> Tensor {
    let (c, n) = (x.shape[1], x.shape[2] * x.shape[3]);
    Tensor {
        shape: vec![1, c, 1, 1],
        data: x.data.chunks_exact(n).map(|p| p.iter().sum::<f32>() / n as f32).collect(),
    }
}

pub fn resize_plane(p: &[f32], w: usize, h: usize, ow: usize, oh: usize, align: bool, out: &mut Vec<f32>) {
    let map = |o: usize, n: usize, m: usize| {
        let s = if align {
            if m > 1 { o as f32 * (n - 1) as f32 / (m - 1) as f32 } else { 0.0 }
        } else {
            ((o as f32 + 0.5) * n as f32 / m as f32 - 0.5).max(0.0)
        };
        let i = (s as usize).min(n - 1);
        (i, (i + 1).min(n - 1), s - i as f32)
    };
    let xs: Vec<_> = (0..ow).map(|x| map(x, w, ow)).collect();
    for y in 0..oh {
        let (a, b, t) = map(y, h, oh);
        let (ra, rb) = (&p[a * w..(a + 1) * w], &p[b * w..(b + 1) * w]);
        for &(i, j, u) in &xs {
            let top = ra[i] + (ra[j] - ra[i]) * u;
            let bot = rb[i] + (rb[j] - rb[i]) * u;
            out.push(top + (bot - top) * t);
        }
    }
}

fn resize(x: &Tensor, oh: usize, ow: usize, align: bool) -> Tensor {
    let (c, h, w) = (x.shape[1], x.shape[2], x.shape[3]);
    if (h, w) == (oh, ow) {
        return x.clone();
    }
    let mut data = Vec::with_capacity(c * oh * ow);
    for p in x.data.chunks_exact(h * w) {
        resize_plane(p, w, h, ow, oh, align, &mut data);
    }
    Tensor { shape: vec![1, c, oh, ow], data }
}

fn layernorm(x: &Tensor, g: &Tensor, b: &Tensor, eps: f32) -> Tensor {
    let w = g.data.len();
    let mut data = Vec::with_capacity(x.data.len());
    for r in x.data.chunks_exact(w) {
        let m = r.iter().sum::<f32>() / w as f32;
        let v = r.iter().map(|t| (t - m) * (t - m)).sum::<f32>() / w as f32;
        let k = 1.0 / (v + eps).sqrt();
        data.extend(r.iter().zip(&g.data).zip(&b.data).map(|((t, g), b)| (t - m) * k * g + b));
    }
    Tensor { shape: x.shape.clone(), data }
}

// ---------------------------------------------------------------- matrix product

const NR: usize = 8;
const MR: usize = 4;

/// c[m x n] += a[m x k] * b[k x n]; rows of `a` are `ra` apart. `b` is packed in NR-wide panels.
fn gemm(m: usize, k: usize, n: usize, a: &[f32], ra: usize, b: &[f32], c: &mut [f32], scratch: &mut Vec<f32>) {
    const KC: usize = 256;
    const NC: usize = 1024;
    let mut pa = vec![0f32; MR * KC];
    for jc in (0..n).step_by(NC) {
        let nc = NC.min(n - jc);
        for pc in (0..k).step_by(KC) {
            let kc = KC.min(k - pc);
            let panels = nc.div_ceil(NR);
            scratch.clear();
            scratch.resize(panels * NR * kc, 0.0);
            for p in 0..panels {
                let j0 = p * NR;
                let w = NR.min(nc - j0);
                let dst = &mut scratch[p * NR * kc..(p + 1) * NR * kc];
                for q in 0..kc {
                    let s = (pc + q) * n + jc + j0;
                    dst[q * NR..q * NR + w].copy_from_slice(&b[s..s + w]);
                }
            }
            for i in (0..m).step_by(MR) {
                let mr = MR.min(m - i);
                for q in 0..kc {
                    for r in 0..MR {
                        pa[q * MR + r] = if r < mr { a[(i + r) * ra + pc + q] } else { 0.0 };
                    }
                }
                for p in 0..panels {
                    let j0 = p * NR;
                    let w = NR.min(nc - j0);
                    let acc = kernel(kc, &pa, &scratch[p * NR * kc..(p + 1) * NR * kc]);
                    for r in 0..mr {
                        let s = (i + r) * n + jc + j0;
                        for (d, v) in c[s..s + w].iter_mut().zip(&acc[r]) {
                            *d += v;
                        }
                    }
                }
            }
        }
    }
}

#[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
#[inline(always)]
fn kernel(kc: usize, a: &[f32], b: &[f32]) -> [[f32; NR]; MR] {
    use core::arch::wasm32::*;
    assert!(a.len() >= kc * MR && b.len() >= kc * NR);
    let mut out = [[0f32; NR]; MR];
    // SAFETY: the assertion above bounds every pointer offset used in the loop.
    unsafe {
        let mut acc = [[f32x4_splat(0.0); 2]; MR];
        let (mut pa, mut pb) = (a.as_ptr(), b.as_ptr());
        for _ in 0..kc {
            let b0 = v128_load(pb as *const v128);
            let b1 = v128_load(pb.add(4) as *const v128);
            macro_rules! row {
                ($r:expr) => {
                    let s = v128_load32_splat(pa.add($r) as *const u32);
                    acc[$r][0] = f32x4_add(acc[$r][0], f32x4_mul(s, b0));
                    acc[$r][1] = f32x4_add(acc[$r][1], f32x4_mul(s, b1));
                };
            }
            row!(0);
            row!(1);
            row!(2);
            row!(3);
            pa = pa.add(MR);
            pb = pb.add(NR);
        }
        for r in 0..MR {
            v128_store(out[r].as_mut_ptr() as *mut v128, acc[r][0]);
            v128_store(out[r].as_mut_ptr().add(4) as *mut v128, acc[r][1]);
        }
    }
    out
}

#[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
#[inline(always)]
fn kernel(kc: usize, a: &[f32], b: &[f32]) -> [[f32; NR]; MR] {
    let mut acc = [[0f32; NR]; MR];
    for (x, y) in a.chunks_exact(MR).zip(b.chunks_exact(NR)).take(kc) {
        for r in 0..MR {
            for j in 0..NR {
                acc[r][j] += x[r] * y[j];
            }
        }
    }
    acc
}

fn matmul(a: &Tensor, b: &Tensor) -> Tensor {
    let (ra, rb) = (a.shape.len(), b.shape.len());
    let (m, k) = (a.shape[ra - 2], a.shape[ra - 1]);
    let n = b.shape[rb - 1];
    let batch: usize = a.shape[..ra - 2].iter().product();
    let mut shape = a.shape.clone();
    shape[ra - 1] = n;
    let mut data = vec![0f32; batch * m * n];
    let mut tmp = Vec::new();
    let step = if rb > 2 { k * n } else { 0 };
    for i in 0..batch {
        gemm(m, k, n, &a.data[i * m * k..], k, &b.data[i * step..], &mut data[i * m * n..(i + 1) * m * n], &mut tmp);
    }
    Tensor { shape, data }
}

// ---------------------------------------------------------------- convolution

fn conv(x: &Tensor, w: &Tensor, b: Option<&Tensor>, a: &[i32]) -> Tensor {
    let (s, pad, dil, g) = (a[0] as usize, a[1] as usize, a[2] as usize, a[3] as usize);
    let (c, h, wd) = (x.shape[1], x.shape[2], x.shape[3]);
    let (oc, ic, k) = (w.shape[0], w.shape[1], w.shape[2]);
    let span = dil * (k - 1) + 1;
    let (oh, ow) = ((h + 2 * pad - span) / s + 1, (wd + 2 * pad - span) / s + 1);
    let mut data = vec![0f32; oc * oh * ow];
    if g == c && ic == 1 {
        depthwise(x, w, s, pad, dil, &mut data, oh, ow);
    } else if k == 1 && s == 1 && pad == 0 && g == 1 {
        gemm(oc, c, oh * ow, &w.data, c, &x.data, &mut data, &mut Vec::new());
    } else {
        // Work in horizontal bands so the unfolded patch matrix stays small.
        let band = (65536 / (ow * ic * k * k / 8 + 1)).clamp(1, oh);
        let mut col: Vec<f32> = Vec::new();
        let mut part: Vec<f32> = Vec::new();
        let mut tmp = Vec::new();
        for gi in 0..g {
            for y0 in (0..oh).step_by(band) {
                let rows = band.min(oh - y0);
                col.clear();
                col.resize(ic * k * k * rows * ow, 0.0);
                for ch in 0..ic {
                    let p = &x.data[(gi * ic + ch) * h * wd..(gi * ic + ch + 1) * h * wd];
                    for ky in 0..k {
                        for kx in 0..k {
                            let d = (ch * k * k + ky * k + kx) * rows * ow;
                            for r in 0..rows {
                                let sy = ((y0 + r) * s + ky * dil) as isize - pad as isize;
                                if sy < 0 || sy >= h as isize {
                                    continue;
                                }
                                let line = &p[sy as usize * wd..(sy as usize + 1) * wd];
                                let dst = &mut col[d + r * ow..d + (r + 1) * ow];
                                let off = (kx * dil) as isize - pad as isize;
                                if s == 1 {
                                    let lo = (-off).max(0) as usize;
                                    let hi = ((wd as isize - off).min(ow as isize)).max(lo as isize) as usize;
                                    dst[lo..hi].copy_from_slice(
                                        &line[(lo as isize + off) as usize..(hi as isize + off) as usize],
                                    );
                                } else {
                                    for (i, v) in dst.iter_mut().enumerate() {
                                        let sx = (i * s) as isize + off;
                                        if sx >= 0 && sx < wd as isize {
                                            *v = line[sx as usize];
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                let og = oc / g;
                part.clear();
                part.resize(og * rows * ow, 0.0);
                let ws = &w.data[gi * og * ic * k * k..];
                gemm(og, ic * k * k, rows * ow, ws, ic * k * k, &col, &mut part, &mut tmp);
                for o in 0..og {
                    let d = ((gi * og + o) * oh + y0) * ow;
                    data[d..d + rows * ow].copy_from_slice(&part[o * rows * ow..(o + 1) * rows * ow]);
                }
            }
        }
    }
    if let Some(b) = b {
        for (p, v) in data.chunks_exact_mut(oh * ow).zip(&b.data) {
            p.iter_mut().for_each(|t| *t += v);
        }
    }
    Tensor { shape: vec![1, oc, oh, ow], data }
}

#[allow(clippy::too_many_arguments)]
fn depthwise(x: &Tensor, w: &Tensor, s: usize, pad: usize, dil: usize, out: &mut [f32], oh: usize, ow: usize) {
    let (h, wd, k) = (x.shape[2], x.shape[3], w.shape[2]);
    for (ch, dst) in out.chunks_exact_mut(oh * ow).enumerate() {
        let p = &x.data[ch * h * wd..(ch + 1) * h * wd];
        for ky in 0..k {
            for kx in 0..k {
                let c = w.data[(ch * k + ky) * k + kx];
                let off = (kx * dil) as isize - pad as isize;
                for y in 0..oh {
                    let sy = (y * s + ky * dil) as isize - pad as isize;
                    if sy < 0 || sy >= h as isize {
                        continue;
                    }
                    let line = &p[sy as usize * wd..(sy as usize + 1) * wd];
                    let d = &mut dst[y * ow..(y + 1) * ow];
                    if s == 1 {
                        let lo = (-off).max(0) as usize;
                        let hi = ((wd as isize - off).min(ow as isize)).max(lo as isize) as usize;
                        let src = &line[(lo as isize + off) as usize..(hi as isize + off) as usize];
                        for (t, v) in d[lo..hi].iter_mut().zip(src) {
                            *t += c * v;
                        }
                    } else {
                        for (i, t) in d.iter_mut().enumerate() {
                            let sx = (i * s) as isize + off;
                            if sx >= 0 && sx < wd as isize {
                                *t += c * line[sx as usize];
                            }
                        }
                    }
                }
            }
        }
    }
}

/// Transposed convolution with kernel == stride and no padding (the only form used).
fn conv_transpose(x: &Tensor, w: &Tensor, b: Option<&Tensor>, s: usize) -> Tensor {
    let (c, h, wd) = (x.shape[1], x.shape[2], x.shape[3]);
    let oc = w.shape[1];
    // weights: [in, out, s, s] -> [out*s*s, in]
    let mut t = vec![0f32; w.data.len()];
    for i in 0..c {
        for j in 0..oc * s * s {
            t[j * c + i] = w.data[i * oc * s * s + j];
        }
    }
    let mut m = vec![0f32; oc * s * s * h * wd];
    gemm(oc * s * s, c, h * wd, &t, c, &x.data, &mut m, &mut Vec::new());
    let (oh, ow) = (h * s, wd * s);
    let mut data = vec![0f32; oc * oh * ow];
    for o in 0..oc {
        let bias = b.map_or(0.0, |b| b.data[o]);
        for ky in 0..s {
            for kx in 0..s {
                let src = &m[((o * s + ky) * s + kx) * h * wd..];
                for y in 0..h {
                    for xx in 0..wd {
                        data[(o * oh + y * s + ky) * ow + xx * s + kx] = src[y * wd + xx] + bias;
                    }
                }
            }
        }
    }
    Tensor { shape: vec![1, oc, oh, ow], data }
}
