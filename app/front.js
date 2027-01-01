// The front page. One photo fills the screen; the next ones wait beside it as they were taken. The nearest one grows,
// and light runs through it from the farthest thing to the closest and leaves it finished. Nothing finished ever turns back.
const N = 8, GROW = 1500, LIGHT = 2400, CYCLE = 6400;
const VS = `#version 300 es
in vec2 p;uniform vec4 r;uniform vec2 s;out vec2 u;
void main(){u=p;vec2 q=(r.xy+p*r.zw)/s*2.-1.;gl_Position=vec4(q.x,-q.y,0,1);}`;
const FS = `#version 300 es
precision highp float;
in vec2 u;out vec4 o;
uniform sampler2D A,B,D;uniform vec4 r;uniform vec2 m;uniform float c,t,z,ih,g,al,sh;uniform vec3 v3;
// left half of D: how near a thing is; right half: when the light reaches it
float near(vec2 q){return texture(D,vec2(clamp(q.x,.004,.996)*.5,q.y)).r;}
void main(){
  float a=r.z/r.w/ih;vec2 q=(u-.5)*(a>1.?vec2(1,1./a):vec2(a,1))/z+.5;
  float d=.5;for(int i=0;i<5;i++)d=near(q+m*(d-.4));
  vec2 v=q+m*(d-.4);
  vec3 f=texture(A,v).rgb,b=texture(B,v).rgb;
  float w=texture(D,vec2(.5+clamp(v.x,.004,.996)*.5,v.y)).r,e=smoothstep(0.,.32,t*1.32-w);
  vec3 k=mix(b,f,e)+f*e*(1.-e)*1.;
  // a darker foot for the words, over the big photo only: the waiting ones are shown exactly as they are
  float y0=gl_FragCoord.y/v3.z,y1=(v3.y-gl_FragCoord.y)/(130.*v3.x);
  k*=1.-sh*(.72*pow(1.-clamp(y0,0.,1.),1.25)+.34*(1.-clamp(y1,0.,1.)));
  vec2 h=r.zw*.5,x=abs((u-.5)*r.zw)-h+c;float l=length(max(x,0.))+min(max(x.x,x.y),0.)-c;
  k=mix(k,vec3(1),smoothstep(-g-.7,-g+.7,l)*step(.01,g));
  float y=clamp(.5-l,0.,1.)*al;o=vec4(k*y,y);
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
  const P = gl.createProgram();
  gl.attachShader(P, make(gl.VERTEX_SHADER, VS)), gl.attachShader(P, make(gl.FRAGMENT_SHADER, FS)), gl.linkProgram(P);
  if (!gl.getProgramParameter(P, gl.LINK_STATUS)) return still();
  gl.useProgram(P);
  const U = Object.fromEntries(['A', 'B', 'D', 'r', 's', 'm', 'c', 't', 'z', 'ih', 'g', 'al', 'sh', 'v3'].map((n) => [n, gl.getUniformLocation(P, n)]));
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
  const at = gl.getAttribLocation(P, 'p');
  gl.enableVertexAttribArray(at), gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
  ['A', 'B', 'D'].forEach((n, i) => gl.uniform1i(U[n], i));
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
    Promise.all(['a', 'b', 'd'].map((k) => picture(`${of}${i + 1}${k}`))).then((ims) => {
      if (kept.get(i) !== e || dead) return;
      e.tex = ims.map((im, k) => {
        const t = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
        for (const s of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, s, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, k < 2 ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
        if (k < 2) gl.generateMipmap(gl.TEXTURE_2D);
        else e.ratio = im.width / 2 / im.height;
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
  const size = () => {
    (W = box.clientWidth), (H = box.clientHeight), (dpr = Math.min(devicePixelRatio || 1, W * H > 9e5 ? 1.5 : 2) * (slow > 1 ? 0.6 : 1));
    (cv.width = Math.round(W * dpr)), (cv.height = Math.round(H * dpr)), gl.viewport(0, 0, cv.width, cv.height);
    const s = wide() ? 'l' : 'p', b = box.getBoundingClientRect(), t = title.getBoundingClientRect(), pad = t.left - b.left, side = W >= 860;
    if (s !== set) (set = s), drop([]), little.forEach((e) => e.tex[0] && gl.deleteTexture(e.tex[0])), little.clear();
    const ch = side ? Math.min(132, H * 0.19) : Math.min(70, H * 0.16), cw = ch * 0.8, gap = side ? 12 : 8, n = Math.min(3, Math.floor((W - pad * 2 - t.width - (side ? 60 : 14) + gap) / (cw + gap)));
    cards = { n, cw, ch, gap, x: W - pad - n * (cw + gap) + gap, y: hello.offsetTop + (side ? hello.offsetHeight - parseFloat(getComputedStyle(hello).paddingBottom) : title.offsetTop + title.offsetHeight - 4) - ch };
  };
  const quad = (e, x, y, w, h, o) => {
    e.tex.forEach((t, k) => (gl.activeTexture(gl.TEXTURE0 + k), gl.bindTexture(gl.TEXTURE_2D, t)));
    gl.uniform4f(U.r, x * dpr, y * dpr, w * dpr, h * dpr), gl.uniform2f(U.m, o.m * (px + 0.014 * Math.sin(time * 0.42)), o.m * (py + 0.008 * Math.cos(time * 0.33)));
    gl.uniform1f(U.c, (o.c ?? 0) * dpr), gl.uniform1f(U.t, o.t), gl.uniform1f(U.z, o.z), gl.uniform1f(U.ih, e.ratio), gl.uniform1f(U.g, (o.g ?? 0) * dpr), gl.uniform1f(U.al, o.al ?? 1), gl.uniform1f(U.sh, o.sh ?? 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  };
  const zoom = (age) => 1.05 + 0.055 * (age / (CYCLE + GROW));
  const draw = () => {
    const n = cur + 1, k = swing(clamp(c / GROW)), e = need(n), light = clamp((c - (first ? GROW + 350 : GROW * 0.45)) / LIGHT), q = cards;
    gl.uniform2f(U.s, cv.width, cv.height), gl.uniform3f(U.v3, dpr, cv.height, Math.min(H * 0.74, 560) * dpr), gl.clearColor(0.067, 0.067, 0.067, 1), gl.clear(gl.COLOR_BUFFER_BIT);
    if (k < 1 && kept.get(mod(cur))?.ready) quad(kept.get(mod(cur)), 0, 0, W, H, { m: 1, t: 1, z: zoom(CYCLE + c), sh: 1 });
    if (e.ready) {
      const x = q.n > 0 ? q.x : W / 2, y = q.n > 0 ? q.y : H / 2, w = q.n > 0 ? q.cw : 0, h = q.n > 0 ? q.ch : 0, l = x * (1 - k), t = y * (1 - k);
      quad(e, l, t, (x + w) * (1 - k) + W * k - l, (y + h) * (1 - k) + H * k - t, { m: k, t: light, z: zoom(c), c: 9 + 20 * Math.sin(Math.PI * k) - 9 * k, g: 1.5 * (1 - k), sh: k });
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
    cv.classList.add('on');
    (time += dt / 1000), (px += (tx - px) * 0.05), (py += (ty - py) * 0.05);
    const after = need(cur + 2);
    c = c + dt >= CYCLE && !after.ready ? CYCLE - 1 : c + dt;
    if (c >= CYCLE) (cur = mod(cur + 1)), (c = 0), (first = false), drop([cur, cur + 1, cur + 2].map(mod));
    draw();
    // a slow graphics chip gets fewer pixels, not fewer frames
    if (slow < 90 && dt > 30) { if (++slow === 90) (slow = 1e3), size(), draw(); } else if (slow < 90) slow = Math.max(0, slow - 0.5);
  };
  new ResizeObserver(() => W && !dead && (size(), draw())).observe(box);
  document.fonts?.ready.then(() => W && !dead && (size(), draw()));
  box.addEventListener('pointermove', (e) => e.pointerType === 'mouse' && ((tx = -(e.clientX / W - 0.5) * 0.035), (ty = -(e.clientY / H - 0.5) * 0.02)));
  box.addEventListener('click', () => c > GROW + LIGHT && need(cur + 2).ready && (c = CYCLE - 1));
  requestAnimationFrame(tick);
}
