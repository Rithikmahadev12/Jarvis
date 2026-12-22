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
    }
];

function self() {
    return { host: String(os.hostname() || ''), service: String(process.env.RENDER_SERVICE_NAME || '') };
}

function peerHit(line) {
    for (const e of BLOCKED) {
      if (e.instance && line.includes('machine=' + e.instance)) return e;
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
    }
    if (s.host && env.indexOf(s.host.toLowerCase()) >= 0) return 'env host ' + s.host;
    return null;
}

module.exports = { BLOCKED: BLOCKED, hit: hit, mark: mark, self: self, peerHit: peerHit };
