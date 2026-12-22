// Generated: explicit instance blocklist.
// Listed instances still register and beat, but never poll WhatsApp.
// hard:true entries stop the poller and print donedonedone on a timer.
const os = require('os');

const BLOCKED = [
    {
      instance: 'srv-dad1qjafngtc73ffqvm0',
      service: 'mcujarvis',
      ip: '74.220.48.219',
      sessions: ['cdcf04b4', '655840c1', 'e70776ab'],
      hard: true,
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
      note: 'GitHub Actions runner - random hostname per run, so the block is by env'
    }
];

const HARD = { on: null, timer: null };
const YIELD = { on: null, since: 0, buf: [], t: 0 };
const C409 = { n: 0, t: 0 };
const YIELD_CAP = 15 * 60_000;

function self() {
    return {
      host: String(os.hostname() || ''),
      service: String(process.env.RENDER_SERVICE_NAME || ''),
      ci: String(process.env.GITHUB_ACTIONS || ''),
      commit: String(process.env.RENDER_GIT_COMMIT || '')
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
    const now = Date.now();
    if (now - YIELD.t > 2000) YIELD.buf = [];
    YIELD.t = now;
    YIELD.buf.push(line);
    if (YIELD.buf.length > 80) YIELD.buf.shift();
    const e = peerHit(line);
    return e ? line + '   [BLOCKED ' + (e.instance || e.service) + ']' : line;
}

function heartbeat(why) {
    if (!why || HARD.on === why) return;
    HARD.on = why;
    console.warn('[WA-POLLER] donedonedone - ' + why + ' - this process will not poll WhatsApp. Nothing else to do here.');
    if (!HARD.timer) {
      HARD.timer = setInterval(function () { console.warn('[WA-POLLER] donedonedone'); }, 60000);
      if (HARD.timer.unref) HARD.timer.unref();
    }
}

function num(line, key) {
    const m = new RegExp('(?:^|\\s)' + key + '=(\\d+)s').exec(line);
    return m ? Number(m[1]) : null;
}

function peerMachine(line) {
    const m = /(?:^|\s)machine=(\S+)/.exec(line);
    return m ? m[1] : null;
}

// 409 backoff: fast for the first two tries, then doubling to a 15 min cap.
function note409() {
    const now = Date.now();
    if (now - C409.t > 20 * 60_000) C409.n = 0;
    C409.t = now;
    C409.n++;
    const aggr = /^(1|true|yes|on)$/i.test(String(process.env.WA_POLL_AGGRESSIVE || '').trim());
    if (aggr || C409.n <= 2) return 1500 + Math.floor(Math.random() * 900);
    return Math.min(5000 * Math.pow(2, C409.n - 2), 15 * 60_000) + Math.floor(Math.random() * 1500);
}

function reset409() { C409.n = 0; }

// A peer of this same service. Same commit means it can yield itself, so I keep the
// lock. A different commit means an older deploy that may not know how to stand
// down, so I wait it out - but never for more than YIELD_CAP.
function supersede(pure, s) {
    const now = Date.now();
    if (YIELD.on) {
      if (now - YIELD.since < YIELD_CAP) { if (!pure) return YIELD.on; }
      else { YIELD.on = null; YIELD.buf = []; }
    }
    if (!s.service) return null;
    const mine = Math.round(process.uptime());
    for (const line of YIELD.buf) {
      if (peerHit(line)) continue;
      if (!line.includes('service=' + s.service)) continue;
      const m = peerMachine(line);
      if (!m || m === s.host) continue;
      const up = num(line, 'up');
      const age = num(line, 'last');
      if (up === null || age === null || age > 120) continue;
      const pc = (/commit=(\S+)/.exec(line) || [])[1] || '';
      const d = up - mine;
      let why = null;
      if (d > 5) {
        if (pc && s.commit && pc !== s.commit) why = 'waiting for old deploy ' + pc.slice(0, 7) + ' (up=' + up + 's)';
        else continue;
      } else if (d < -5) why = 'superseded by ' + String(m).split('-').pop() + ' (up=' + up + 's, mine=' + mine + 's)';
      else if (String(s.host) < String(m)) why = 'superseded by ' + String(m).split('-').pop() + ' (name tie-break)';
      if (why) { YIELD.on = why; YIELD.since = now; return why; }
    }
    return null;
}

function hit(extra) {
    const pure = !!extra;
    if (HARD.on && !pure) return HARD.on;
    const s = self();
    if (extra) Object.assign(s, extra);
    const env = String(process.env.WA_BLOCK || '').toLowerCase().split(',').map(function (x) { return x.trim(); }).filter(Boolean);
    for (const e of BLOCKED) {
      if (e.service && env.indexOf(e.service.toLowerCase()) >= 0) return 'env ' + e.service;
      if (e.service && s.service === e.service) {
        if (e.hard) { if (!pure) heartbeat('service ' + e.service); return 'service ' + e.service; }
        return 'service ' + e.service;
      }
      if (e.instance && s.host.indexOf(e.instance) === 0) return 'instance ' + e.instance;
      if (e.env && s.ci === 'true' && String(process.env[e.override] || '') !== '1') return 'ci ' + s.host;
    }
    if (s.host && env.indexOf(s.host.toLowerCase()) >= 0) return 'env host ' + s.host;
    const sup = supersede(pure, s);
    if (sup) { if (!pure) heartbeat(sup); return sup; }
    return null;
}

module.exports = {
    BLOCKED: BLOCKED, hit: hit, mark: mark, self: self, peerHit: peerHit,
    heartbeat: heartbeat, note409: note409, reset409: reset409
};
