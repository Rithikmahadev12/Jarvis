'use strict';
/**
 * patch-wa-poller.js -- wire poller_identity.js into the existing WhatsApp poller.
 *
 *   node patch-wa-poller.js             patch the poller in this directory
 *   node patch-wa-poller.js --dry       show every line it would add, write nothing
 *   node patch-wa-poller.js --revert    put the .bak back
 *
 * It is idempotent (a second run says "already patched"), it keeps a backup as
 * <file>.bak, and it runs `node --check` on the result before keeping the change.
 * If the check fails, the original comes back and nothing is left half-edited.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const args = process.argv.slice(2);
const DRY = args.includes('--dry');
const REVERT = args.includes('--revert');
const HERE = process.cwd();

function findPoller(dir) {
  let names = [];
  try { names = fs.readdirSync(dir); } catch (e) { return null; }
  const cands = names.filter(n => /^whatsapp[-_]?poll.*\.js$/i.test(n));
  for (const n of cands) {
    const p = path.join(dir, n);
    const t = fs.readFileSync(p, 'utf8');
    if (t.indexOf('[WA-POLLER]') >= 0) return p;
  }
  return null;
}

// Insert whole lines directly after the line that contains `needle`.
function afterLine(text, needle, lines) {
  const i = text.indexOf(needle);
  if (i < 0) return null;
  const nl = text.indexOf('\n', i);
  const at = nl < 0 ? text.length : nl + 1;
  const lineStart = text.lastIndexOf('\n', i) + 1;
  const m = text.slice(lineStart, i).match(/^[ \t]*/);
  const indent = m ? m[0] : '';
  const block = lines.map(l => indent + l).join('\n') + '\n';
  return text.slice(0, at) + block + text.slice(at);
}

const REQUIRE_LINE =
  "const POLLER_ID = require('./poller_identity'); // who-am-I register, added by patch-wa-poller";

const BOOT_LINES = [
  "try { POLLER_ID.bootLine().then(function (l) { console.log(l); }).catch(function () {}); } catch (e) {}",
  "try { POLLER_ID.beat(true).catch(function () {}); setInterval(function () { POLLER_ID.beat().catch(function () {}); }, 30000); } catch (e) {}",
];

function conflictLines(tag) {
  return [
    "try { POLLER_ID.reportConflict(" + tag + ").then(function (ls) { ls.forEach(function (l) { console.warn(l); }); }).catch(function () {}); } catch (e) {}",
  ];
}

function check(file, text) {
  const tmp = file + '.check.js';   // .js: node --check refuses an unknown extension
  fs.writeFileSync(tmp, text, 'utf8');
  try {
    execFileSync(process.execPath, ['--check', tmp], { stdio: 'pipe' });
    return true;
  } catch (e) {
    return false;
  } finally {
    try { fs.unlinkSync(tmp); } catch (e) {}
  }
}

function main() {
  const file = findPoller(HERE);
  if (!file) {
    console.log('no whatsapp-poll*.js with [WA-POLLER] in it here — cd to C:\\Users\\Rithik\\Jarvis first');
    process.exit(1);
  }
  const base = path.basename(file);
  const orig = fs.readFileSync(file, 'utf8');
  const bak = file + '.bak';

  if (REVERT) {
    if (!fs.existsSync(bak)) { console.log('no backup to revert to: ' + bak); process.exit(1); }
    fs.copyFileSync(bak, file);
    console.log('reverted ' + base + ' from ' + path.basename(bak));
    return;
  }

  if (orig.indexOf("require('./poller_identity')") >= 0) {
    console.log(base + ' is already patched — nothing to do');
    return;
  }

  let text = orig;
  const missing = [];

  // 1. the require, right after 'use strict' if it has one
  if (text.indexOf(REQUIRE_LINE) < 0) {
    const strict = /^(\s*['"]use strict['"];?\s*\r?\n)/.exec(text);
    if (strict) text = strict[0] + REQUIRE_LINE + '\n' + text.slice(strict[0].length);
    else text = REQUIRE_LINE + '\n' + text;
  }

  // 2. boot line + heartbeat timer, next to the existing "This process:" log
  let n = afterLine(text, 'This process:', BOOT_LINES);
  if (n === null) missing.push('boot log ("This process:")');
  else text = n;

  // 3. the 409 in the probe / held-session path
  n = afterLine(text, 'probe conflict', conflictLines("'probe conflict'"));
  if (n === null) missing.push('probe conflict 409');
  else text = n;

  // 4. the mid-run 409
  n = afterLine(text, '409 detail', conflictLines("typeof msg !== 'undefined' ? msg : '409'"));
  if (n === null) missing.push('mid-run 409');

  if (DRY) {
    console.log('--- would patch ' + base + ' ---');
    const a = orig.split('\n');
    const b = text.split('\n');
    console.log('lines: ' + a.length + ' -> ' + b.length);
    for (const l of b) if (a.indexOf(l) < 0) console.log('+ ' + l.trim());
    if (missing.length) console.log('anchors not found: ' + missing.join(', '));
    return;
  }

  const ok = check(file, text);
  if (!ok) {
    console.log('node --check failed on the patched text — ' + base + ' left unchanged');
    console.log('show this to me: ' + missing.join(', '));
    process.exit(1);
  }

  if (!fs.existsSync(bak)) fs.copyFileSync(file, bak);
  fs.writeFileSync(file, text, 'utf8');
  console.log('patched ' + base + '  (backup: ' + path.basename(bak) + ')');
  console.log('added: require, boot line, 30s heartbeat, 409 reporter x' + (missing.length ? 2 - missing.length : 2));
  if (missing.length) console.log('anchors NOT found, add those by hand: ' + missing.join(', '));

  try {
    execFileSync(process.execPath, ['--check', file], { stdio: 'pipe' });
    console.log('node --check ' + base + ': ok');
  } catch (e) {
    console.log('node --check ' + base + ': FAILED');
    process.exit(1);
  }
}

main();
