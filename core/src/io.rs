//! Decoding and encoding. Everything here runs inside the WebAssembly sandbox, so a
//! malformed file can at worst abort this module. Output files carry no source metadata.

use moxcms::{ColorProfile, DataColorSpace, Layout, RenderingIntent, TransformOptions};
use std::io::Cursor;
use zune_core::bytestream::ZCursor;
use zune_core::colorspace::ColorSpace;
use zune_core::options::DecoderOptions;

pub const MAX_PIXELS: usize = 110_000_000;
pub const MAX_SIDE: usize = 32_000;

#[derive(Clone)]
pub enum Px {
    U8(Vec<u8>),
    U16(Vec<u16>),
}

/// Interleaved RGB, sRGB encoded, upright.
#[derive(Clone)]
pub struct Image {
    pub w: usize,
    pub h: usize,
    pub px: Px,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Error {
    Unsupported = 1,
    TooLarge = 2,
    Corrupt = 3,
    Color = 4,
    Encode = 5,
    Empty = 6,
}

fn dims(w: usize, h: usize) -> Result<(), Error> {
    if w == 0 || h == 0 {
        return Err(Error::Corrupt);
    }
    if w > MAX_SIDE || h > MAX_SIDE || w * h > MAX_PIXELS {
        return Err(Error::TooLarge);
    }
    Ok(())
}

pub fn decode(b: &[u8]) -> Result<Image, Error> {
    if b.len() < 16 {
        return Err(Error::Corrupt);
    }
    if b[..3] == [0xff, 0xd8, 0xff] {
        jpeg(b)
    } else if b[..8] == [0x89, b'P', b'N', b'G', 13, 10, 26, 10] {
        png(b)
    } else if &b[..4] == b"RIFF" && &b[8..12] == b"WEBP" {
        webp(b)
    } else if &b[4..8] == b"ftyp" && !matches!(&b[8..12], b"avif" | b"avis") {
        heic(b)
    } else {
        Err(Error::Unsupported)
    }
}

fn jpeg(b: &[u8]) -> Result<Image, Error> {
    let opt = DecoderOptions::default()
        .set_max_width(MAX_SIDE)
        .set_max_height(MAX_SIDE)
        .set_strict_mode(false)
        .jpeg_set_out_colorspace(ColorSpace::RGB);
    let mut d = zune_jpeg::JpegDecoder::new_with_options(ZCursor::new(b), opt);
    d.decode_headers().map_err(|_| Error::Corrupt)?;
    let (w, h) = d.output_dimensions().ok_or(Error::Corrupt)?;
    dims(w, h)?;
    let gray = matches!(d.input_colorspace(), Some(ColorSpace::Luma));
    let icc = d.icc_profile();
    let turn = d.exif().map_or(1, |e| orientation(e));
    let px = d.decode().map_err(|_| Error::Corrupt)?;
    let px = match px.len() / (w * h) {
        3 => px,
        1 => px.iter().flat_map(|&v| [v, v, v]).collect(),
        _ => return Err(Error::Corrupt),
    };
    let mut im = Image { w, h, px: Px::U8(px) };
    if !gray {
        manage(&mut im, icc.as_deref())?;
    }
    Ok(upright(im, turn))
}

fn png(b: &[u8]) -> Result<Image, Error> {
    let mut d = png::Decoder::new_with_limits(Cursor::new(b), png::Limits { bytes: 900_000_000 });
    d.set_transformations(png::Transformations::EXPAND);
    let mut r = d.read_info().map_err(|_| Error::Corrupt)?;
    let (w, h) = (r.info().width as usize, r.info().height as usize);
    dims(w, h)?;
    let icc = r.info().icc_profile.as_ref().map(|v| v.to_vec());
    let turn = r.info().exif_metadata.as_ref().map_or(1, |e| orientation(e));
    let mut buf = vec![0u8; r.output_buffer_size().ok_or(Error::TooLarge)?];
    let f = r.next_frame(&mut buf).map_err(|_| Error::Corrupt)?;
    buf.truncate(f.buffer_size());
    let (color, depth) = r.output_color_type();
    let n = match color {
        png::ColorType::Grayscale => 1,
        png::ColorType::GrayscaleAlpha => 2,
        png::ColorType::Rgb => 3,
        png::ColorType::Rgba => 4,
        _ => return Err(Error::Unsupported),
    };
    let px = if depth == png::BitDepth::Sixteen {
        let v: Vec<u16> = buf.chunks_exact(2).map(|c| u16::from_be_bytes([c[0], c[1]])).collect();
        drop(buf);
        Px::U16(flatten(&v, n, 65535))
    } else {
        Px::U8(flatten(&buf, n, 255))
    };
    let mut im = Image { w, h, px };
    if n > 2 {
        manage(&mut im, icc.as_deref())?;
    }
    Ok(upright(im, turn))
}

fn webp(b: &[u8]) -> Result<Image, Error> {
    let mut d = image_webp::WebPDecoder::new(Cursor::new(b)).map_err(|_| Error::Corrupt)?;
    let (w, h) = d.dimensions();
    let (w, h) = (w as usize, h as usize);
    dims(w, h)?;
    d.set_memory_limit(900_000_000);
    let n = if d.has_alpha() { 4 } else { 3 };
    let mut buf = vec![0u8; d.output_buffer_size().ok_or(Error::TooLarge)?];
    d.read_image(&mut buf).map_err(|_| Error::Corrupt)?;
    let icc = d.icc_profile().ok().flatten();
    let turn = d.exif_metadata().ok().flatten().map_or(1, |e| orientation(&e));
    let mut im = Image { w, h, px: Px::U8(flatten(&buf, n, 255)) };
    manage(&mut im, icc.as_deref())?;
    Ok(upright(im, turn))
}

fn heic(b: &[u8]) -> Result<Image, Error> {
    let opt = DecoderOptions::default()
        .set_max_width(MAX_SIDE)
        .set_max_height(MAX_SIDE)
        .set_num_threads(1);
    let mut d = zune_heic::HeifDecoder::new_with_options(ZCursor::new(b), opt);
    d.decode_headers().map_err(|_| Error::Unsupported)?;
    if let (Some(w), Some(h)) = (d.width(), d.height()) {
        dims(w, h)?;
    }
    let buf = d.decode().map_err(|_| Error::Unsupported)?;
    let (w, h) = (d.width().ok_or(Error::Corrupt)?, d.height().ok_or(Error::Corrupt)?);
    dims(w, h)?;
    let n = d.colorspace().ok_or(Error::Corrupt)?.num_components();
    if buf.len() != w * h * n {
        return Err(Error::Corrupt);
    }
    let icc = d.icc_data().cloned();
    let mut im = Image { w, h, px: Px::U8(flatten(&buf, n, 255)) };
    if n > 2 {
        manage(&mut im, icc.as_deref())?;
    }
    // Rotation and mirroring boxes are applied by the decoder. EXIF orientation is informative only.
    Ok(im)
}

/// Pixels handed over by the browser's own decoder (AVIF, or HEIC on Apple devices).
pub fn from_rgba(w: usize, h: usize, b: &[u8]) -> Result<Image, Error> {
    dims(w, h)?;
    if b.len() != w * h * 4 {
        return Err(Error::Corrupt);
    }
    Ok(Image { w, h, px: Px::U8(flatten(b, 4, 255)) })
}

/// Drop alpha over white and replicate gray.
fn flatten<T: Copy + Into<u32> + TryFrom<u32>>(v: &[T], n: usize, max: u32) -> Vec<T> {
    let mut out = Vec::with_capacity(v.len() / n * 3);
    let over = |c: T, a: T| -> T {
        let (c, a): (u32, u32) = (c.into(), a.into());
        let r = (c as u64 * a as u64 + max as u64 * (max - a) as u64 + max as u64 / 2) / max as u64;
        T::try_from(r as u32).unwrap_or(c_fallback())
    };
    fn c_fallback<T: TryFrom<u32>>() -> T {
        T::try_from(0).ok().unwrap()
    }
    for p in v.chunks_exact(n) {
        match n {
            1 => out.extend_from_slice(&[p[0]; 3]),
            2 => out.extend_from_slice(&[over(p[0], p[1]); 3]),
            3 => out.extend_from_slice(p),
            _ => {
                let a: u32 = p[3].into();
                if a == max {
                    out.extend_from_slice(&p[..3])
                } else {
                    out.extend(p[..3].iter().map(|&c| over(c, p[3])))
                }
            }
        }
    }
    out
}

fn manage(im: &mut Image, icc: Option<&[u8]>) -> Result<(), Error> {
    let Some(icc) = icc.filter(|p| p.len() > 128) else {
        return Ok(());
    };
    // Unreadable profiles are treated as sRGB, which is what every viewer does.
    let Ok(src) = ColorProfile::new_from_slice(icc) else {
        return Ok(());
    };
    if src.color_space != DataColorSpace::Rgb {
        return Ok(());
    }
    let dst = ColorProfile::new_srgb();
    let opt = TransformOptions { rendering_intent: RenderingIntent::RelativeColorimetric, ..Default::default() };
    let row = im.w * 3;
    match &mut im.px {
        Px::U8(v) => {
            let t = src.create_transform_8bit(Layout::Rgb, &dst, Layout::Rgb, opt).map_err(|_| Error::Color)?;
            let mut tmp = vec![0u8; row];
            for r in v.chunks_exact_mut(row) {
                t.transform(r, &mut tmp).map_err(|_| Error::Color)?;
                r.copy_from_slice(&tmp);
            }
        }
        Px::U16(v) => {
            let t = src.create_transform_16bit(Layout::Rgb, &dst, Layout::Rgb, opt).map_err(|_| Error::Color)?;
            let mut tmp = vec![0u16; row];
            for r in v.chunks_exact_mut(row) {
                t.transform(r, &mut tmp).map_err(|_| Error::Color)?;
                r.copy_from_slice(&tmp);
            }
        }
    }
    Ok(())
}

/// Reads only the orientation tag. No other EXIF field is parsed, kept or reported.
pub fn orientation(e: &[u8]) -> u8 {
    let e = e.strip_prefix(b"Exif\0\0").unwrap_or(e);
    let get = |p: usize, n: usize| e.get(p..p + n);
    let le = match get(0, 4) {
        Some([b'I', b'I', 42, 0]) => true,
        Some([b'M', b'M', 0, 42]) => false,
        _ => return 1,
    };
    let u16_ = |p: usize| get(p, 2).map(|b| if le { u16::from_le_bytes([b[0], b[1]]) } else { u16::from_be_bytes([b[0], b[1]]) });
    let u32_ = |p: usize| {
        get(p, 4).map(|b| {
            let a = [b[0], b[1], b[2], b[3]];
            if le { u32::from_le_bytes(a) } else { u32::from_be_bytes(a) }
        })
    };
    let Some(ifd) = u32_(4).map(|v| v as usize).filter(|&v| v < e.len()) else { return 1 };
    let n = u16_(ifd).unwrap_or(0) as usize;
    for i in 0..n.min(512) {
        let p = ifd + 2 + i * 12;
        if u16_(p) == Some(0x0112) {
            return match u16_(p + 8) {
                Some(v @ 1..=8) => v as u8,
                _ => 1,
            };
        }
    }
    1
}

fn turn<T: Copy + Default>(v: &[T], w: usize, h: usize, o: u8) -> Vec<T> {
    let (ow, oh) = if o >= 5 { (h, w) } else { (w, h) };
    let mut out = vec![T::default(); v.len()];
    for y in 0..oh {
        for x in 0..ow {
            let (sx, sy) = match o {
                2 => (w - 1 - x, y),
                3 => (w - 1 - x, h - 1 - y),
                4 => (x, h - 1 - y),
                5 => (y, x),
                6 => (y, h - 1 - x),
                7 => (w - 1 - y, h - 1 - x),
                _ => (w - 1 - y, x),
            };
            let (d, s) = ((y * ow + x) * 3, (sy * w + sx) * 3);
            out[d..d + 3].copy_from_slice(&v[s..s + 3]);
        }
    }
    out
}

pub fn upright(im: Image, o: u8) -> Image {
    if !(2..=8).contains(&o) {
        return im;
    }
    let (w, h) = if o >= 5 { (im.h, im.w) } else { (im.w, im.h) };
    let px = match &im.px {
        Px::U8(v) => Px::U8(turn(v, im.w, im.h, o)),
        Px::U16(v) => Px::U16(turn(v, im.w, im.h, o)),
    };
    Image { w, h, px }
}

impl Image {
    /// Row as three planes of encoded floats.
    pub fn row(&self, y: usize, r: &mut [f32], g: &mut [f32], b: &mut [f32]) {
        let n = self.w * 3;
        macro_rules! go {
            ($v:expr, $k:expr) => {
                for (((p, r), g), b) in $v[y * n..(y + 1) * n].chunks_exact(3).zip(r).zip(g).zip(b) {
                    *r = p[0] as f32 * $k;
                    *g = p[1] as f32 * $k;
                    *b = p[2] as f32 * $k;
                }
            };
        }
        match &self.px {
            Px::U8(v) => go!(v, 1.0 / 255.0),
            Px::U16(v) => go!(v, 1.0 / 65535.0),
        }
    }
    pub fn deep(&self) -> bool {
        matches!(self.px, Px::U16(_))
    }
}

pub enum Format {
    Jpeg(u8),
    Png,
}

pub fn encode(im: &Image, f: Format) -> Result<Vec<u8>, Error> {
    let icc = ColorProfile::new_srgb().encode().map_err(|_| Error::Encode)?;
    let mut out = Vec::new();
    match f {
        Format::Jpeg(q) => {
            let Px::U8(v) = &im.px else { return Err(Error::Encode) };
            let mut e = jpeg_encoder::Encoder::new(&mut out, q);
            e.set_sampling_factor(if q >= 88 { jpeg_encoder::SamplingFactor::F_1_1 } else { jpeg_encoder::SamplingFactor::F_2_2 });
            e.set_optimized_huffman_tables(true);
            e.add_icc_profile(&icc).map_err(|_| Error::Encode)?;
            e.encode(v, im.w as u16, im.h as u16, jpeg_encoder::ColorType::Rgb).map_err(|_| Error::Encode)?;
        }
        Format::Png => {
            let mut info = png::Info::with_size(im.w as u32, im.h as u32);
            info.color_type = png::ColorType::Rgb;
            info.bit_depth = if im.deep() { png::BitDepth::Sixteen } else { png::BitDepth::Eight };
            info.icc_profile = Some(icc.into());
            let mut e = png::Encoder::with_info(&mut out, info).map_err(|_| Error::Encode)?;
            e.set_compression(png::Compression::Fast);
            let mut w = e.write_header().map_err(|_| Error::Encode)?;
            match &im.px {
                Px::U8(v) => w.write_image_data(v),
                Px::U16(v) => {
                    let mut s = w.stream_writer().map_err(|_| Error::Encode)?;
                    use std::io::Write;
                    let mut row = Vec::with_capacity(im.w * 6);
                    for r in v.chunks_exact(im.w * 3) {
                        row.clear();
                        row.extend(r.iter().flat_map(|x| x.to_be_bytes()));
                        s.write_all(&row).map_err(|_| Error::Encode)?;
                    }
                    s.finish()
                }
            }
            .map_err(|_| Error::Encode)?;
            w.finish().map_err(|_| Error::Encode)?;
        }
    }
    Ok(out)
}
