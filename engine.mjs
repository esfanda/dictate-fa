// Offline Persian speech engine: a long-lived child process of dictation.py.
// Wraps tinyasr's C/WASM API (streaming session + full-file decode).
// Runs with no network access.
// Parts are adapted from engine.js in lombalo/persian-lombalo-live (GPL-3.0-or-later), modified 2026.
//
// stdin: binary frames, 1 type byte + uint32 LE payload length + payload.
//   'S'  start a streaming session
//   'A'  float32 LE mono 16 kHz samples for the open session
//   'E'  end the session; answer with its final text
//   'X'  cancel the session (no final text)
//   'F'  full-file decode of the float32 samples in the payload (fallback, tests)
// stdout: one UTF-8 JSON object per line:
//   {"type":"ready"}  {"type":"partial","text"}  {"type":"final","text"}  {"type":"error","message"}
// Exits when stdin closes.
//
// Usage: node engine.mjs <models directory>
// The directory must hold shenava16.tzf, silero_vad.onnx and tinyasr-relaxed.wasm
// (preferred) or tinyasr.wasm (fallback when the relaxed build fails to start).

import fs from 'node:fs';
import path from 'node:path';

const MODELS_DIR = process.argv[2];
const MODEL_FILE = 'shenava16.tzf';
const VAD_FILE = 'silero_vad.onnx';
const WASM_CANDIDATES = ['tinyasr-relaxed.wasm', 'tinyasr.wasm'];
const SESSION_BEAM = 8;   // streaming: greedy-ish, fast
const FILE_BEAM = 16;     // full-file pass: wider beam, better text
const REQUIRED_EXPORTS = [
  'tinyasr_alloc', 'tinyasr_dealloc', 'tinyasr_load', 'tinyasr_clock',
  'tinyasr_session_new', 'tinyasr_session_push', 'tinyasr_session_finish', 'tinyasr_session_free',
  'tinyasr_file_new', 'tinyasr_file_next', 'tinyasr_file_free',
];

const enc = new TextEncoder();
const dec = new TextDecoder();

function send(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}
function logErr(message) {
  process.stderr.write(String(message) + '\n');
}

// ---- WASM memory helpers (memory.buffer can move after any call, so views are made fresh) ----

function putBytes(e, bytes) {
  const p = e.tinyasr_alloc(bytes.length);
  if (!p) throw new Error('WASM allocation failed');
  new Uint8Array(e.memory.buffer, p, bytes.length).set(bytes);
  return [p, bytes.length];
}
function putF32(e, samples) {
  return putBytes(e, new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength));
}
function free(e, alloc) {
  e.tinyasr_dealloc(alloc[0], alloc[1]);
}
// Strings returned by tinyasr are owned by the library: copy them out at once, never free them.
function cstr(e, p, limit = 1 << 22) {
  if (!p) return '';
  const b = new Uint8Array(e.memory.buffer);
  let end = p;
  while (end < b.length && b[end] && end - p < limit) end++;
  return dec.decode(b.subarray(p, end));
}

// ---- transcript assembly ----
// A word may carry join:true (attached to the previous word, no space). Words with
// no flag get a space before them, except the very first word.

function wordText(w) {
  if (typeof w === 'string') return { text: w, join: false };
  return { text: String(w.text ?? w.word ?? ''), join: !!w.join };
}

function appendWords(text, words) {
  let out = text;
  for (const raw of words) {
    const { text: t, join } = wordText(raw);
    if (!t) continue;
    if (out.length && !join) out += ' ';
    out += t;
  }
  return out;
}

class Transcript {
  constructor() {
    this.committed = '';   // final text so far: commit events only
    this.open = [];        // provisional words of the current partial (may still change)
    this.tail = [];        // provisional words of the current partial (may still change)
  }
  commit(words) {
    this.committed = appendWords(this.committed, words);
    this.open = [];
    this.tail = [];
  }
  display() {
    return appendWords(this.committed, this.open.concat(this.tail));
  }
  apply(events) {
    for (const ev of events) {
      if (ev.type === 'commit') this.commit(ev.words || []);
      else if (ev.type === 'partial') { this.open = ev.open || []; this.tail = ev.tail || []; }
    }
  }
}

function parseJson(text) {
  if (!text) return [];
  try { return JSON.parse(text); } catch { return []; }
}

// ---- engine lifecycle ----

let e = null;       // exports of the instantiated WASM module
let model = 0;      // model handle
let session = 0;    // open streaming session, 0 when none
let tr = null;      // transcript of the open session
let shown = '';     // last partial text sent

function instantiate(wasmName) {
  const bytes = fs.readFileSync(path.join(MODELS_DIR, wasmName));
  return WebAssembly.instantiate(bytes, { env: { now: () => performance.now() / 1000 } }).then(({ instance }) => {
    for (const name of REQUIRED_EXPORTS) {
      if (typeof instance.exports[name] !== 'function') throw new Error(`${wasmName}: missing export ${name}`);
    }
    return instance.exports;
  });
}

function loadModel(exp) {
  const a = putBytes(exp, fs.readFileSync(path.join(MODELS_DIR, MODEL_FILE)));
  const v = putBytes(exp, fs.readFileSync(path.join(MODELS_DIR, VAD_FILE)));
  const err = putBytes(exp, new Uint8Array(256));
  try {
    const h = exp.tinyasr_load(a[0], a[1], v[0], v[1], err[0], err[1]);
    if (!h) throw new Error(cstr(exp, err[0], 256) || 'Model loading failed');
    return h;
  } finally {
    free(exp, a); free(exp, v); free(exp, err);
  }
}

async function init() {
  let lastError = null;
  for (const name of WASM_CANDIDATES) {
    try {
      const exp = await instantiate(name);
      const h = loadModel(exp);
      e = exp;
      model = h;
      logErr(`engine: using ${name}`);
      return;
    } catch (err) {
      lastError = err;
      logErr(`engine: ${name} unusable: ${err.message}`);
    }
  }
  throw lastError || new Error('no WASM build could be loaded');
}

function finishSession() {
  if (!session) return '';
  const id = session;
  session = 0;
  try {
    tr.apply(parseJson(cstr(e, e.tinyasr_session_finish(id))));
    return tr.committed.trim();
  } finally {
    e.tinyasr_session_free(id);
  }
}

function startSession() {
  if (session) send({ type: 'final', text: finishSession() });   // never drop an unfinished session silently
  const lang = putBytes(e, enc.encode('fa\0'));
  let id = 0;
  try {
    id = e.tinyasr_session_new(model, lang[0], lang[0], e.tinyasr_clock(), SESSION_BEAM, 0);
  } finally {
    free(e, lang);
  }
  if (!id) throw new Error('Could not start session');
  session = id;
  tr = new Transcript();
  shown = '';
}

function pushAudio(samples) {
  if (!session) return;
  const buf = putF32(e, samples);
  let r;
  try {
    r = e.tinyasr_session_push(session, buf[0], samples.length);
  } finally {
    free(e, buf);
  }
  tr.apply(parseJson(cstr(e, r)));
  const text = tr.display();
  if (text !== shown) {
    shown = text;
    send({ type: 'partial', text });
  }
}

function decodeFile(samples) {
  const buf = putF32(e, samples);
  const lang = putBytes(e, enc.encode('fa\0'));
  let f = 0;
  try {
    f = e.tinyasr_file_new(model, buf[0], samples.length, lang[0], FILE_BEAM);
  } finally {
    free(e, lang);
  }
  if (!f) { free(e, buf); throw new Error('Could not open audio'); }
  try {
    const out = new Transcript();
    let r;
    while ((r = e.tinyasr_file_next(f))) {
      out.commit(parseJson(cstr(e, r)));
    }
    return out.committed.trim();
  } finally {
    e.tinyasr_file_free(f);
    free(e, buf);
  }
}

function toFloat32(payload) {
  if (payload.length % 4) throw new Error('audio frame is not whole float32 samples');
  const ab = new ArrayBuffer(payload.length);
  new Uint8Array(ab).set(payload);
  return new Float32Array(ab);
}

function handleFrame(type, payload) {
  if (type === 'S') {
    startSession();
  } else if (type === 'A') {
    pushAudio(toFloat32(payload));
  } else if (type === 'E') {
    send({ type: 'final', text: finishSession() });
  } else if (type === 'X') {
    if (session) {
      const id = session;
      session = 0;
      try { e.tinyasr_session_finish(id); } finally { e.tinyasr_session_free(id); }
    }
  } else if (type === 'F') {
    send({ type: 'final', text: decodeFile(toFloat32(payload)) });
  } else {
    throw new Error(`unknown frame type ${JSON.stringify(type)}`);
  }
}

function shutdown() {
  if (session && e) {
    const id = session;
    session = 0;
    try { e.tinyasr_session_free(id); } catch { /* exiting anyway */ }
  }
  process.exit(0);
}

process.on('uncaughtException', (err) => {
  send({ type: 'error', message: `engine crashed: ${err.message}` });
  process.exit(1);
});

if (!MODELS_DIR) {
  send({ type: 'error', message: 'usage: node engine.mjs <models directory>' });
  process.exit(2);
}

await init();
send({ type: 'ready' });

let acc = Buffer.alloc(0);
process.stdin.on('data', (chunk) => {
  acc = acc.length ? Buffer.concat([acc, chunk]) : chunk;
  while (acc.length >= 5) {
    const len = acc.readUInt32LE(1);
    if (acc.length < 5 + len) break;
    const type = String.fromCharCode(acc[0]);
    const payload = acc.subarray(5, 5 + len);
    acc = acc.subarray(5 + len);
    try {
      handleFrame(type, payload);
    } catch (err) {
      send({ type: 'error', message: err.message });
    }
  }
});
process.stdin.on('end', shutdown);
process.stdin.on('error', shutdown);
