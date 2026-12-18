'use strict';
// Page side of the timelapse renderer (see timelapse_render.js): draws the frames, records the video with
// MediaRecorder, encodes the GIF by hand, then reloads both files and checks them.
const { ipcRenderer } = require('electron');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const opts = JSON.parse(decodeURIComponent(location.hash.slice(1)));
const say = (...a) => ipcRenderer.send('tl-log', a.join(' '));
const sleep = (ms) => new Promise((r) => setTimeout(r, Math.max(0, ms)));
const even = (n) => Math.max(2, n - (n % 2));

class Failure extends Error {}
function check(cond, message) {
  if (!cond) throw new Failure(message);
}

// ---- frames ----

function listFrames(dir) {
  const rows = [];
  const index = path.join(dir, 'frames.jsonl');
  if (fs.existsSync(index)) {
    for (const line of fs.readFileSync(index, 'utf8').split('\n')) {
      if (!line.trim()) continue;
      const r = JSON.parse(line);
      if (fs.existsSync(path.join(dir, r.file))) rows.push({ file: path.join(dir, r.file), date: r.date || null });
    }
  } else {
    for (const f of fs.readdirSync(dir).filter((x) => /^f_\d+\.png$/i.test(x)).sort()) {
      rows.push({ file: path.join(dir, f), date: null });
    }
  }
  return rows;
}

async function loadBitmap(file) {
  const buf = fs.readFileSync(file);
  return createImageBitmap(new Blob([buf], { type: 'image/png' }));
}

function drawCaption(ctx, W, H, text) {
  const size = Math.max(11, Math.round(W / 60));
  ctx.font = `600 ${size}px "Segoe UI", Arial, sans-serif`;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  const pad = Math.round(size * 0.5);
  const boxW = Math.ceil(ctx.measureText(text).width) + pad * 2;
  const boxH = size + pad * 2;
  ctx.fillStyle = 'rgba(0,0,0,0.65)';
  ctx.fillRect(0, H - boxH, boxW, boxH);
  ctx.fillStyle = '#f4f4f4';
  ctx.fillText(text, pad, H - boxH / 2 + 1);
}

function drawFrame(ctx, bitmap, W, H, caption) {
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(bitmap, 0, 0, W, H);
  if (caption) drawCaption(ctx, W, H, caption);
}

// ---- video ----

const CANDIDATES = {
  mp4: ['video/mp4;codecs=avc1.640028', 'video/mp4;codecs=avc1.42E01E', 'video/mp4;codecs=avc1', 'video/mp4'],
  webm: ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'],
};

function supportedContainers() {
  const out = [];
  for (const [ext, list] of Object.entries(CANDIDATES)) {
    const ok = list.find((m) => MediaRecorder.isTypeSupported(m));
    if (ok) out.push(`${ext} (${ok})`);
  }
  return out;
}

function pickMime(outFile) {
  const ext = path.extname(outFile).slice(1).toLowerCase();
  check(CANDIDATES[ext], `unknown video container ".${ext}": use .mp4 or .webm`);
  const mime = CANDIDATES[ext].find((m) => MediaRecorder.isTypeSupported(m));
  check(mime, `this Electron cannot record .${ext}; it supports: ${supportedContainers().join(', ') || 'nothing'}`);
  return { ext, mime };
}

// Container-level frame counts: hidden windows present no frames, so the file itself is the evidence that every
// frame was written.
function ebmlHead(buf, pos) {
  const f = buf[pos];
  let idLen = 1;
  while (idLen <= 4 && !(f & (0x80 >> (idLen - 1)))) idLen++;
  let id = 0;
  for (let i = 0; i < idLen; i++) id = id * 256 + buf[pos + i];
  const s0 = buf[pos + idLen];
  let sLen = 1;
  while (sLen <= 8 && !(s0 & (0x80 >> (sLen - 1)))) sLen++;
  let size = s0 & (0xff >> sLen);
  for (let i = 1; i < sLen; i++) size = size * 256 + buf[pos + idLen + i];
  return { id, body: pos + idLen + sLen, size };
}

function countWebmFrames(buf) {
  let pos = 0, n = 0;
  const top = ebmlHead(buf, pos);
  pos = top.body + top.size;
  const seg = ebmlHead(buf, pos);
  const segEnd = Math.min(buf.length, seg.body + seg.size);
  for (let p = seg.body; p < segEnd;) {
    const e = ebmlHead(buf, p);
    if (e.id === 0x1f43b675) {
      for (let q = e.body; q < e.body + e.size;) {
        const c = ebmlHead(buf, q);
        if (c.id === 0xa0 || c.id === 0xa3) n++;
        q = c.body + c.size;
      }
    }
    p = e.body + e.size;
  }
  return n;
}

function countMp4Frames(buf) {
  let n = 0;
  const containers = new Set(['moov', 'trak', 'mdia', 'minf', 'stbl', 'moof', 'traf']);
  const walk = (start, end) => {
    for (let p = start; p + 8 <= end;) {
      let size = buf.readUInt32BE(p), head = 8;
      const type = buf.toString('latin1', p + 4, p + 8);
      if (size === 1) { size = Number(buf.readBigUInt64BE(p + 8)); head = 16; } else if (size === 0) size = end - p;
      if (size < head) break;
      if (containers.has(type)) walk(p + head, p + size);
      else if (type === 'trun') n += buf.readUInt32BE(p + head + 4);
      else if (type === 'stsz') n += buf.readUInt32BE(p + head + 8);
      p += size;
    }
  };
  walk(0, buf.length);
  return n;
}

async function recordVideo(rows, W, H) {
  const { ext, mime } = pickMime(opts.out);
  const canvas = document.getElementById('c');
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d');
  // canvas.captureStream() loses about one frame a second in a hidden window (37 of 40 frames reached the file at
  // 12 fps, 34 of 40 at 6 fps, whatever the container). A track generator takes each frame as a VideoFrame instead.
  const track = new MediaStreamTrackGenerator({ kind: 'video' });
  const writer = track.writable.getWriter();
  const stream = new MediaStream([track]);
  const push = async (i) => {
    const frame = new VideoFrame(canvas, { timestamp: Math.round(i * 1e6 / opts.fps) });
    await writer.write(frame);
    frame.close();
  };
  const rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: Math.round(W * H * 4) });
  const chunks = [];
  rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  const stopped = new Promise((r) => { rec.onstop = r; });
  const frameMs = 1000 / opts.fps;
  const drawnAt = [];
  drawFrame(ctx, await loadBitmap(rows[0].file), W, H, opts.caption ? rows[0].date : null);
  rec.start();
  await sleep(50);
  const t0 = performance.now();
  for (let i = 0; i < rows.length; i++) {
    const bmp = await loadBitmap(rows[i].file);
    await sleep(t0 + i * frameMs - performance.now());
    drawFrame(ctx, bmp, W, H, opts.caption ? rows[i].date : null);
    await push(i);
    drawnAt.push(performance.now() - t0);
    bmp.close();
    if (i % 25 === 24) say(`video: ${i + 1}/${rows.length} frames`);
  }
  await sleep(frameMs);
  await push(rows.length);
  await sleep(frameMs);
  rec.stop();
  await stopped;
  const bytes = Buffer.from(await new Blob(chunks).arrayBuffer());
  fs.writeFileSync(opts.out, bytes);
  const lateMs = drawnAt.reduce((m, t, i) => Math.max(m, t - i * frameMs), 0);
  say(`video: wrote ${opts.out} (${bytes.length} bytes, ${mime}, ` +
    `max timer lag ${lateMs.toFixed(0)} ms)`);
  return { ext, mime, bytes: bytes.length };
}

async function checkVideo(rows, W, H) {
  const v = document.getElementById('v');
  v.muted = true;
  v.src = pathToFileURL(opts.out).href;
  await new Promise((res, rej) => { v.onloadedmetadata = res; v.onerror = () => rej(new Failure('video: <video> cannot load the file')); });
  check(v.videoWidth === W && v.videoHeight === H, `video: size ${v.videoWidth}x${v.videoHeight}, expected ${W}x${H}`);
  const expected = rows.length / opts.fps;
  check(Number.isFinite(v.duration) && v.duration > 0, `video: duration is ${v.duration} (missing)`);
  check(Math.abs(v.duration - expected) <= Math.max(0.5, expected * 0.25),
    `video: duration ${v.duration.toFixed(2)} s, expected about ${expected.toFixed(2)} s`);
  const file = fs.readFileSync(opts.out);
  const counted = path.extname(opts.out).toLowerCase() === '.mp4' ? countMp4Frames(file) : countWebmFrames(file);
  check(counted >= rows.length && counted <= rows.length + 2,
    `video: ${counted} frames in the file, expected ${rows.length}`);
  // Three frames of the file are compared with the pictures they were made from: a black or frozen video fails here.
  const probe = document.createElement('canvas');
  probe.width = 64; probe.height = 36;
  const pc = probe.getContext('2d', { willReadFrequently: true });
  const meanOf = (source) => {
    pc.clearRect(0, 0, 64, 36);
    pc.drawImage(source, 0, 0, 64, 36);
    const px = pc.getImageData(0, 0, 64, 36).data;
    let sum = 0;
    for (let i = 0; i < px.length; i += 4) sum += px[i] + px[i + 1] + px[i + 2];
    return sum / (px.length / 4 * 3);
  };
  const full = document.createElement('canvas');
  full.width = W; full.height = H;
  const fc = full.getContext('2d');
  v.pause();
  const means = [];
  for (const part of [0.25, 0.5, 0.75]) {
    const i = Math.min(rows.length - 1, Math.floor(rows.length * part));
    const seeked = new Promise((r) => { v.onseeked = r; });
    v.currentTime = (i + 0.5) / opts.fps;
    await seeked;
    // The decoded picture reaches the element a moment after `seeked` in a hidden window.
    await Promise.race([new Promise((r) => v.requestVideoFrameCallback(r)), sleep(400)]);
    const got = meanOf(v);
    const bmp = await loadBitmap(rows[i].file);
    drawFrame(fc, bmp, W, H, opts.caption ? rows[i].date : null);
    bmp.close();
    const want = meanOf(full);
    means.push(`${got.toFixed(1)}/${want.toFixed(1)}`);
    check(Math.abs(got - want) <= Math.max(6, want * 0.25),
      `video: frame ${i} has mean brightness ${got.toFixed(1)}, the picture it was made from has ${want.toFixed(1)}`);
  }
  say(`video check: ${v.videoWidth}x${v.videoHeight}, duration ${v.duration.toFixed(2)} s (expected ${expected.toFixed(2)}), ` +
    `${counted} frames in the file for ${rows.length} drawn, brightness file/source ${means.join(' ')}`);
}

// ---- GIF ----

function medianCut(hist, count) {
  // hist: Map(key5 -> weight), key5 = r5 << 10 | g5 << 5 | b5. Returns [[r, g, b], ...] (at most `count`).
  const entries = [];
  for (const [k, w] of hist) entries.push({ r: ((k >> 10) << 3) | 4, g: (((k >> 5) & 31) << 3) | 4, b: ((k & 31) << 3) | 4, w });
  let boxes = [entries];
  const range = (box) => {
    let lo = [255, 255, 255], hi = [0, 0, 0];
    for (const e of box) {
      const c = [e.r, e.g, e.b];
      for (let i = 0; i < 3; i++) { if (c[i] < lo[i]) lo[i] = c[i]; if (c[i] > hi[i]) hi[i] = c[i]; }
    }
    return [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]];
  };
  while (boxes.length < count) {
    let best = -1, bestScore = 0, bestAxis = 0;
    boxes.forEach((box, i) => {
      if (box.length < 2) return;
      const r = range(box);
      const axis = r[0] >= r[1] && r[0] >= r[2] ? 0 : r[1] >= r[2] ? 1 : 2;
      const score = r[axis] * Math.log2(1 + box.reduce((s, e) => s + e.w, 0));
      if (score > bestScore) { best = i; bestScore = score; bestAxis = axis; }
    });
    if (best < 0) break;
    const box = boxes[best];
    const key = ['r', 'g', 'b'][bestAxis];
    box.sort((a, b) => a[key] - b[key]);
    const total = box.reduce((s, e) => s + e.w, 0);
    let acc = 0, cut = 1;
    for (let i = 0; i < box.length - 1; i++) { acc += box[i].w; cut = i + 1; if (acc >= total / 2) break; }
    boxes.splice(best, 1, box.slice(0, cut), box.slice(cut));
  }
  return boxes.map((box) => {
    let w = 0, r = 0, g = 0, b = 0;
    for (const e of box) { w += e.w; r += e.r * e.w; g += e.g * e.w; b += e.b * e.w; }
    return [Math.round(r / w), Math.round(g / w), Math.round(b / w)];
  });
}

class Lzw {
  // The classic GIF LZW (clear code, code width growth, restart when the 12-bit table is full).
  constructor(minCode) {
    this.minCode = minCode;
    this.out = [];
    this.cur = 0;
    this.curBits = 0;
  }
  write(code, bits) {
    this.cur |= code << this.curBits;
    this.curBits += bits;
    while (this.curBits >= 8) {
      this.out.push(this.cur & 255);
      this.cur >>>= 8;
      this.curBits -= 8;
    }
  }
  encode(px) {
    const clear = 1 << this.minCode, eoi = clear + 1;
    let bits = this.minCode + 1, next = eoi + 1;
    let dict = new Map();
    this.write(clear, bits);
    let prefix = px[0];
    for (let i = 1; i < px.length; i++) {
      const c = px[i];
      const key = (prefix << 8) | c;
      const hit = dict.get(key);
      if (hit !== undefined) { prefix = hit; continue; }
      this.write(prefix, bits);
      if (next < 4096) {
        dict.set(key, next++);
        if (next > (1 << bits) && bits < 12) bits++;
      } else {
        this.write(clear, bits);
        dict = new Map();
        next = eoi + 1;
        bits = this.minCode + 1;
      }
      prefix = c;
    }
    this.write(prefix, bits);
    if (next >= (1 << bits) && bits < 12) bits++;          // the width step the loop would take after one more entry
    this.write(eoi, bits);
    if (this.curBits > 0) this.out.push(this.cur & 255);
    return Uint8Array.from(this.out);
  }
}

function subBlocks(data) {
  const out = [];
  for (let i = 0; i < data.length; i += 255) {
    const n = Math.min(255, data.length - i);
    out.push(n, ...data.subarray(i, i + n));
  }
  out.push(0);
  return out;
}

async function buildGif(rows, W, H) {
  const gw = Math.min(opts.gifWidth, W);
  const gh = Math.max(1, Math.round(H * gw / W));
  const step = Math.max(1, opts.fps / opts.gifFps);       // source frames per GIF frame
  const picks = [];
  for (let k = 0; Math.floor(k * step) < rows.length; k++) picks.push(Math.floor(k * step));
  const delayCs = Math.max(2, Math.round(100 / Math.min(opts.gifFps, opts.fps)));
  const canvas = document.createElement('canvas');
  canvas.width = gw; canvas.height = gh;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const render = async (row) => {
    const bmp = await loadBitmap(row.file);
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, gw, gh);
    drawFrame(ctx, bmp, gw, gh, opts.caption ? row.date : null);
    bmp.close();
    return ctx.getImageData(0, 0, gw, gh).data;
  };

  // pass 1: one global palette from samples of every frame
  const hist = new Map();
  const stride = Math.max(1, Math.floor(gw * gh / Math.max(500, Math.floor(300000 / picks.length))));
  for (const i of picks) {
    const d = await render(rows[i]);
    for (let p = 0; p < gw * gh; p += stride) {
      const k = ((d[p * 4] >> 3) << 10) | ((d[p * 4 + 1] >> 3) << 5) | (d[p * 4 + 2] >> 3);
      hist.set(k, (hist.get(k) || 0) + 1);
    }
  }
  const colors = medianCut(hist, 255);
  const TRANSPARENT = 255;
  const palette = new Uint8Array(256 * 3);
  colors.forEach((c, i) => palette.set(c, i * 3));
  const cache = new Int16Array(32768).fill(-1);
  const nearest = (r, g, b) => {
    const key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3);
    let hit = cache[key];
    if (hit >= 0) return hit;
    const cr = (r & 0xf8) | 4, cg = (g & 0xf8) | 4, cb = (b & 0xf8) | 4;
    let bestD = Infinity;
    for (let i = 0; i < colors.length; i++) {
      const dr = colors[i][0] - cr, dg = colors[i][1] - cg, db = colors[i][2] - cb;
      const dd = dr * dr * 2 + dg * dg * 4 + db * db * 3;
      if (dd < bestD) { bestD = dd; hit = i; }
    }
    cache[key] = hit;
    return hit;
  };

  // pass 2: index every frame, keep only what changed against the previous one
  const parts = [Buffer.from('GIF89a'), Buffer.from([gw & 255, gw >> 8, gh & 255, gh >> 8, 0xf7, 0, 0]), Buffer.from(palette),
    Buffer.from([0x21, 0xff, 0x0b, ...Buffer.from('NETSCAPE2.0'), 3, 1, 0, 0, 0])];
  let prev = null;
  const keep = new Map();                                      // frame number -> indexed pixels, for the self-check
  let changedPixels = 0;
  for (let n = 0; n < picks.length; n++) {
    const d = await render(rows[picks[n]]);
    const idx = new Uint8Array(gw * gh);
    for (let p = 0; p < idx.length; p++) idx[p] = nearest(d[p * 4], d[p * 4 + 1], d[p * 4 + 2]);
    if (n === 0 || n === picks.length >> 1 || n === picks.length - 1) keep.set(n, idx);
    let x0 = 0, y0 = 0, x1 = gw - 1, y1 = gh - 1;
    let sub = idx;
    if (prev) {
      x0 = gw; y0 = gh; x1 = -1; y1 = -1;
      for (let y = 0; y < gh; y++) {
        for (let x = 0; x < gw; x++) {
          if (idx[y * gw + x] !== prev[y * gw + x]) {
            if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
          }
        }
      }
      if (x1 < 0) { x0 = y0 = x1 = y1 = 0; }                 // nothing changed: a 1x1 transparent pixel keeps the timing
      const w = x1 - x0 + 1, h = y1 - y0 + 1;
      sub = new Uint8Array(w * h);
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const p = (y0 + y) * gw + x0 + x;
          const same = idx[p] === prev[p];
          sub[y * w + x] = same ? TRANSPARENT : idx[p];
          if (!same) changedPixels++;
        }
      }
    }
    const w = x1 - x0 + 1, h = y1 - y0 + 1;
    parts.push(Buffer.from([0x21, 0xf9, 4, (1 << 2) | (prev ? 1 : 0), delayCs & 255, delayCs >> 8, TRANSPARENT, 0]));
    parts.push(Buffer.from([0x2c, x0 & 255, x0 >> 8, y0 & 255, y0 >> 8, w & 255, w >> 8, h & 255, h >> 8, 0, 8]));
    parts.push(Buffer.from(subBlocks(new Lzw(8).encode(sub))));
    prev = idx;
    if (n % 25 === 24) say(`gif: ${n + 1}/${picks.length} frames`);
  }
  parts.push(Buffer.from([0x3b]));
  const bytes = Buffer.concat(parts);
  fs.writeFileSync(opts.gif, bytes);
  say(`gif: wrote ${opts.gif} (${bytes.length} bytes, ${picks.length} frames at ${gw}x${gh}, ${delayCs} cs each, ` +
    `${changedPixels} changed pixels after the first frame)`);
  return { frames: picks.length, gw, gh, palette, keep, bytes: bytes.length, picks };
}

async function checkGif(info) {
  check(typeof ImageDecoder === 'function', 'gif: ImageDecoder is not available in this Electron');
  const data = fs.readFileSync(opts.gif);
  const dec = new ImageDecoder({ data, type: 'image/gif' });
  await dec.tracks.ready;
  const track = dec.tracks.selectedTrack;
  check(track.frameCount === info.frames, `gif: ImageDecoder reports ${track.frameCount} frames, expected ${info.frames}`);
  check(track.repetitionCount === Infinity, `gif: repetition count ${track.repetitionCount}, expected a loop forever`);
  const probe = document.createElement('canvas');
  probe.width = info.gw; probe.height = info.gh;
  const pc = probe.getContext('2d', { willReadFrequently: true });
  let worst = 0;
  for (const [n, idx] of info.keep) {
    const { image } = await dec.decode({ frameIndex: n });
    check(image.displayWidth === info.gw && image.displayHeight === info.gh, `gif: frame ${n} is ${image.displayWidth}x${image.displayHeight}`);
    pc.clearRect(0, 0, info.gw, info.gh);
    pc.drawImage(image, 0, 0);
    image.close();
    const px = pc.getImageData(0, 0, info.gw, info.gh).data;
    let bad = 0;
    for (let p = 0; p < idx.length; p++) {
      const o = idx[p] * 3;
      if (px[p * 4] !== info.palette[o] || px[p * 4 + 1] !== info.palette[o + 1] || px[p * 4 + 2] !== info.palette[o + 2]) bad++;
    }
    worst = Math.max(worst, bad);
    check(bad === 0, `gif: decoded frame ${n} differs from the encoded one in ${bad} pixels`);
  }
  say(`gif check: ${track.frameCount} frames, loops forever, frames ${[...info.keep.keys()].join('/')} decode pixel-exact ` +
    `(${info.gw}x${info.gh})`);
}

// ---- main ----

async function main() {
  const rows = listFrames(opts.frames);
  check(rows.length > 0, `no frames in ${opts.frames}`);
  say(`render: ${rows.length} frames from ${opts.frames}; containers this Electron records: ${supportedContainers().join(', ')}`);
  const first = await loadBitmap(rows[0].file);
  const W = even(first.width), H = even(first.height);
  first.close();
  pickMime(opts.out);                                    // fail early on an unsupported container
  fs.mkdirSync(path.dirname(path.resolve(opts.out)), { recursive: true });
  await recordVideo(rows, W, H);
  await checkVideo(rows, W, H);
  if (opts.gif) {
    fs.mkdirSync(path.dirname(path.resolve(opts.gif)), { recursive: true });
    const info = await buildGif(rows, W, H);
    await checkGif(info);
  }
  say('timelapse render: all checks passed');
}

main().then(
  () => ipcRenderer.send('tl-done', true, ''),
  (e) => ipcRenderer.send('tl-done', false, 'timelapse render FAILED: ' + (e instanceof Failure ? e.message : (e && e.stack) || String(e))),
);
