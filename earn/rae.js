'use strict';
/**
 * earn/rae.js — bridge to reverse-api-engineer.
 *
 * RAE turns a HAR capture into a typed client. We do not reimplement it: we
 * shell out to its CLI with a HAR file and read the generated directory back.
 * Path from RAE_CLI (default `rae`), so pipx or a checkout both work. Bounded,
 * never throws into the loop.
 */

const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');

const cli = () => process.env.RAE_CLI || 'rae';
const outRoot = () => path.resolve(process.env.EARN_OUT || path.join(process.env.JARVIS_ROOT || process.cwd(), 'data', 'earn'));

function available() {
  return new Promise((resolve) => {
    const p = spawn(cli(), ['--version'], { stdio: 'ignore' });
    p.on('error', () => resolve(false));
    p.on('close', (code) => resolve(code === 0));
    setTimeout(() => { try { p.kill(); } catch { /* gone */ } resolve(false); }, 4000);
  });
}

/** Generate a client from a HAR. @returns {Promise<{ok:boolean, dir?:string, why?:string}>} */
async function fromHar(harPath, { name = null, timeoutMs = 180000, cwd = process.cwd(), spawnImpl = spawn } = {}) {
  if (!harPath || !fs.existsSync(harPath)) return { ok: false, why: 'no such HAR file: ' + harPath };
  const slug = (name || path.basename(harPath).replace(/\.(har|json)$/i, '')).replace(/[^a-z0-9-]+/gi, '-').toLowerCase();
  const dir = path.join(outRoot(), 'clients', slug);
  fs.mkdirSync(dir, { recursive: true });

  return new Promise((resolve) => {
    const p = spawnImpl(cli(), ['generate', '--har', harPath, '--out', dir], { cwd, env: process.env });
    let log = '';
    const cap = (b) => { log = (log + b.toString()).slice(-4000); };
    p.stdout.on('data', cap);
    p.stderr.on('data', cap);
    const timer = setTimeout(() => { try { p.kill('SIGKILL'); } catch { /* gone */ } }, timeoutMs);
    p.on('error', (e) => { clearTimeout(timer); resolve({ ok: false, why: 'cannot run rae: ' + e.message }); });
    p.on('close', (code) => {
      clearTimeout(timer);
      if (code !== 0) return resolve({ ok: false, why: `rae exited ${code}`, log, dir });
      const files = fs.existsSync(dir) ? fs.readdirSync(dir) : [];
      if (!files.length) return resolve({ ok: false, why: 'rae produced no files', log, dir });
      resolve({ ok: true, dir, files, log });
    });
  });
}

module.exports = { available, fromHar, cli, outRoot };
