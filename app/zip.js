// Minimal ZIP writer: photos are already compressed, so entries are stored as they are.
const TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n;
});

function crc(b) {
  let c = -1;
  for (let i = 0; i < b.length; i++) c = TABLE[(c ^ b[i]) & 255] ^ (c >>> 8);
  return ~c >>> 0;
}

export class Zip {
  parts = [];
  index = [];
  at = 0;

  add(name, bytes) {
    const n = new TextEncoder().encode(name);
    const f = new DataView(new ArrayBuffer(26));
    // version, UTF-8 flag, stored, fixed 1980-01-01 time so nothing about the moment leaks
    [[0, 20], [2, 0x800], [4, 0], [6, 0], [8, 33]].forEach(([p, v]) => f.setUint16(p, v, true));
    [[10, crc(bytes)], [14, bytes.length], [18, bytes.length]].forEach(([p, v]) => f.setUint32(p, v, true));
    f.setUint16(22, n.length, true);
    const local = [Uint8Array.of(80, 75, 3, 4), f.buffer, n, new Blob([bytes])];
    const tail = new DataView(new ArrayBuffer(14));
    tail.setUint32(10, this.at, true);
    this.index.push(Uint8Array.of(80, 75, 1, 2, 20, 0), f.buffer, tail.buffer, n);
    this.parts.push(...local);
    this.at += 30 + n.length + bytes.length;
    this.count = (this.count ?? 0) + 1;
  }

  blob() {
    const dir = new Blob(this.index);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, this.count, true);
    end.setUint16(10, this.count, true);
    end.setUint32(12, dir.size, true);
    end.setUint32(16, this.at, true);
    return new Blob([...this.parts, dir, end.buffer], { type: 'application/zip' });
  }
}
