const fs = require('fs');
const V = 'verify-blockinst.js';
const apply = process.argv.includes('--apply');
const log = [], miss = [];
let S = fs.readFileSync(V, 'utf8');

const DAN = "    else good.push('heartbeat timer scheduled');";
if (!S.includes(DAN)) log.push('have    no dangling else');
else { S = S.replace(DAN, "    good.push('heartbeat timer scheduled');"); log.push('ok      dangling else repaired'); }

if (!/module does not export heartbeat/.test(S)) miss.push('export checks missing');
if (!/409 wait escalates on repeated conflicts/.test(S)) miss.push('escalation checks missing');
if (!/the wait is not cleared after sleeping/.test(S)) miss.push('wait-cleared check missing');
if (!/const HB = /.test(S)) log.push('have    one-shot');
if (S.split("good.push('heartbeat timer scheduled');").length - 1 !== 1) miss.push('heartbeat-scheduled push is not unique');

log.forEach(function (l) { console.log(l); });
miss.forEach(function (m) { console.log('MISS            ' + m); });
if (miss.length) { console.log('\nnothing written'); process.exit(0); }
if (!apply) { console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(V, S, 'utf8');
console.log('\nwritten');
