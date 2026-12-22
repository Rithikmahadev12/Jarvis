const fs = require('fs');
const POLL = 'whatsapp-poller.js';
const ID = 'poller_identity.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];

// ---- 1. conflict backoff must actually sleep what it logs ----
let S = fs.readFileSync(POLL, 'utf8');

if (S.includes('const _wait =')) log.push('have    conflict wait');
else {
  const wAt = S.indexOf('let waitAfter = 0;');
  const dAt = S.indexOf('dupCount++;');
  if (wAt < 0) miss.push('waitAfter declaration not found');
  if (dAt < 0) miss.push('dupCount++ not found');
  if (wAt >= 0 && dAt >= 0 && dAt > wAt) {
    S = S.slice(0, wAt) + 'let waitAfter = 0;\n    let _wait      = 0;' + S.slice(wAt + 'let waitAfter = 0;'.length);

    const end = S.indexOf('if (INSTANCE.where === "RENDER")', dAt);
    if (end < 0) miss.push('end of the 409 block not found');
    else {
      const start = S.lastIndexOf('\n', dAt - 1) + 1;
      const block = [
        '        dupCount++;',
        '        waitAfter = Math.min(PASSIVE_WAIT_MS * dupCount, 15 * 60_000);',
        '        _wait = (/^(1|true|yes|on)$/i.test(String(process.env.WA_POLL_AGGRESSIVE || "").trim()) || dupCount <= 2)',
        '          ? _conflictDelay()',
        '          : waitAfter + Math.floor(Math.random() * 700);',
        '        console.warn(`[WA-POLLER] Mid-run 409 for ${userKey} (${dupCount}) - waiting ${Math.round(_wait / 1000)}s.`);',
        '        console.warn(`[WA-POLLER] 409 detail - me: ${instanceTag()} | key ...${String(whatsappApiKey).slice(-4)} | provider said: ${msg.slice(0, 400)}`);',
        '        if (POLLER_ID) POLLER_ID.reportConflict(String(Date.now())).then(function (ls) { ls.forEach(function (x) { console.warn(WA_BLOCKLIB.mark(x)); }); }).catch(function (e) { console.warn("[WA-POLLER] reportConflict failed:", e.message); });',
        ''
      ].join('\n');
      S = S.slice(0, start) + block + S.slice(end);
      log.push('ok      real 409 backoff (was sleeping ~1s while logging minutes)');
    }
  }
}

if (S.includes('await sleep(_wait)')) log.push('have    wait honoured');
else if (S.includes('if (waitAfter > 0) await sleep(_conflictDelay());')) {
  S = S.replace('if (waitAfter > 0) await sleep(_conflictDelay());',
                'if (_wait > 0) await sleep(_wait);\n    else if (waitAfter > 0) await sleep(_conflictDelay());');
  log.push('ok      honour _wait at the end of the cycle');
} else miss.push('cycle tail sleep not found');

if (S.includes('_wait = waitAfter;')) log.push('have    401 wait honoured');
else if (S.includes('waitAfter = 5 * 60_000;')) {
  S = S.replace('waitAfter = 5 * 60_000;', 'waitAfter = 5 * 60_000;\n        _wait = waitAfter;');
  log.push('ok      401 rejection now waits its 5 min too');
} else miss.push('401 branch not found');

// ---- 2. verdict must ignore peers we already blocked ----
let I = fs.readFileSync(ID, 'utf8');
if (I.includes('W.peerHit(peerLine')) log.push('have    verdict filter');
else if (I.includes('function verdict(peers, me) {')) {
  I = I.replace('function verdict(peers, me) {',
    'function verdict(peers, me) {\n' +
    '  try { const W = require(\'./wa-block\'); peers = peers.filter(p => !W.peerHit(peerLine(p[0], p[1]))); } catch (e) {}');
  if (I.includes('an OLD deploy of this same service')) log.push('have    old-deploy verdict');
  else I = I.replace(
    "    return '[WA-POLLER] verdict: a SECOND Render instance is polling: ' + svc + ' -- strip WA_* from it.';",
    "    const mine = process.env.RENDER_SERVICE_NAME || '';\n" +
    "    const others = svc.split(', ').filter(x => x && x !== mine);\n" +
    "    if (!others.length && svc) return '[WA-POLLER] verdict: an OLD deploy of this same service is still polling: ' + svc + ' -- it should stand down by itself.';\n" +
    "    return '[WA-POLLER] verdict: a SECOND Render service is polling: ' + svc + ' -- strip WA_* from it.';");
  log.push('ok      verdict skips blocked peers and names old deploys');
} else miss.push('verdict() not found');

log.forEach(l => console.log(l));
miss.forEach(m => console.log('MISS            ' + m));
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(POLL, S, 'utf8');
fs.writeFileSync(ID, I, 'utf8');
console.log('\nwritten');
