//! Plane filters. Planes are `w*h` f32 slices; everything is single threaded and bounds checked.

#[inline(always)]
pub fn smooth(x: f32, lo: f32, hi: f32) -> f32 {
    let u = ((x - lo) / (hi - lo)).clamp(0.0, 1.0);
    u * u * (3.0 - 2.0 * u)
}

#[inline(always)]
pub fn exp2(x: f32) -> f32 {
    let x = x.clamp(-60.0, 60.0);
    let f = x.floor();
    let t = x - f;
    let p = 1.0 + t * (0.693_147_2 + t * (0.240_226_5 + t * (0.055_504_1 + t * (0.009_618_1 + t * 0.001_341_1))));
    f32::from_bits(((f as i32 + 127) << 23) as u32) * p
}

pub fn s2l(x: f32) -> f32 {
    if x <= 0.04045 { x / 12.92 } else { ((x + 0.055) / 1.055).powf(2.4) }
}
pub fn l2s(x: f32) -> f32 {
    if x <= 0.003_130_8 { x * 12.92 } else { 1.055 * x.powf(1.0 / 2.4) - 0.055 }
}

/// Sliding mean with replicated borders, radii may differ per axis.
pub fn boxf(p: &[f32], w: usize, h: usize, rx: usize, ry: usize) -> Vec<f32> {
    let mut t = vec![0f32; w * h];
    let k = 1.0 / (2 * rx + 1) as f32;
    for (s, d) in p.chunks_exact(w).zip(t.chunks_exact_mut(w)) {
        let mut acc = s[0] as f64 * rx as f64;
        for i in 0..rx {
            acc += s[i.min(w - 1)] as f64;
        }
        for x in 0..w {
            acc += s[(x + rx).min(w - 1)] as f64;
            d[x] = acc as f32 * k;
            acc -= s[x.saturating_sub(rx)] as f64;
        }
    }
    let mut out = vec![0f32; w * h];
    let k = 1.0 / (2 * ry + 1) as f32;
    let mut acc = vec![0f32; w];
    let row = |y: usize| &t[y * w..(y + 1) * w];
    for (a, v) in acc.iter_mut().zip(row(0)) {
        *a = v * ry as f32;
    }
    for i in 0..ry {
        acc.iter_mut().zip(row(i.min(h - 1))).for_each(|(a, v)| *a += v);
    }
    for y in 0..h {
        acc.iter_mut().zip(row((y + ry).min(h - 1))).for_each(|(a, v)| *a += v);
        out[y * w..(y + 1) * w].iter_mut().zip(&acc).for_each(|(o, a)| *o = a * k);
        acc.iter_mut().zip(row(y.saturating_sub(ry))).for_each(|(a, v)| *a -= v);
    }
    out
}

/// Edge-aware base of `t`, returned as smoothed linear coefficients (base = a*t + b).
pub fn guided(t: &[f32], w: usize, h: usize, rx: usize, ry: usize, eps: f32) -> (Vec<f32>, Vec<f32>) {
    let m = boxf(t, w, h, rx, ry);
    let sq: Vec<f32> = t.iter().map(|v| v * v).collect();
    let s = boxf(&sq, w, h, rx, ry);
    let a: Vec<f32> = s.iter().zip(&m).map(|(s, m)| { let v = (s - m * m).max(0.0); v / (v + eps) }).collect();
    let b: Vec<f32> = a.iter().zip(&m).map(|(a, m)| m * (1.0 - a)).collect();
    (boxf(&a, w, h, rx, ry), boxf(&b, w, h, rx, ry))
}

/// Joint bilateral enlargement of a small map. Each result is a weighted mean of nearby map values,
/// so texture in the photo can place an edge but never invent one.
#[allow(clippy::too_many_arguments)]
pub fn snap(map: &[f32], small: &[f32], mw: usize, mh: usize, guide: &[f32], w: usize, h: usize, range: f32) -> Vec<f32> {
    let k = 1.0 / (2.0 * range * range);
    let mut out = Vec::with_capacity(w * h);
    let (fx, fy) = (mw as f32 / w as f32, mh as f32 / h as f32);
    for y in 0..h {
        let sy = (y as f32 + 0.5) * fy - 0.5;
        let cy = sy.round() as isize;
        for x in 0..w {
            let sx = (x as f32 + 0.5) * fx - 0.5;
            let cx = sx.round() as isize;
            let g = guide[y * w + x];
            let (mut n, mut d) = (0f32, 1e-9f32);
            for j in (cy - 2).max(0)..=(cy + 2).min(mh as isize - 1) {
                let dy = j as f32 - sy;
                for i in (cx - 2).max(0)..=(cx + 2).min(mw as isize - 1) {
                    let dx = i as f32 - sx;
                    let o = j as usize * mw + i as usize;
                    let e = small[o] - g;
                    let q = exp2(-1.442_695 * ((dx * dx + dy * dy) * 0.42 + (e * e * k).min(9.0)));
                    n += q * map[o];
                    d += q;
                }
            }
            out.push(n / d);
        }
    }
    out
}

/// Three box passes approximate a Gaussian of any width at constant cost.
pub fn blur(p: &[f32], w: usize, h: usize, sigma: f32) -> Vec<f32> {
    let r = (((12.0 * sigma * sigma / 3.0 + 1.0).sqrt() - 1.0) / 2.0).round().max(1.0) as usize;
    let a = boxf(p, w, h, r, r);
    let a = boxf(&a, w, h, r, r);
    boxf(&a, w, h, r, r)
}

/// Area-weighted reduction, bilinear when enlarging.
pub fn scale(p: &[f32], w: usize, h: usize, ow: usize, oh: usize) -> Vec<f32> {
    if (w, h) == (ow, oh) {
        return p.to_vec();
    }
    let xs = spans(w, ow);
    let ys = spans(h, oh);
    let mut t = vec![0f32; ow * h];
    for (s, d) in p.chunks_exact(w).zip(t.chunks_exact_mut(ow)) {
        for ((i, ws), o) in xs.iter().zip(d) {
            *o = ws.iter().zip(&s[*i..]).map(|(a, b)| a * b).sum();
        }
    }
    let mut out = vec![0f32; ow * oh];
    for ((i, ws), d) in ys.iter().zip(out.chunks_exact_mut(ow)) {
        for (k, q) in ws.iter().enumerate() {
            let r = &t[(i + k) * ow..(i + k + 1) * ow];
            d.iter_mut().zip(r).for_each(|(o, v)| *o += q * v);
        }
    }
    out
}

/// For every output sample: first input index and normalised weights.
pub fn spans(n: usize, m: usize) -> Vec<(usize, Vec<f32>)> {
    let r = n as f32 / m as f32;
    (0..m)
        .map(|o| {
            if r > 1.0 {
                let (lo, hi) = (o as f32 * r, ((o + 1) as f32 * r).min(n as f32));
                let i = lo as usize;
                let j = (hi.ceil() as usize).clamp(i + 1, n);
                let mut w: Vec<f32> =
                    (i..j).map(|k| ((k + 1) as f32).min(hi) - (k as f32).max(lo)).map(|v| v.max(0.0)).collect();
                let s: f32 = w.iter().sum::<f32>().max(1e-6);
                w.iter_mut().for_each(|v| *v /= s);
                (i, w)
            } else {
                let c = ((o as f32 + 0.5) * r - 0.5).clamp(0.0, (n - 1) as f32);
                let i = c as usize;
                if i + 1 >= n { (n - 1, vec![1.0]) } else { (i, vec![1.0 - c + i as f32, c - i as f32]) }
            }
        })
        .collect()
}

/// Joint non-local means. Weights come from luma `l`; `u` and `v` share them.
/// `sig` is the expected noise deviation per pixel. Rows closer than 4 to the slab edge are approximate.
pub fn nlm(l: &mut [f32], u: &mut [f32], v: &mut [f32], sig: &[f32], w: usize, h: usize, strength: f32) {
    const R: isize = 3;
    let n = w * h;
    let hh = 1.0 / (0.62 * strength.max(0.05)).powi(2);
    let inv: Vec<f32> = sig.iter().map(|s| 1.0 / (s * s).max(1e-9)).collect();
    let mut sw = vec![1f32; n];
    let (mut al, mut au, mut av) = (l.to_vec(), u.to_vec(), v.to_vec());
    let mut d = vec![0f32; n];
    let mut t = vec![0f32; n];
    let mut row = vec![0f32; w];
    for dy in 0..=R {
        for dx in -R..=R {
            if dy == 0 && dx <= 0 {
                continue;
            }
            let (x0, x1) = ((-dx).max(0) as usize, (w as isize - dx.max(0)) as usize);
            if x1 <= x0 + 2 || dy as usize >= h {
                continue;
            }
            let rows = h - dy as usize;
            let m = x1 - x0;
            let sx = (x0 as isize + dx) as usize;
            for y in 0..rows {
                let p = &l[y * w + x0..y * w + x1];
                let q = &l[(y + dy as usize) * w + sx..][..m];
                for ((o, a), b) in d[y * w + x0..y * w + x1].iter_mut().zip(p).zip(q) {
                    *o = (a - b) * (a - b);
                }
            }
            for y in 0..rows {
                let s = &d[y * w + x0..y * w + x1];
                let o = &mut t[y * w + x0..y * w + x1];
                o[0] = s[0] * 2.0 + s[1];
                o[m - 1] = s[m - 1] * 2.0 + s[m - 2];
                for ((o, a), (b, c)) in o[1..m - 1].iter_mut().zip(s).zip(s[1..].iter().zip(&s[2..])) {
                    *o = a + b + c;
                }
            }
            for y in 0..rows {
                let up = y.saturating_sub(1) * w + x0;
                let dn = (y + 1).min(rows - 1) * w + x0;
                let me = y * w + x0;
                let k = &inv[me..me + m];
                for ((((o, a), b), c), k) in
                    row[..m].iter_mut().zip(&t[up..up + m]).zip(&t[me..me + m]).zip(&t[dn..dn + m]).zip(k)
                {
                    let e = (a + b + c) * (1.0 / 9.0) * k - 2.0;
                    *o = exp2(-1.442_695 * hh * e.max(0.0));
                }
                let him = (y + dy as usize) * w + sx;
                macro_rules! acc {
                    ($src:expr, $dst:expr) => {
                        for ((o, s), q) in $dst[me..me + m].iter_mut().zip(&$src[him..him + m]).zip(&row[..m]) {
                            *o += s * q;
                        }
                        for ((o, s), q) in $dst[him..him + m].iter_mut().zip(&$src[me..me + m]).zip(&row[..m]) {
                            *o += s * q;
                        }
                    };
                }
                acc!(l, al);
                acc!(u, au);
                acc!(v, av);
                for (o, q) in sw[me..me + m].iter_mut().zip(&row[..m]) {
                    *o += q;
                }
                for (o, q) in sw[him..him + m].iter_mut().zip(&row[..m]) {
                    *o += q;
                }
            }
        }
    }
    for i in 0..n {
        let k = 1.0 / sw[i];
        l[i] = al[i] * k;
        u[i] = au[i] * k;
        v[i] = av[i] * k;
    }
}

/// Edge-stopping a-trous smoothing of two chroma planes. Removes coloured blotches of up to ~16 px.
pub fn chroma(u: &mut Vec<f32>, v: &mut Vec<f32>, l: &[f32], w: usize, h: usize, sl: f32, sc: f32) {
    let (kl, kc) = (1.0 / (sl * sl), 1.0 / (sc * sc));
    let mut nu = vec![0f32; w * h];
    let mut nv = vec![0f32; w * h];
    let mut sw = vec![0f32; w];
    for step in [1isize, 2, 4, 8] {
        for y in 0..h {
            let me = y * w;
            let (ou, ov) = (&mut nu[me..me + w], &mut nv[me..me + w]);
            ou.copy_from_slice(&u[me..me + w]);
            ov.copy_from_slice(&v[me..me + w]);
            sw.fill(1.0);
            for (dy, dx) in [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)] {
                let yy = y as isize + dy * step;
                if yy < 0 || yy >= h as isize {
                    continue;
                }
                let off = dx * step;
                let (x0, x1) = ((-off).max(0) as usize, (w as isize - off.max(0)).max(0) as usize);
                if x1 <= x0 {
                    continue;
                }
                let base = if dx != 0 && dy != 0 { 0.25 } else { 0.5 };
                let s = (yy as usize * w) as isize + x0 as isize + off;
                let s = s as usize;
                let m = x1 - x0;
                let (qu, qv, ql) = (&u[s..s + m], &v[s..s + m], &l[s..s + m]);
                let (pu, pv, pl) = (&u[me + x0..me + x1], &v[me + x0..me + x1], &l[me + x0..me + x1]);
                let (ou, ov, ow) = (&mut ou[x0..x1], &mut ov[x0..x1], &mut sw[x0..x1]);
                for i in 0..m {
                    let dl = ql[i] - pl[i];
                    let du = qu[i] - pu[i];
                    let dv = qv[i] - pv[i];
                    let e = dl * dl * kl + (du * du + dv * dv) * kc;
                    let q = base / (1.0 + e * e);
                    ou[i] += q * qu[i];
                    ov[i] += q * qv[i];
                    ow[i] += q;
                }
            }
            for ((a, b), s) in ou.iter_mut().zip(ov.iter_mut()).zip(&sw) {
                *a /= s;
                *b /= s;
            }
        }
        std::mem::swap(u, &mut nu);
        std::mem::swap(v, &mut nv);
    }
}

/// [1 2 1] binomial in both directions.
pub fn binomial(p: &[f32], w: usize, h: usize) -> Vec<f32> {
    let mut t = vec![0f32; w * h];
    for (s, d) in p.chunks_exact(w).zip(t.chunks_exact_mut(w)) {
        if w < 3 {
            d.copy_from_slice(s);
            continue;
        }
        d[0] = (s[0] * 3.0 + s[1]) * 0.25;
        d[w - 1] = (s[w - 1] * 3.0 + s[w - 2]) * 0.25;
        for ((o, a), (b, c)) in d[1..w - 1].iter_mut().zip(s).zip(s[1..].iter().zip(&s[2..])) {
            *o = (a + c) * 0.25 + b * 0.5;
        }
    }
    let mut out = vec![0f32; w * h];
    for y in 0..h {
        let (a, b, c) = (y.saturating_sub(1) * w, y * w, (y + 1).min(h - 1) * w);
        for (((o, a), b), c) in
            out[b..b + w].iter_mut().zip(&t[a..a + w]).zip(&t[b..b + w]).zip(&t[c..c + w])
        {
            *o = (a + c) * 0.25 + b * 0.5;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Straightforward window mean with repeated borders.
    fn plain(p: &[f32], w: usize, h: usize, rx: i32, ry: i32) -> Vec<f32> {
        let mut o = Vec::new();
        for y in 0..h as i32 {
            for x in 0..w as i32 {
                let mut s = 0.0;
                for j in -ry..=ry {
                    for i in -rx..=rx {
                        s += p[(y + j).clamp(0, h as i32 - 1) as usize * w + (x + i).clamp(0, w as i32 - 1) as usize];
                    }
                }
                o.push(s / ((2 * rx + 1) * (2 * ry + 1)) as f32);
            }
        }
        o
    }

    #[test]
    fn box_mean_matches_definition() {
        let (w, h) = (23, 17);
        let p: Vec<f32> = (0..w * h).map(|i| ((i * 7919) % 101) as f32 / 100.0).collect();
        for (rx, ry) in [(1, 1), (3, 2), (9, 9), (30, 20)] {
            for (a, b) in boxf(&p, w, h, rx, ry).iter().zip(plain(&p, w, h, rx as i32, ry as i32)) {
                assert!((a - b).abs() < 1e-4, "{rx} {ry}: {a} {b}");
            }
        }
    }

    #[test]
    fn guided_keeps_flat_areas_and_strong_edges() {
        let (w, h) = (64, 32);
        let p: Vec<f32> = (0..w * h).map(|i| if i % w < 32 { 0.2 } else { 0.98 }).collect();
        let (a, b) = guided(&p, w, h, 5, 5, 0.004);
        for i in 0..w * h {
            assert!((a[i] * p[i] + b[i] - p[i]).abs() < 0.03);
        }
        assert!(blur(&vec![0.7; w * h], w, h, 4.0).iter().all(|v| (v - 0.7).abs() < 1e-4));
        assert!(scale(&vec![0.7; w * h], w, h, 200, 90).iter().all(|v| (v - 0.7).abs() < 1e-4));
    }
}
