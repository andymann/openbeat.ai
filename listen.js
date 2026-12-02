// listen.js — passive openbeat.ai Socket.IO capture
//
// Connects to the broadcast socket, records every completed job to capture.jsonl,
// maintains schema.json (field map per event type, with any identity field flagged),
// prints the download URL per event, and plays a sound on each catch.
//
// Run:  node listen.js        (Node 21+ has a global WebSocket; otherwise: npm i ws)
// Stop: Ctrl-C
//
// NOTE: capture.jsonl holds other users' prompts/lyrics and downloadable audio URLs.
// It is not yours to redistribute — keep it local.

const fs = require('fs');
const { exec } = require('child_process');
const WebSocket = globalThis.WebSocket || require('ws');

const URL = 'wss://api.openbeat.ai/socket.io/?EIO=4&transport=websocket';
const CAPTURE = 'capture.jsonl';   // full raw completed jobs, one JSON per line
const SCHEMA  = 'schema.json';     // running field map per event type

const schema = {}, counts = {};
const IDENT = /user|owner|email|account|uid/i;

function beep() {
  process.stdout.write('\x07'); // terminal bell (all platforms)
  if (process.platform === 'darwin') exec('afplay /System/Library/Sounds/Glass.aiff');
}

function walk(obj, base, into) {
  if (obj === null || typeof obj !== 'object') { into[base] = (obj === null ? 'null' : typeof obj); return; }
  if (Array.isArray(obj)) { into[base + '[]'] = 'array(' + obj.length + ')'; if (obj[0] != null) walk(obj[0], base + '[0]', into); return; }
  for (const k of Object.keys(obj)) {
    const path = base ? base + '.' + k : k, v = obj[k];
    if (v !== null && typeof v === 'object') walk(v, path, into);
    else into[path] = typeof v + (IDENT.test(k) ? '  <<< IDENTITY FIELD' : '');
  }
}
function flushSchema() {
  const identity = {};
  for (const [ev, keys] of Object.entries(schema))
    for (const k of Object.keys(keys)) if (IDENT.test(k)) (identity[ev] ||= []).push(k);
  fs.writeFileSync(SCHEMA, JSON.stringify({ updated: new Date().toISOString(), counts, identityFields: identity, schema }, null, 2));
}

let ws, dead = false, pinger;
function connect() {
  ws = new WebSocket(URL);
  ws.onopen = () => console.log(new Date().toISOString(), 'connected');
  ws.onmessage = (m) => {
    const d = typeof m.data === 'string' ? m.data : m.data.toString();
    if (d === '2') return ws.send('3');            // ping -> pong
    if (d[0] === '0') return ws.send('40');        // open -> join default namespace
    if (!d.startsWith('42')) return;
    let name, p;
    try { [name, p] = JSON.parse(d.slice(2)); } catch { return; }
    if (name === 'connected') return;
    counts[name] = (counts[name] || 0) + 1;
    const into = schema[name] || (schema[name] = {});
    if (p && typeof p === 'object') walk(p, '', into);
    flushSchema();
    if (name.endsWith('-complete')) {
      beep();
      fs.appendFileSync(CAPTURE, JSON.stringify({ ts: new Date().toISOString(), name, payload: p }) + '\n');
      const t = (p && (p.track || (p.tracks && p.tracks[0]))) || p || {};
      const url = (p && p.conversion_path) || t.audio_url || t.audioUrl || t.conversion_path_1;
      console.log(new Date().toISOString(), name,
        'task=' + (p && (p.task_id || p.taskId)),
        'id=' + t.id,
        'ident=' + (Object.keys(t).filter(k => IDENT.test(k)).join(',') || '-'),
        'url=' + (url || '-'));
    }
  };
  ws.onerror = () => { try { ws.close(); } catch {} };
  ws.onclose = () => { console.log(new Date().toISOString(), 'closed; reconnecting'); if (!dead) setTimeout(connect, 1500); };
}

process.on('SIGINT', () => { dead = true; clearInterval(pinger); try { ws.close(); } catch {}; flushSchema(); console.log('\nstopped. counts:', counts); process.exit(0); });
connect();
flushSchema();
pinger = setInterval(() => { if (ws && ws.readyState === 1) ws.send('3'); }, 20000);
console.log('listening… Ctrl-C to stop. capture ->', CAPTURE, ' schema ->', SCHEMA);
