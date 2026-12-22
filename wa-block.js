// Generated: explicit instance blocklist.
// Listed instances still register and beat, but never poll WhatsApp.
const os = require('os');

const BLOCKED = [
    {
      instance: 'srv-dad1qjafngtc73ffqvm0',
      service: 'mcujarvis',
      ip: '74.220.48.219',
      sessions: ['cdcf04b4', '655840c1', 'e70776ab'],
      added: '2026',
      note: 'second Render service on the same repo; 409 every few seconds'
    },
    {
      instance: 'ci-runner',
      prefix: 'runnervm',
      ip: '128.24.35.10',
      sessions: [],
      added: '2026',
      env: 'GITHUB_ACTIONS',
      override: 'WA_FORCE_POLL',
      // prefix/ip are log tags only - the block rule is the ci check in hit()
      note: 'GitHub Actions runner - random hostname per run, so the block is by env'
    }
];

function self() {
    return {
      host: String(os.hostname() || ''),
      service: String(process.env.RENDER_SERVICE_NAME || ''),
      ci: String(process.env.GITHUB_ACTIONS || '')
    };
}

function peerHit(line) {
    for (const e of BLOCKED) {
      if (e.instance && line.includes('machine=' + e.instance)) return e;
      if (e.prefix && line.includes('machine=' + e.prefix)) return e;
      if (e.ip && line.includes('ip=' + e.ip)) return e;
      if (e.service && line.includes('service=' + e.service)) return e;
    }
    return null;
}

function mark(line) {
    const e = peerHit(line);
    return e ? line + '   [BLOCKED ' + (e.instance || e.service) + ']' : line;
}

function hit(extra) {
    const s = self();
    if (extra) Object.assign(s, extra);
    const env = String(process.env.WA_BLOCK || '').toLowerCase().split(',').map(function (x) { return x.trim(); }).filter(Boolean);
    for (const e of BLOCKED) {
      if (e.service && env.indexOf(e.service.toLowerCase()) >= 0) return 'env ' + e.service;
      if (e.service && s.service === e.service) return 'service ' + e.service;
      if (e.instance && s.host.indexOf(e.instance) === 0) return 'instance ' + e.instance;
      if (e.env && s.ci === 'true' && String(process.env[e.override] || '') !== '1') return 'ci ' + s.host;
    }
    if (s.host && env.indexOf(s.host.toLowerCase()) >= 0) return 'env host ' + s.host;
    return null;
}

module.exports = { BLOCKED: BLOCKED, hit: hit, mark: mark, self: self, peerHit: peerHit };
