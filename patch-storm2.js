const fs = require('fs');
const POLL = 'whatsapp-poller.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];
let S = fs.readFileSync(POLL, 'utf8');

if (S.includes('WA_BLOCKLIB.note409()')) log.push('have    error-path escalation');
else {
  const L = S.split('\n');
  const li = L.findIndex(function (x) { return x.includes('[WA-POLLER] Error #'); });
  if (li < 0) miss.push('Error # print line not found');
  else {
    const ind = (L[li].match(/^\s*/) || [''])[0];
    const mid = L[li].indexOf('`') >= 0;
    if (!mid) miss.push('Error # line is not a template literal');
    const pre = [
      ind + '_wait = WA_BLOCKLIB.note409();',
      ind + 'waitAfter = _wait;',
      ind + "if (/429/.test(String(msg))) _wait = Math.max(_wait, 5 * 60_000);"
    ];
    const post = [
      ind + 'if (POLLER_ID) { try { const _ls = await POLLER_ID.reportConflict(String(Date.now())); _ls.forEach(function (x) { console.warn(WA_BLOCKLIB.mark(x)); }); } catch (e) {} }',
      ind + '{ const _why = WA_BLOCKLIB.hit({}); if (/^(superseded|waiting)/.test(String(_why))) { console.warn("[WA-POLLER] standing down: " + _why); WA_BLOCKLIB.heartbeat(_why); return; } }',
      ind + 'await sleep(_wait);',
      ind + '_wait = 0; waitAfter = 0;'
    ];
    L.splice(li, 0, ...pre);
    L.splice(li + pre.length + 1, 0, ...post);
    S = L.join('\n');
    log.push('ok      error-path 409: dump peers, escalate, stand down, then sleep (line ' + (li + 1) + ')');
  }
}

if (S.includes('WA_BLOCKLIB.reset409();')) log.push('have    escalation reset');
else {
  const L = S.split('\n');
  const li = L.findIndex(function (x) { return x.includes('no new messages'); });
  if (li < 0) miss.push('"no new messages" line not found');
  else {
    const ind = (L[li].match(/^\s*/) || [''])[0];
    L.splice(li + 1, 0, ind + 'WA_BLOCKLIB.reset409();');
    S = L.join('\n');
    log.push('ok      escalation resets after a clean poll (line ' + (li + 1) + ')');
  }
}

log.forEach(function (l) { console.log(l); });
miss.forEach(function (m) { console.log('MISS            ' + m); });
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(POLL, S, 'utf8');
console.log('\nwritten');
