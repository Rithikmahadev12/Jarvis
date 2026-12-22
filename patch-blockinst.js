const fs = require('fs');
const POLL = 'whatsapp-poller.js';
const MOD = 'wa-block.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];

const MODTEXT = [
"// Generated: explicit instance blocklist.",
"// Listed instances still register and beat, but never poll WhatsApp.",
"const os = require('os');",
"",
"const BLOCKED = [",
"    {",
"      instance: 'srv-dad1qjafngtc73ffqvm0',",
"      service: 'mcujarvis',",
"      ip: '74.220.48.219',",
"      sessions: ['cdcf04b4', '655840c1', 'e70776ab'],",
"      added: '2026',",
"      note: 'second Render service on the same repo; 409 every few seconds'",
"    }",
"];",
"",
"function self() {",
"    return { host: String(os.hostname() || ''), service: String(process.env.RENDER_SERVICE_NAME || '') };",
"}",
"",
"function peerHit(line) {",
"    for (const e of BLOCKED) {",
"      if (e.instance && line.includes('machine=' + e.instance)) return e;",
"      if (e.ip && line.includes('ip=' + e.ip)) return e;",
"      if (e.service && line.includes('service=' + e.service)) return e;",
"    }",
"    return null;",
"}",
"",
"function mark(line) {",
"    const e = peerHit(line);",
"    return e ? line + '   [BLOCKED ' + (e.instance || e.service) + ']' : line;",
"}",
"",
"function hit(extra) {",
"    const s = self();",
"    if (extra) Object.assign(s, extra);",
"    const env = String(process.env.WA_BLOCK || '').toLowerCase().split(',').map(function (x) { return x.trim(); }).filter(Boolean);",
"    for (const e of BLOCKED) {",
"      if (e.service && env.indexOf(e.service.toLowerCase()) >= 0) return 'env ' + e.service;",
"      if (e.service && s.service === e.service) return 'service ' + e.service;",
"      if (e.instance && s.host.indexOf(e.instance) === 0) return 'instance ' + e.instance;",
"    }",
"    if (s.host && env.indexOf(s.host.toLowerCase()) >= 0) return 'env host ' + s.host;",
"    return null;",
"}",
"",
"module.exports = { BLOCKED: BLOCKED, hit: hit, mark: mark, self: self, peerHit: peerHit };",
""].join('\n');

if (fs.existsSync(MOD) && fs.readFileSync(MOD, 'utf8').includes('srv-dad1qjafngtc73ffqvm0')) log.push('have    wa-block.js');
else { log.push('ok       write wa-block.js'); if (apply) fs.writeFileSync(MOD, MODTEXT, 'utf8'); }

let S = fs.readFileSync(POLL, 'utf8');
if (S.includes("require('./wa-block')")) log.push('have     require');
else {
    const reql = "const WA_BLOCKLIB = require('./wa-block');\n";
    // insert after a shebang or a "use strict" directive so strict mode stays a prologue
    const _nl = S.indexOf('\n');
    const _first = S.indexOf('\n') >= 0 ? S.slice(0, _nl).replace(/^\uFEFF/, '').trim() : '';
    if (S.indexOf('#!') === 0) S = S.slice(0, _nl + 1) + reql + S.slice(_nl + 1);
    else if (/^['"]use strict['"];?$/.test(_first)) S = S.slice(0, _nl + 1) + reql + S.slice(_nl + 1);
    else S = reql + S;
    log.push('ok     add require');
}

const cl = 'ls.forEach(function (x) { console.warn(x); });';
if (S.includes('WA_BLOCKLIB.mark(x)')) log.push('have      peer tag');
else if (S.includes(cl)) { S = S.replace(cl, 'ls.forEach(function (x) { console.warn(WA_BLOCKLIB.mark(x)); });'); log.push('ok         tag blocked peers in the log'); }
else miss.push('peer print line not found');

const L = S.split('\n');
function fnStart(from) {
    for (let i = from; i >= Math.max(0, from - 40); i--) {
        if (!/^\s{0,8}(async\s+)?function\b/.test(L[i]) && !/^\s{0,8}(async\s*)?\([^)]*\)\s*=>/.test(L[i]) && !/^\s{0,8}const\s+\w+\s*=\s*(async\s*)?\(/.test(L[i])) continue;
        for (let j = i; j <= Math.min(i + 4, from); j++) {
            const k = L[j].indexOf('{');
            if (k >= 0) return { head: i, at: j, indent: (L[j].match(/^\s*/) || [''])[0] };
        }
        return null;
    }
    return null;
}

const spots = [];
for (const a of ['will probe after boot delay', 'starting poll loop.']) {
    let li = -1;
    for (let i = 0; i < L.length; i++) if (L[i].includes(a)) { li = i; break; }
    if (li < 0) { miss.push('anchor missing: ' + a); continue; }
    const f = fnStart(li);
    if (!f) { miss.push('no function head within 40 lines above ' + (li + 1)); continue; }
    if (spots.some(function (s) { return s.at === f.at; })) { log.push('have    guard already covers "' + a + '"'); continue; }
    spots.push({ at: f.at, indent: f.indent, line: f.head + 1, code: L[f.head].trim().slice(0, 60) });
}
spots.forEach(function (s) { log.push('ok         guard -> function at line ' + s.line + ': ' + s.code); });

spots.sort(function (x, y) { return y.at - x.at; });
for (const s of spots) {
    L.splice(s.at + 1, 0,
        s.indent + "  const _blk = WA_BLOCKLIB.hit();",
        s.indent + "  if (_blk) { console.warn(`[WA-POLLER] BLOCKED (${_blk}) -- this instance does not poll WhatsApp.`); return; }");
}

log.forEach(function (l) { console.log(l); });
miss.forEach(function (m) { console.log('MISS            ' + m); });
if (spots.length < 1) miss.push('no guard inserted');
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(POLL, L.join('\n'), 'utf8');
console.log('\nwritten');
