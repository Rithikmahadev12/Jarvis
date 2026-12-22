const fs = require('fs');
const f = 'whatsapp-poller.js';
let s = fs.readFileSync(f, 'utf8');
const apply = process.argv.includes('--apply');
const out = [];
function sub(re, to, label) {
  const g = new RegExp(re.source, re.flags.includes('g') ? re.flags : re.flags + 'g');
  if (!g.test(s)) { out.push('MISS  ' + label); return; }
  s = s.replace(g, to);
  out.push('ok    ' + label);
}
sub(/const BOOT_DELAY_MS\s*=\s*35_000;/, 'const BOOT_DELAY_MS    = 8_000;', 'boot delay 35s -> 8s');
sub(/(const POLLER_ID[^\n]*\n)/, '$1let _c409 = 0, _last409 = 0;\nfunction _conflictDelay() {\n  const now = Date.now();\n  if (now - _last409 > 60000) _c409 = 0;\n  _last409 = now; _c409++;\n  const ladder = [1200, 1500, 2000, 2500, 3000, 4000, 6000, 10000, 20000, 45000];\n  return ladder[Math.min(_c409 - 1, ladder.length - 1)] + Math.floor(Math.random() * 700);\n}\n', 'add conflict backoff ladder');
for (const re of [/await\s+sleep\(\s*5\s*\*\s*60\s*\*\s*1000\s*\)/g, /await\s+sleep\(\s*5\s*\*\s*60_000\s*\)/g, /await\s+sleep\(\s*300_?000\s*\)/g, /await\s+sleep\(\s*5\s*\*\s*60000\s*\)/g]) {
  if (re.test(s)) { s = s.replace(re, 'await sleep(_conflictDelay())'); out.push('ok    conflict sleep -> backoff ladder'); }
}
sub(/\u2014 waiting 5 min\./g, '- reclaiming fast.', 'log text: reclaiming fast');
sub(/Retrying in 5 min\./g, 'Retrying fast.', 'log text: retrying fast');
out.forEach(l => console.log(l));
if (out.some(l => l.startsWith('MISS'))) console.log('\\nWARNING: some anchors missed - paste the output');
if (!apply) { console.log('\\n--dry, nothing written'); process.exit(0); }
fs.writeFileSync(f, s, 'utf8');
console.log('\\nwritten');
