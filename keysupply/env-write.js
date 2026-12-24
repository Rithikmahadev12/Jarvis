'use strict';
/**
 * keysupply/env-write.js — safe in-place .env mutation.
 *
 * Rules, tested:
 *   replace the matching KEY= line, never append a duplicate
 *   write KEY= once when absent
 *   never touch an unrelated line
 *   keep a .env.bak of the previous bytes before changing anything
 *   atomic (tmp + rename), mode 0600
 */
const fs = require('fs');
const path = require('path');

function envPath(p) {
  if (p) return path.resolve(p);
  if (process.env.JARVIS_ENV_FILE) return path.resolve(process.env.JARVIS_ENV_FILE);
  return path.resolve(process.env.JARVIS_ROOT || process.cwd(), '.env');
}

function readEnv(file) {
  try { return fs.readFileSync(file, 'utf8'); } catch (e) {
    if (e.code === 'ENOENT') return '';
    throw e;
  }
}

/** Set one key. Returns { changed, previous, file }. */
function setKey(name, value, { file: f, keepBackup = true } = {}) {
  if (!/^[A-Z][A-Z0-9_]*$/.test(name)) throw new Error('bad env name: ' + name);
  const file = envPath(f);
  const before = readEnv(file);
  const line = `${name}=${String(value)}`;
  const re = new RegExp('^[ \\t]*' + name + '=.*$', 'm');
  const found = re.exec(before);
  const previous = found ? found[0].replace(/^[ \t]*/, '') : null;

  let after;
  if (found) after = before.replace(re, line);
  else after = (before && !before.endsWith('\n') ? before + '\n' : before) + line + '\n';

  // Guard rails: exactly one occurrence, all other keys intact.
  const count = (after.match(new RegExp('^' + name + '=', 'gm')) || []).length;
  if (count !== 1) throw new Error(`dup ${name} after write (${count})`);
  const otherBefore = before.split('\n').filter((l) => l && !l.startsWith(name + '=')).length;
  const otherAfter = after.split('\n').filter((l) => l && !l.startsWith(name + '=')).length;
  if (otherBefore !== otherAfter) throw new Error('unrelated keys changed');

  if (keepBackup && before) fs.writeFileSync(file + '.bak', before, { mode: 0o600 });
  const tmp = file + '.tmp-' + process.pid;
  fs.writeFileSync(tmp, after, { mode: 0o600 });
  fs.renameSync(tmp, file);
  process.env[name] = String(value);
  return { changed: before !== after, previous, file };
}

module.exports = { setKey, readEnv, envPath };
