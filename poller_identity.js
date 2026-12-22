'use strict';
/**
 * Who am I, and who else is polling -- registered in a bucket, not a database.
 *
 * The WhatsApp poll API answers a duplicate poll with 409 and a body that names
 * nobody (code, type, fbtrace_id).  So the peer is found in our own register:
 * every poller PUTs a small JSON object into the bucket every 30 seconds, and
 * whoever gets the 409 lists that prefix, reads the objects and says who is
 * still alive and from where.
 *
 * Any S3-compatible store works -- Tigris, Backblaze B2, Cloudflare R2, MinIO --
 * using whatever names the .env already has.  No SDK: SigV4 is signed here with
 * node:crypto and fetch, so there is nothing to npm install.
 *
 *     node poller_identity.js --show       what it found (masked)
 *     node poller_identity.js --beat       write one heartbeat now
 *     node poller_identity.js --peers      list everyone alive in the register
 *     node poller_identity.js --prune      drop register rows older than a day
 *     node poller_identity.js --selftest   signing vector + env scan
 *
 * Wiring into the poller -- three lines:
 *
 *     const { bootLine, beat, reportConflict } = require('./poller_identity');
 *     log.info(await bootLine());                       // once, at start
 *     await beat();                                     // top of each poll iteration
 *     for (const line of await reportConflict(err))     // where the 409 is caught
 *       log.warn(line);
 */
const crypto = require('crypto');
const os = require('os');
const fs = require('fs');
const path = require('path');

const SESSION = crypto.randomBytes(4).toString('hex');
const BOOT = Date.now();
const BEAT_EVERY = 30000;
const PREFIX = 'jarvis/pollers/';
const CONFLICTS = 'conflicts/';
let lastBeat = 0;
let cachedIp = null;

const ENDPOINT_NAMES = ['AWS_ENDPOINT_URL_S3', 'AWS_ENDPOINT_URL', 'TIGRIS_ENDPOINT_URL', 'TIGRIS_ENDPOINT',
  'S3_ENDPOINT_URL', 'S3_ENDPOINT', 'B2B_ENDPOINT', 'B2_ENDPOINT', 'ENDPOINT_URL'];
const ACCESS_NAMES = ['AWS_ACCESS_KEY_ID', 'TIGRIS_ACCESS_KEY_ID', 'TIGRIS_STORAGE_ACCESS_KEY_ID',
  'B2B_KEY_ID', 'B2B_ID', 'B2_KEY_ID', 'B2_APPLICATION_KEY_ID', 'S3_ACCESS_KEY_ID',
  'S3_ACCESS_KEY', 'ACCESS_KEY_ID'];
const SECRET_NAMES = ['AWS_SECRET_ACCESS_KEY', 'TIGRIS_SECRET_ACCESS_KEY', 'TIGRIS_STORAGE_SECRET_ACCESS_KEY',
  'B2B_SECRET_KEY', 'B2B_KEY', 'B2B_SECRET', 'B2_APP_KEY', 'B2_APPLICATION_KEY',
  'S3_SECRET_ACCESS_KEY', 'S3_SECRET_KEY', 'SECRET_ACCESS_KEY'];
const BUCKET_NAMES = ['BUCKET_NAME', 'TIGRIS_BUCKET_NAME', 'TIGRIS_STORAGE_BUCKET', 'B2B_BUCKET',
  'B2_BUCKET_NAME', 'S3_BUCKET', 'S3_BUCKET_NAME', 'BUCKET'];
const REGION_NAMES = ['AWS_REGION', 'AWS_DEFAULT_REGION', 'TIGRIS_REGION', 'B2B_REGION', 'S3_REGION'];

function envFile() {
  const out = {};
  const here = path.resolve(process.cwd());
  for (const d of [here, path.dirname(here)]) {
    const p = path.join(d, '.env');
    if (!fs.existsSync(p)) continue;
    let text = '';
    try { text = fs.readFileSync(p, 'utf8'); } catch (e) { continue; }
    for (let line of text.split(/\r?\n/)) {
      line = line.trim();
      if (!line || line.startsWith('#') || line.indexOf('=') < 0) continue;
      if (line.toLowerCase().startsWith('export ')) line = line.slice(7);
      const i = line.indexOf('=');
      const k = line.slice(0, i).trim();
      const v = line.slice(i + 1).trim().replace(/^['"]|['"]$/g, '');
      if (!(k in out)) out[k] = v;
    }
  }
  return out;
}

function env() { return Object.assign(envFile(), process.env); }

function pick(e, names) {
  for (const n of names) if (e[n]) return String(e[n]).trim();
  return '';
}

function scan(e, ...needles) {
  for (const k of Object.keys(e)) {
    const v = e[k];
    if (!v) continue;
    const ku = k.toUpperCase();
    if (needles.every(n => ku.indexOf(n) >= 0)) return String(v).trim();
  }
  return '';
}

function guess(e) {
  // Last resort: read odd names by shape, not by a list.
  // _ID / KEY_ID -> access, SECRET / *_KEY -> secret. --show prints the pick.
  let access = '';
  let secret = '';
  for (const k of Object.keys(e)) {
    const v = e[k];
    if (!v) continue;
    const ku = k.toUpperCase();
    if (['ENDPOINT', 'BUCKET', 'REGION', 'PREFIX'].some(x => ku.indexOf(x) >= 0)) continue;
    if (ku.indexOf('SECRET') >= 0) secret = secret || String(v).trim();
    else if (ku.indexOf('ACCESS') >= 0) access = access || String(v).trim();
    else if (ku.endsWith('_ID') || ku.indexOf('KEY_ID') >= 0 || ku.indexOf('KEYID') >= 0) access = access || String(v).trim();
    else if (ku.endsWith('_KEY') || ku.endsWith('APIKEY')) secret = secret || String(v).trim();
  }
  return [access, secret];
}

function cfg(e) {
  e = e ? Object.assign({}, e) : env();
  let endpoint = pick(e, ENDPOINT_NAMES) || scan(e, 'ENDPOINT');
  const bucket = pick(e, BUCKET_NAMES) || scan(e, 'BUCKET');
  const g = guess(e);
  const access = pick(e, ACCESS_NAMES) || g[0] || scan(e, 'ACCESS', 'KEY');
  const secret = pick(e, SECRET_NAMES) || g[1] || scan(e, 'SECRET');
  let region = pick(e, REGION_NAMES);
  if (endpoint && endpoint.indexOf('://') < 0) endpoint = 'https://' + endpoint;
  endpoint = endpoint.replace(/\/+$/, '');
  if (!region) {
    if (endpoint.indexOf('tigris') >= 0 || endpoint.indexOf('t3.storage.dev') >= 0) region = 'auto';
    else if (endpoint.indexOf('backblazeb2') >= 0) {
      const m = endpoint.match(/s3\.([a-z0-9-]+)\.backblazeb2\.com/);
      region = m ? m[1] : 'us-west-004';
    } else region = 'auto';
  }
  let prefix = e.POLLER_PREFIX || PREFIX;
  if (!prefix.endsWith('/')) prefix += '/';
  return { endpoint, bucket, access, secret, region, prefix };
}

function enc(s) {
  return encodeURIComponent(String(s)).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
}

function canonQuery(pairs) {
  const list = (pairs || []).map(([k, v]) => [enc(k), enc(v)]);
  list.sort((a, b) => (a[0] === b[0] ? (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0) : (a[0] < b[0] ? -1 : 1)));
  return list.map(([k, v]) => k + '=' + v).join('&');
}

function signKey(secret, datestamp, region, service) {
  let k = crypto.createHmac('sha256', 'AWS4' + secret).update(datestamp).digest();
  k = crypto.createHmac('sha256', k).update(region).digest();
  k = crypto.createHmac('sha256', k).update(service).digest();
  return crypto.createHmac('sha256', k).update('aws4_request').digest();
}

function sign(method, uri, query, headers, payloadHash, region, service, access, secret, amzdate) {
  const datestamp = amzdate.slice(0, 8);
  const hs = {};
  for (const k of Object.keys(headers)) hs[k.toLowerCase()] = String(headers[k]).trim().replace(/\s+/g, ' ');
  const names = Object.keys(hs).sort();
  const signed = names.join(';');
  const canonHeaders = names.map(n => n + ':' + hs[n] + '\n').join('');
  const canon = [method, uri, canonQuery(query), canonHeaders, signed, payloadHash].join('\n');
  const scope = datestamp + '/' + region + '/' + service + '/aws4_request';
  const sts = ['AWS4-HMAC-SHA256', amzdate, scope,
    crypto.createHash('sha256').update(canon, 'utf8').digest('hex')].join('\n');
  const sig = crypto.createHmac('sha256', signKey(secret, datestamp, region, service))
    .update(sts, 'utf8').digest('hex');
  return 'AWS4-HMAC-SHA256 Credential=' + access + '/' + scope +
    ', SignedHeaders=' + signed + ', Signature=' + sig;
}

async function call(method, key, query, body, c) {
  c = c || cfg();
  if (!(c.endpoint && c.bucket && c.access && c.secret)) {
    throw new Error('no bucket configured -- run: node poller_identity.js --show');
  }
  const host = new URL(c.endpoint).host;
  const p = '/' + enc(c.bucket) + (key ? '/' + key.split('/').map(enc).join('/') : '');
  const payload = Buffer.from(body || '', 'utf8');
  const ph = crypto.createHash('sha256').update(payload).digest('hex');
  const amzdate = new Date().toISOString().replace(/[:-]|\.\d{3}/g, '');
  const headers = { host, 'x-amz-content-sha256': ph, 'x-amz-date': amzdate };
  if (method === 'PUT' || method === 'POST') headers['content-type'] = 'application/json';
  const auth = sign(method, p, query, headers, ph, c.region, 's3', c.access, c.secret, amzdate);
  let url = c.endpoint + p;
  const qs = canonQuery(query);
  if (qs) url += '?' + qs;
  const res = await fetch(url, {
    method,
    headers: Object.assign({}, headers, { Authorization: auth }),
    body: (method === 'PUT' || method === 'POST') ? payload : undefined,
  });
  if (!res.ok) throw new Error(method + ' ' + p + ' -> ' + res.status);
  return Buffer.from(await res.arrayBuffer());
}

async function keys(prefix) {
  const raw = (await call('GET', '', [['list-type', '2'], ['prefix', prefix]])).toString('utf8');
  const out = [];
  const re = /<Key>([^<]+)<\/Key>/g;
  let m;
  while ((m = re.exec(raw))) out.push(m[1]);
  return out;
}

function lanIp() {
  const ifs = os.networkInterfaces();
  for (const name of Object.keys(ifs)) {
    for (const a of ifs[name] || []) {
      if (a.family === 'IPv4' && !a.internal) return a.address;
    }
  }
  return 'unknown';
}

async function egressIp() {
  if (cachedIp) return cachedIp;
  for (const u of ['https://api.ipify.org', 'https://ifconfig.co/ip']) {
    try {
      const r = await fetch(u, { signal: AbortSignal.timeout(3000) });
      const t = (await r.text()).trim();
      if (t) { cachedIp = t; return cachedIp; }
    } catch (e) { /* keep trying */ }
  }
  cachedIp = 'unknown';
  return cachedIp;
}

function role() {
  if (process.env.RENDER) return 'render';
  return process.platform === 'win32' ? 'local-pc' : 'other';
}

async function identity() {
  return {
    session: SESSION,
    role: role(),
    machine: os.hostname(),
    instance: process.env.RENDER_INSTANCE_ID || '',
    service: process.env.RENDER_SERVICE_NAME || '',
    pid: process.pid,
    ip: await egressIp(),
    lan_ip: lanIp(),
    commit: process.env.RENDER_GIT_COMMIT || '',
    region: process.env.RENDER_REGION || '',
    up_s: Math.floor((Date.now() - BOOT) / 1000),
    last_seen: Date.now() / 1000,
    last_seen_iso: new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'),
  };
}

async function bootLine() {
  const i = await identity();
  return '[WA-POLLER] ident session=' + i.session + ' role=' + i.role + ' machine=' + i.machine +
    ' ip=' + i.ip + ' lan=' + i.lan_ip + ' pid=' + i.pid +
    ' service=' + (i.service || '-') + ' region=' + (i.region || '-');
}

async function beat(force) {
  const now = Date.now();
  if (!force && now - lastBeat < BEAT_EVERY) return;
  lastBeat = now;
  try {
    const c = cfg();
    await call('PUT', c.prefix + SESSION + '.json', null, JSON.stringify(await identity()), c);
  } catch (e) { /* never let a heartbeat kill the poller */ }
}

async function locate(maxAge) {
  maxAge = maxAge || 600;
  const c = cfg();
  const now = Date.now() / 1000;
  const out = [];
  let ks = [];
  try { ks = await keys(c.prefix); } catch (e) { return []; }
  for (const k of ks) {
    if (k.endsWith('/') || k.endsWith(SESSION + '.json') || k.indexOf('/conflicts/') >= 0) continue;
    let row;
    try { row = JSON.parse((await call('GET', k, null, '', c)).toString('utf8')); } catch (e) { continue; }
    const age = now - Number(row.last_seen || 0);
    if (age <= maxAge) out.push([row, age]);
  }
  out.sort((a, b) => a[1] - b[1]);
  return out;
}

function peerLine(row, age) {
  return '[WA-POLLER] peer session=' + row.session + ' role=' + row.role + ' machine=' + row.machine +
    ' ip=' + row.ip + ' pid=' + row.pid + ' service=' + (row.service || '-') +
    ' commit=' + (row.commit || '-') + ' up=' + row.up_s + 's last=' + Math.round(age) + 's ago';
}

function verdict(peers, me) {
  try { const W = require('./wa-block'); peers = peers.filter(p => !W.peerHit(peerLine(p[0], p[1]))); } catch (e) {}
  const roles = new Set(peers.map(p => p[0].role));
  if (!peers.length) {
    return '[WA-POLLER] no living peer in the register -- a poller that cannot write heartbeats ' +
      '(local run without the bucket env vars, or a pre-deploy instance draining). Check your PC first.';
  }
  if (me === 'render' && roles.has('local-pc')) {
    return '[WA-POLLER] verdict: the duplicate is YOUR PC -- quit the tray / exe poller.';
  }
  if (me === 'local-pc' && roles.has('render')) {
    return '[WA-POLLER] verdict: the duplicate is the Render service -- the local poller must not poll.';
  }
  if (me === 'render') {
    const svc = [...new Set(peers.filter(p => p[0].role === 'render').map(p => p[0].service || '?'))].sort().join(', ');
    const mine = process.env.RENDER_SERVICE_NAME || '';
    const others = svc.split(', ').filter(x => x && x !== mine);
    if (!others.length && svc) return '[WA-POLLER] verdict: an OLD deploy of this same service is still polling: ' + svc + ' -- it should stand down by itself.';
    return '[WA-POLLER] verdict: a SECOND Render service is polling: ' + svc + ' -- strip WA_* from it.';
  }
  if (me === 'local-pc') {
    const pids = peers.filter(p => p[0].role === 'local-pc').map(p => p[0].pid).join(', ');
    return '[WA-POLLER] verdict: another local process is polling (pid ' + pids + ') -- kill it.';
  }
  return '[WA-POLLER] verdict: another instance of this same service -- two replicas on one key.';
}

async function reportConflict(detail) {
  const me = role();
  let peers = [];
  try { peers = await locate(); } catch (e) { peers = []; }
  const lines = peers.map(([r, a]) => peerLine(r, a));
  lines.push(verdict(peers, me));
  try {
    const c = cfg();
    const stamp = new Date().toISOString().replace(/[:-]|\.\d{3}/g, '').slice(0, 15);
    await call('PUT', c.prefix + CONFLICTS + stamp + '-' + SESSION + '.json', null,
      JSON.stringify({ reporter: SESSION, role: me, detail: String(detail || '').slice(0, 400),
        peers: peers.map(p => p[0]) }), c);
  } catch (e) { /* reporting a conflict must never throw */ }
  return lines;
}

async function prune(maxAge) {
  maxAge = maxAge || 86400;
  const c = cfg();
  const now = Date.now() / 1000;
  let n = 0;
  let ks = [];
  try { ks = await keys(c.prefix); } catch (e) { return 0; }
  for (const k of ks) {
    if (k.endsWith('/')) continue;
    try {
      const row = JSON.parse((await call('GET', k, null, '', c)).toString('utf8'));
      if (now - Number(row.last_seen || 0) > maxAge) { await call('DELETE', k, null, '', c); n++; }
    } catch (e) { /* skip */ }
  }
  return n;
}

function show() {
  const c = cfg();
  const mask = v => !v ? '(missing)' : (v.length <= 8 ? v : v.slice(0, 4) + '...' + v.slice(-4) + ' (len ' + v.length + ')');
  console.log('endpoint :', c.endpoint || '(missing)');
  console.log('bucket   :', c.bucket || '(missing)');
  console.log('region   :', c.region);
  console.log('access   :', mask(c.access));
  console.log('secret   :', mask(c.secret));
  console.log('prefix   :', c.prefix);
  console.log('role     :', role());
  console.log('session  :', SESSION);
}

function selftest() {
  let ok = true;
  const empty = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
  const sig = sign('GET', '/test.txt', [], {
    host: 'examplebucket.s3.amazonaws.com', range: 'bytes=0-9',
    'x-amz-content-sha256': empty, 'x-amz-date': '20130524T000000Z',
  }, empty, 'us-east-1', 's3', 'AKIAIOSFODNN7EXAMPLE',
  'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY', '20130524T000000Z');
  const want = 'f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41';
  let hit = sig.indexOf(want) >= 0;
  console.log((hit ? 'PASS' : 'FAIL'), 'sigv4 matches the AWS S3 get-object vector');
  ok = ok && hit;

  const q = canonQuery([['list-type', '2'], ['prefix', 'jarvis/pollers/']]);
  hit = q === 'list-type=2&prefix=jarvis%2Fpollers%2F';
  console.log((hit ? 'PASS' : 'FAIL'), 'canonical query:', q);
  ok = ok && hit;

  const fake = { SOMETHING_B2B_ID: '004deadbeef', SOMETHING_B2B_KEY: 'K004secret',
    SOME_BUCKET_NAME: 'jarvis-mem', SOME_ENDPOINT: 'https://s3.us-west-004.backblazeb2.com' };
  const c = cfg(fake);
  hit = c.bucket === 'jarvis-mem' && c.access === '004deadbeef' && c.secret === 'K004secret' &&
    c.region === 'us-west-004' && c.endpoint.indexOf('https://') === 0;
  console.log((hit ? 'PASS' : 'FAIL'), 'env scan picks odd names:', c.bucket, c.region);
  ok = ok && hit;

  const c2 = cfg({ AWS_ACCESS_KEY_ID: 'tid_x', AWS_SECRET_ACCESS_KEY: 'tsec_y',
    BUCKET_NAME: 'b', AWS_ENDPOINT_URL_S3: 'https://fly.storage.tigris.dev' });
  hit = c2.region === 'auto';
  console.log((hit ? 'PASS' : 'FAIL'), 'tigris endpoint implies region auto');
  ok = ok && hit;
  return ok;
}

module.exports = { bootLine, beat, reportConflict, locate, peerLine, prune, cfg, show, selftest, SESSION };

if (require.main === module) {
  (async () => {
    const cmd = process.argv[2] || '--show';
    if (cmd === '--selftest') process.exit(selftest() ? 0 : 1);
    if (cmd === '--show') { show(); return; }
    if (cmd === '--beat') { await beat(true); console.log('heartbeat written for session', SESSION); return; }
    if (cmd === '--peers') {
      const rows = await locate();
      if (!rows.length) { console.log('register empty (or no credentials)'); return; }
      rows.forEach(([r, a]) => console.log(peerLine(r, a)));
      return;
    }
    if (cmd === '--prune') { console.log('pruned', await prune(), 'stale rows'); return; }
    console.log('usage: node poller_identity.js --show|--beat|--peers|--prune|--selftest');
  })();
}
