//! cargo run --release --example nn model.gsu in0.bin:1,3,320,320 [...] out-prefix   (raw little-endian f32)
use gosu_core::nn::{Model, Tensor};
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let m = Model::parse(&std::fs::read(&a[1]).unwrap()).expect("model");
    let feeds = a[2..a.len() - 1]
        .iter()
        .map(|s| {
            let (f, d) = s.split_once(':').unwrap();
            let data = std::fs::read(f).unwrap().chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect();
            Tensor { shape: d.split(',').map(|v| v.parse().unwrap()).collect(), data }
        })
        .collect();
    let t = std::time::Instant::now();
    for (i, o) in m.run(feeds).iter().enumerate() {
        let b: Vec<u8> = o.data.iter().flat_map(|v| v.to_le_bytes()).collect();
        std::fs::write(format!("{}{}.bin", a[a.len() - 1], i), b).unwrap();
        println!("{:?}", o.shape);
    }
    println!("{:?}", t.elapsed());
}
