// The front page, laid out like a magazine cover. One photo fills the screen and the headline stands inside it, behind the
// person or the hills in front. The next photos wait as they were taken. The nearest one grows, light runs through it from
// the brightest and farthest part to the closest, and the headline grows out from behind. Nothing finished ever turns back.
// demo/<l|p><n><a|b|d|m>: wide or tall screen; after, before, distance, and what stands in front of the headline.
const N = 8, GROW = 1500, LIGHT = 2400, CYCLE = 6400;
// the headline takes its tint from each photo: pale from its light, or dark where the sky behind it is bright
const INK = ['fff1c2', 'ffe9c6', 'e4fff0', 'f6ffc4', 'ffe6f1', 'd3f3ff', '2a1003', 'f1f7ff'].map((c) => [0, 2, 4].map((i) => parseInt(c.slice(i, i + 2), 16) / 255));
const VS = `#version 300 es
in vec2 p;uniform vec4 w;uniform vec2 s;out vec2 u;
void main(){u=p;vec2 q=(w.xy+p*w.zw)/s*2.-1.;gl_Position=vec4(q.x,-q.y,0,1);}`;
const PLACE = `#version 300 es
precision highp float;
in vec2 u;out vec4 o;
uniform sampler2D A,B,D,M,T;uniform vec4 r,b;uniform vec2 m;uniform float c,t,z,ih,g,al,sh;uniform vec3 v3;
// left half of D: how near a thing is; right half: when the light reaches what is behind (red) and what stands in front (green)
float near(vec2 q){return texture(D,vec2(clamp(q.x,.004,.996)*.5,q.y)).r;}
// where in the photo a point of the screen looks, near things moving more than far ones
vec2 place(vec2 u){
  float a=r.z/r.w/ih;vec2 q=(u-.5)*(a>1.?vec2(1,1./a):vec2(a,1))/z+.5;
  float d=.5;for(int i=0;i<5;i++)d=near(q+m*(d-.4));
  return q+m*(d-.4);
}
`;
const PHOTO = `${PLACE}
void main(){
  vec2 v=place(u);
  vec3 f=texture(A,v).rgb,b=texture(B,v).rgb;
  vec2 q=texture(D,vec2(.5+clamp(v.x,.004,.996)*.5,v.y)).rg;
  float w=mix(q.x,q.y,texture(M,v).r),e=smoothstep(0.,.32,t*1.32-w);
  vec3 k=mix(b,f,e)+f*e*(1.-e)*1.;
  // a darker foot for the words, over the big photo only: the waiting ones are shown exactly as they are
  float y0=gl_FragCoord.y/v3.z,y1=(v3.y-gl_FragCoord.y)/(130.*v3.x);
  k*=1.-sh*(.8*pow(1.-clamp(y0,0.,1.),.85)+.34*(1.-clamp(y1,0.,1.)));
  vec2 h=r.zw*.5,x=abs((u-.5)*r.zw)-h+c;float l=length(max(x,0.))+min(max(x.x,x.y),0.)-c;
  k=mix(k,vec3(1),smoothstep(-g-.7,-g+.7,l)*step(.01,g));
  float y=clamp(.5-l,0.,1.)*al;o=vec4(k*y,y);
}`;

// one letter: b is its place in the sheet of letters; whatever stands in front of it hides it, unless sh is 0
const LETTER = `${PLACE}
uniform vec3 ink;
void main(){
  vec2 x=vec2(gl_FragCoord.x,v3.y-gl_FragCoord.y);
  float l=texture(T,b.xy+u*b.zw).r*(1.-sh*texture(M,place((x-r.xy)/r.zw)).r);
  o=vec4(ink*l,l);
}`;

/** @param {HTMLElement} box @param {(path: string) => string} here @param {() => boolean} on @param {boolean} calm */
export function front(box, here, on, calm) {
  const cv = document.createElement('canvas'), gl = !calm && cv.getContext('webgl2', { alpha: false, antialias: false, powerPreference: 'low-power' }), title = document.querySelector('#hello h1'), hello = document.getElementById('hello');
  const wide = () => box.clientWidth > box.clientHeight, still = () => {
    const im = document.createElement('img');
    (im.alt = ''), (im.src = here(`demo/${wide() ? 'l' : 'p'}1a.webp`));
    (box.className = 'still'), box.replaceChildren(im);
  };
  if (!gl) return still();
  const make = (type, code) => { const s = gl.createShader(type); gl.shaderSource(s, code); gl.compileShader(s); return s; };
  const program = (code) => {
    const P = gl.createProgram();
    gl.attachShader(P, make(gl.VERTEX_SHADER, VS)), gl.attachShader(P, make(gl.FRAGMENT_SHADER, code)), gl.bindAttribLocation(P, 0, 'p'), gl.linkProgram(P);
    if (!gl.getProgramParameter(P, gl.LINK_STATUS)) return null;
    gl.useProgram(P);
    ['A', 'B', 'D', 'M', 'T'].forEach((n, i) => gl.uniform1i(gl.getUniformLocation(P, n), i));
    return [P, Object.fromEntries(['w', 'r', 'b', 's', 'm', 'c', 't', 'z', 'ih', 'g', 'al', 'sh', 'v3', 'ink'].map((n) => [n, gl.getUniformLocation(P, n)]))];
  };
  const photo = program(PHOTO), letter = program(LETTER);
  if (!photo || !letter) return still();
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0), gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.enable(gl.BLEND), gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  cv.addEventListener('webglcontextlost', () => ((dead = true), still()));
  box.append(cv);

  let dead = false, set = '', cur = -1, c = GROW, first = true, last = 0, time = 0, W = 0, H = 0, dpr = 1, cards = { n: 0 }, slow = 0, px = 0, py = 0, tx = 0, ty = 0;
  const kept = new Map(), little = new Map(), mod = (i) => ((i % N) + N) % N, clamp = (v) => Math.min(1, Math.max(0, v)), swing = (k) => (k < 0.5 ? 16 * k ** 5 : 1 - (2 - 2 * k) ** 5 / 2);
  const picture = async (name) => {
    const b = await (await fetch(here(`demo/${name}.webp`))).blob();
    return createImageBitmap(b);
  };
  const need = (i) => {
    i = mod(i);
    if (kept.has(i)) return kept.get(i);
    const e = { ready: false, tex: [] }, of = set;
    kept.set(i, e);
    Promise.all(['a', 'b', 'd', 'm'].map((k) => picture(`${of}${i + 1}${k}`))).then((ims) => {
      if (kept.get(i) !== e || dead) return;
      e.tex = ims.map((im, k) => {
        const t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
        for (const s of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, s, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, k < 2 ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
        if (k < 2) gl.generateMipmap(gl.TEXTURE_2D);
        else if (k === 2) e.ratio = im.width / 2 / im.height;
        else e.front = shape(im);
        im.close();
        return t;
      });
      e.ready = true;
    }).catch(() => kept.get(i) === e && setTimeout(() => kept.get(i) === e && kept.delete(i), 3000));
    return e;
  };
  // waiting photos are drawn small, from small copies: only the one on screen and the one to come are held in full
  const small = (i) => {
    i = mod(i);
    if (little.has(i)) return little.get(i);
    const e = { ready: false, tex: [] }, of = set;
    little.set(i, e);
    picture(`${of}${i + 1}b`).then((im) => {
      if (little.get(i) !== e || dead) return;
      const k = Math.min(1, 420 / Math.max(im.width, im.height)), s = Object.assign(document.createElement('canvas'), { width: Math.round(im.width * k), height: Math.round(im.height * k) }), t = gl.createTexture();
      s.getContext('2d').drawImage(im, 0, 0, s.width, s.height), im.close();
      gl.bindTexture(gl.TEXTURE_2D, t), gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, s);
      for (const q of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, q, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR), gl.generateMipmap(gl.TEXTURE_2D);
      Object.assign(e, { tex: [t, t, t], ratio: s.width / s.height, ready: true });
    }).catch(() => little.get(i) === e && setTimeout(() => little.delete(i), 3000));
    return e;
  };
  const drop = (keep) => kept.forEach((e, i) => keep.includes(i) || (e.tex.forEach((t) => gl.deleteTexture(t)), kept.delete(i)));
  // ---- the headline
  const WORDS = [...title.children].map((n) => n.textContent.trim()), sheet = gl.createTexture();
  let letters = [], tall = 0, text = { top: 0, foot: 0, pad: 0 };
  const shape = (im) => {
    const w = 64, h = Math.round((64 * im.height) / im.width), s = Object.assign(document.createElement('canvas'), { width: w, height: h }), x = s.getContext('2d', { willReadFrequently: true });
    x.drawImage(im, 0, 0, w, h);
    return { w, h, px: x.getImageData(0, 0, w, h).data };
  };
  // every line fills the width, so a short one comes out larger
  const write = () => {
    const TOP = 0.85, LOW = 0.11, GAP = 0.022, TIGHT = 0.055, s = document.createElement('canvas'), x = s.getContext('2d'), font = (n) => (x.font = `900 ${n}px Poster, "Apple SD Gothic Neo", "Noto Sans KR", sans-serif`), step = (ch) => (ch === ' ' ? 20 : x.measureText(ch).width) / 100;
    font(100);
    const lines = (wide() ? [WORDS.join(' ')] : WORDS).map((l) => { const w = [...l].map(step); return { l, w, em: w.reduce((a, b) => a + b - TIGHT, TIGHT) }; }), full = W - text.pad * 2;
    lines.forEach((l) => (l.n = full / l.em));
    const all = lines.reduce((a, l) => a + l.n * (TOP + LOW), 0) + full * GAP * (lines.length - 1), fit = Math.min(1, (text.foot - text.top) / all);
    (letters = []), (tall = all * fit);
    let y = 0, sy = 0;
    lines.forEach((l, row) => {
      let at = 0, sx = 0;
      (l.n *= fit), (l.y = sy);
      [...l.l].forEach((ch, i) => { const w = l.w[i] * l.n; if (ch !== ' ') letters.push({ ch, row, n: l.n, sx, box: [at, y, w, l.n * (TOP + LOW)] }); (at += w - TIGHT * l.n), (sx += Math.ceil(w * dpr) + 2); });
      (y += l.n * (TOP + LOW) + full * fit * GAP), (sy += Math.ceil(l.n * dpr * (TOP + LOW)) + 4), (l.wide = sx);
    });
    (s.width = Math.max(...lines.map((l) => l.wide))), (s.height = sy), (x.fillStyle = '#000'), x.fillRect(0, 0, s.width, s.height), (x.fillStyle = '#fff');
    for (const l of letters) {
      const sy = lines[l.row].y, h = l.box[3] * dpr;
      font(l.n * dpr), x.fillText(l.ch, l.sx, sy + l.n * dpr * TOP), (l.b = [l.sx / s.width, sy / s.height, (l.box[2] * dpr) / s.width, h / s.height]);
    }
    gl.activeTexture(gl.TEXTURE0), gl.bindTexture(gl.TEXTURE_2D, sheet), gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, s);
    for (const q of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, q, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    kept.forEach((e) => delete e.at);
  };
  // as high as the thing in front allows: it may cut into the letters; a line that would lose one steps in front of it instead
  const height = (e) => {
    const { w, h, px } = e.front, a = W / H / e.ratio, sx = (a > 1 ? 1 : a) / 1.08, sy = (a > 1 ? 1 / a : 1) / 1.08, hid = ([x, y, lw, lh], top) => {
      let sum = 0;
      for (let i = 0; i < 4; i++) for (let j = 0; j < 6; j++) {
        const u = ((text.pad + x + (lw * (i + 0.5)) / 4) / W - 0.5) * sx + 0.5, v = ((top + y + (lh * (j + 0.5)) / 6) / H - 0.5) * sy + 0.5;
        sum += px[(Math.min(h - 1, Math.max(0, Math.floor(v * h))) * w + Math.min(w - 1, Math.max(0, Math.floor(u * w)))) * 4];
      }
      return sum / 24 / 255;
    };
    let best = 1e9, found = { y: text.top, over: [] };
    for (let t = text.top; t <= Math.max(text.top, text.foot - tall); t += 4) {
      const q = letters.map((l) => hid(l.box, t)), over = WORDS.map((_, row) => letters.some((l, i) => l.row === row && q[i] > 0.5)), kept = q.map((v, i) => (over[letters[i].row] ? 0 : v));
      const mean = kept.reduce((p, c) => p + c, 0) / q.length, cost = Math.abs(mean - 0.1) + Math.max(0, Math.max(...kept) - 0.34) * 1.6 + over.filter(Boolean).length * 0.1 + Math.abs(t / H - 0.24) * 0.06;
      if (cost < best) (best = cost), (found = { y: t, over });
    }
    return found;
  };
  const say = (e, since, o) => {
    const { over } = (e.at ??= height(e));
    gl.useProgram(letter[0]);
    frame(letter[1], e, 0, 0, W, H, o), gl.activeTexture(gl.TEXTURE4), gl.bindTexture(gl.TEXTURE_2D, sheet), gl.activeTexture(gl.TEXTURE0);
    const U = letter[1], mx = o.m * 0.2 * (px + 0.014 * Math.sin(time * 0.42)) * W, my = o.m * 0.2 * (py + 0.008 * Math.cos(time * 0.33)) * H;
    gl.uniform3f(U.ink, ...INK[o.i]);
    letters.forEach((l, i) => {
      // each letter shoots up from its foot, a touch too far, and settles
      const k = clamp((since - i * 70) / 950) - 1, e = 1 + 2 * k ** 3 + k ** 2, [x, y, w, h] = l.box;
      if (k === -1) return;
      gl.uniform4f(U.w, (text.pad + x + mx) * dpr, (o.y + y + my + h * (1 - e)) * dpr, w * dpr, h * e * dpr), gl.uniform4f(U.b, ...l.b), gl.uniform1f(U.sh, over[l.row] ? 0 : 1);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    });
    gl.useProgram(photo[0]);
  };
  const size = () => {
    (W = box.clientWidth), (H = box.clientHeight), (dpr = Math.min(devicePixelRatio || 1, W * H > 9e5 ? 1.5 : 2) * (slow > 1 ? 0.6 : 1));
    (cv.width = Math.round(W * dpr)), (cv.height = Math.round(H * dpr)), gl.viewport(0, 0, cv.width, cv.height);
    const s = wide() ? 'l' : 'p', pad = parseFloat(getComputedStyle(hello).paddingLeft), low = H < 480, side = W >= 860 || low;
    if (s !== set) (set = s), drop([]), little.forEach((e) => e.tex[0] && gl.deleteTexture(e.tex[0])), little.clear();
    // the waiting photos: at the right foot, or above the words on a phone
    const ch = low ? Math.min(84, H * 0.22) : side ? Math.min(132, H * 0.19) : Math.min(78, H * 0.11), cw = ch * 0.8, gap = side ? 12 : 8, n = 3, foot = hello.offsetTop + hello.offsetHeight - parseFloat(getComputedStyle(hello).paddingBottom);
    cards = { n, cw, ch, gap, x: side ? W - pad - n * (cw + gap) + gap : pad, y: side ? foot - ch : hello.offsetTop - 16 - ch };
    text = { pad, top: document.querySelector('header').offsetHeight + 6, foot: Math.min(hello.offsetTop, side && !low ? 1e9 : cards.y) - 14 };
    write();
  };
  const frame = (U, e, x, y, w, h, o) => {
    e.tex.forEach((t, k) => (gl.activeTexture(gl.TEXTURE0 + k), gl.bindTexture(gl.TEXTURE_2D, t)));
    gl.uniform2f(U.s, cv.width, cv.height), gl.uniform3f(U.v3, dpr, cv.height, Math.min(H * 0.56, 400) * dpr);
    gl.uniform4f(U.r, x * dpr, y * dpr, w * dpr, h * dpr), gl.uniform2f(U.m, o.m * (px + 0.014 * Math.sin(time * 0.42)), o.m * (py + 0.008 * Math.cos(time * 0.33)));
    gl.uniform1f(U.z, o.z), gl.uniform1f(U.ih, e.ratio);
  };
  const quad = (e, x, y, w, h, o) => {
    const U = photo[1];
    frame(U, e, x, y, w, h, o);
    gl.uniform4f(U.w, x * dpr, y * dpr, w * dpr, h * dpr), gl.uniform1f(U.c, (o.c ?? 0) * dpr), gl.uniform1f(U.t, o.t), gl.uniform1f(U.g, (o.g ?? 0) * dpr), gl.uniform1f(U.al, o.al ?? 1), gl.uniform1f(U.sh, o.sh ?? 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  };
  const zoom = (age) => 1.05 + 0.055 * (age / (CYCLE + GROW));
  const draw = () => {
    const n = cur + 1, k = swing(clamp(c / GROW)), e = need(n), start = first ? GROW + 350 : GROW * 0.45, light = clamp((c - start) / LIGHT), q = cards;
    gl.useProgram(photo[0]), gl.clearColor(0.067, 0.067, 0.067, 1), gl.clear(gl.COLOR_BUFFER_BIT);
    const last = kept.get(mod(cur));
    if (k < 1 && last?.ready) {
      const o = { m: 1, t: 1, z: zoom(CYCLE + c), sh: 1, i: mod(cur), y: (last.at ??= height(last)).y };
      quad(last, 0, 0, W, H, o), say(last, 1e5, o);
    }
    if (e.ready) {
      const x = q.n > 0 ? q.x : W / 2, y = q.n > 0 ? q.y : H / 2, w = q.n > 0 ? q.cw : 0, h = q.n > 0 ? q.ch : 0, l = x * (1 - k), t = y * (1 - k);
      quad(e, l, t, (x + w) * (1 - k) + W * k - l, (y + h) * (1 - k) + H * k - t, { m: k, t: light, z: zoom(c), c: 9 + 20 * Math.sin(Math.PI * k) - 9 * k, g: 1.5 * (1 - k), sh: k });
      if (k === 1) say(e, c - start - LIGHT * 0.1, { m: 1, z: zoom(c), i: mod(n), y: (e.at ??= height(e)).y });
    }
    if (q.n > 0) for (let j = q.n; j >= 1; j--) {
      const f = small(n + j), s = j - k, in_ = j === q.n ? k : 1; // the last one comes in while the first one leaves
      if (f.ready) quad(f, q.x + Math.min(s, q.n - 1) * (q.cw + q.gap) + (1 - in_) * 10, q.y, q.cw, q.ch, { m: 0, t: 0, z: 1.05, c: 9, g: 1.5, al: in_ });
    }
  };
  const tick = (now) => {
    if (dead) return;
    requestAnimationFrame(tick);
    const dt = Math.min(now - last, 60);
    last = now;
    if (!on() || document.hidden) return void (kept.size && !on() && (drop([]), (c = Math.max(c, GROW))));
    if (!W) size();
    const e = need(cur + 1);
    if (!e.ready) return;
    cv.classList.add('on'), hello.classList.add('live');
    (time += dt / 1000), (px += (tx - px) * 0.05), (py += (ty - py) * 0.05);
    const after = need(cur + 2);
    c = c + dt >= CYCLE && !after.ready ? CYCLE - 1 : c + dt;
    if (c >= CYCLE) (cur = mod(cur + 1)), (c = 0), (first = false), drop([cur, cur + 1, cur + 2].map(mod));
    draw();
    // a slow graphics chip gets fewer pixels, not fewer frames
    if (slow < 90 && dt > 30) { if (++slow === 90) (slow = 1e3), size(), draw(); } else if (slow < 90) slow = Math.max(0, slow - 0.5);
  };
  new ResizeObserver(() => W && !dead && (size(), draw())).observe(box);
  document.fonts?.load('900 99px Poster', WORDS[0]).then(() => W && !dead && (size(), draw()));
  box.addEventListener('pointermove', (e) => e.pointerType === 'mouse' && ((tx = -(e.clientX / W - 0.5) * 0.035), (ty = -(e.clientY / H - 0.5) * 0.02)));
  box.addEventListener('click', () => c > GROW + LIGHT && need(cur + 2).ready && (c = CYCLE - 1));
  requestAnimationFrame(tick);
}
