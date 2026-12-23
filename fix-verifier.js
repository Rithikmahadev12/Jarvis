const fs = require('fs');
const V = 'verify-blockinst.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];
let S = fs.readFileSync(V, 'utf8');

const HB = "    if (!b2.hb()) bad.push('heartbeat timer was not scheduled');";
if (S.includes('module exports heartbeat()')) log.push('have    export checks');
else if (S.includes(HB)) {
  S = S.replace(HB, [
    "    if (typeof b2.heartbeat !== 'function') bad.push('module does not export heartbeat()');",
    "    else good.push('module exports heartbeat()');",
    "    if (typeof b2.note409 !== 'function' || typeof b2.reset409 !== 'function') bad.push('module does not export note409/reset409');",
    "    else good.push('module exports note409() and reset409()');"
  ].join('\n'));
  log.push('ok      hb() replaced with export checks');
} else miss.push('hb() check not found');

const RP = '    // real path: mcujarvis through the env, one heartbeat, sticky afterwards';
if (S.includes('409 wait escalates on repeated conflicts')) log.push('have    escalation test');
else if (S.includes(RP)) {
  S = S.replace(RP, [
    '    // 409 escalation: must really grow, and a clean poll must reset it',
    '    delete process.env.WA_POLL_AGGRESSIVE;',
    '    let pv = 0, esc = 0;',
    '    for (let i = 0; i < 8; i++) {',
    "      const d = b2.note409();",
    '      if (i > 1) { esc++; if (d <= pv) bad.push(\'409 wait does not escalate at attempt \' + (i + 1)); }',
    '      pv = d;',
    '    }',
    "    if (esc === 6) good.push('409 wait escalates on repeated conflicts');",
    "    if (pv > 60000) good.push('409 wait reaches minutes, not seconds: ' + Math.round(pv / 1000) + 's');",
    "    else bad.push('409 wait never reaches minutes: ' + Math.round(pv / 1000) + 's');",
    '    b2.reset409();',
    "    if (b2.note409() >= pv) bad.push('a clean poll does not reset the 409 escalation');",
    "    else good.push('a clean poll resets the 409 escalation');",
    '',
    RP
  ].join('\n'));
  log.push('ok      escalation test added (8 attempts, then reset)');
} else miss.push('real-path anchor not found');

if (!S.includes("if (!/_wait > 0/") && !S.includes('cycle sleeps the computed 409 wait')) miss.push('wait checks missing');
if (!S.includes("_wait = 0; waitAfter = 0;")) {
  const A = "    if (!/dupCount <= 2/.test(S)) bad.push('409 wait has no fast-path for the first attempts');";
  if (S.includes(A)) {
    S = S.replace(A, [
      "    if (!/_wait = 0; waitAfter = 0;/.test(S)) bad.push('the wait is not cleared after sleeping');",
      "    else good.push('the wait is cleared after sleeping');",
      A
    ].join('\n'));
    log.push('ok      wait-cleared check added');
  } else miss.push('fast-path anchor not found');
} else log.push('have    wait-cleared check');

log.forEach(function (l) { console.log(l); });
miss.forEach(function (m) { console.log('MISS            ' + m); });
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(V, S, 'utf8');
console.log('\nwritten');
