const fs = require('fs');
const P = 'whatsapp-poller.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];
let S = fs.readFileSync(P, 'utf8');

const OLD = [
  '        waitAfter = Math.min(5_000 * Math.pow(2, errorCount - 1), 60_000);',
  '        _wait = WA_BLOCKLIB.note409();',
  '        waitAfter = _wait;',
  '        if (/429/.test(String(msg))) _wait = Math.max(_wait, 5 * 60_000);'
].join('\n');
const NEW = [
  '        _wait = WA_BLOCKLIB.note409();',
  '        if (/429/.test(String(msg))) _wait = Math.max(_wait, 5 * 60_000);',
  '        waitAfter = _wait;'
].join('\n');
if (S.includes(NEW)) log.push('have    dead errorCount curve removed');
else if (S.includes(OLD)) { S = S.replace(OLD, NEW); log.push('ok      drop the dead errorCount curve, set waitAfter after the 429 bump'); }
else miss.push('backoff block not found');

const LOGOLD = 'waiting ${waitAfter / 1000}s.';
const LOGNEW = 'waiting ${Math.round(_wait / 1000)}s.';
if (S.includes(LOGNEW)) log.push('have    honest log');
else if (S.includes(LOGOLD)) { S = S.replace(LOGOLD, LOGNEW); log.push('ok      log prints what is actually slept'); }
else miss.push('Error # log line not found');

log.forEach(function (l) { console.log(l); });
miss.forEach(function (m) { console.log('MISS            ' + m); });
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(P, S, 'utf8');
console.log('\nwritten');
