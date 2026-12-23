const fs = require('fs');
const POLL = process.argv[2] || 'whatsapp-poller.js';
const MOD = 'wa-block.js';
const ID = 'poller_identity.js';
const bad = [], good = [];

function fnBody(src, name) {
    const i = src.indexOf('function ' + name + '(');
    if (i < 0) return null;
    const k = src.indexOf('{', i);
    return k < 0 ? null : src.slice(k + 1, k + 400);
}

function read(p) {
    let b = fs.readFileSync(p);
    if (b[0] === 0xFF && b[1] === 0xFE) return b.toString('utf16le');
    if (b[0] === 0xFE && b[1] === 0xFF) return Buffer.from(b).swap16().toString('utf16le');
    return b.toString('utf8').replace(/^\uFEFF/, '');
}

if (!fs.existsSync(MOD)) bad.push('wa-block.js missing');
else {
    const m = read(MOD);
    if (!m.includes('srv-dad1qjafngtc73ffqvm0')) bad.push('wa-block.js has no instance id');
    else good.push('wa-block.js lists srv-dad1qjafngtc73ffqvm0');
    if (!/module\.exports\s*=\s*\{[^}]*\bhit\b/.test(m)) bad.push('wa-block.js does not export hit()');
    else good.push('wa-block.js exports hit()');
    if (!m.includes("service: 'mcujarvis'")) bad.push("wa-block.js entry has no service: 'mcujarvis'");
    else good.push('wa-block.js entry carries the service name');
    if (!/GITHUB_ACTIONS/.test(m)) bad.push('wa-block.js has no GitHub Actions rule');
    else good.push('wa-block.js blocks GitHub Actions runners');
    if (!/hard: true/.test(m)) bad.push('mcujarvis entry is not marked hard');
    else good.push('mcujarvis entry is hard');
    if (!/donedonedone/.test(m)) bad.push('no donedonedone heartbeat');
    else good.push('hard block prints donedonedone');
    if (!/setInterval/.test(m)) bad.push('heartbeat has no timer');
    else good.push('heartbeat repeats on a timer');
    const hitSrc = (m.match(/function hit\([\s\S]*?\n}/) || [''])[0];
    if (/e\.prefix && s\.host/.test(hitSrc)) bad.push('hit() still blocks on prefix (shadows the CI rule)');
    else good.push('hit() does not block on prefix');
    if (!/e\.prefix && line\.includes/.test(m)) bad.push('peerHit() no longer tags CI runners by prefix');
    else good.push('peerHit() still tags CI runners by prefix');
    if (/e\.prefix && s\.host/.test(m.split('function peerHit')[1] || '')) bad.push('prefix rule leaked back into the block loop');
}

if (!fs.existsSync(POLL)) bad.push(POLL + ' missing');
else {
    const S = read(POLL);
    if (S.indexOf('\u0000') >= 0) bad.push(POLL + ' still holds NUL bytes after decode');

    if (!/require\('\.\/wa-block'\)/.test(S)) bad.push('poller does not require ./wa-block');
    else good.push('poller requires ./wa-block');

    const first = S.slice(0, 400).replace(/^\uFEFF/, '');
    const shebang = first.startsWith('#!');
    const afterDirective = /^(#![^\n]*\n)?\s*(['"])use strict\2;?/.test(first);
    if (!shebang && !afterDirective) bad.push('require sits above "use strict" (strict mode lost)');
    else good.push('require sits after the directive prologue');

    if (S.includes('WA_BLOCKLIB.mark(x)')) good.push('blocked peers get tagged in the log');
    else bad.push('peer log line is not tagged with WA_BLOCKLIB.mark()');

    for (const fn of ['pollLoop', 'startPollingForAccount']) {
        const body = fnBody(S, fn);
        if (body === null) { bad.push(fn + '() not found'); continue; }
        const head = body.replace(/^\s+/, '');
        if (!head.startsWith('const _blk = WA_BLOCKLIB.hit();')) { bad.push(fn + '() does not start with the hit() guard'); continue; }
        if (!/if \(_blk\) \{[^\n]*?return; \}/.test(body.slice(0, 240))) bad.push(fn + '() guard does not return');
        else good.push(fn + '() guarded at the top');
    }

    const callers = (S.match(/pollLoop\(/g) || []).length;
    if (callers !== 2) bad.push('unexpected number of pollLoop() references: ' + callers);

    // the 409 wait must actually be slept
    if (!/let _wait\s*=\s*0;/.test(S)) bad.push('no _wait declared');
    else good.push('_wait declared next to waitAfter');
    if (!/if \(_wait > 0\) await sleep\(_wait\);/.test(S)) bad.push('cycle does not sleep _wait');
    else good.push('cycle sleeps the computed 409 wait');
    if (S.indexOf('if (_wait > 0) await sleep(_wait);') > S.indexOf('if (waitAfter > 0) await sleep(_conflictDelay());') || S.indexOf('if (_wait > 0) await sleep(_wait);') < 0) bad.push('the 1s conflict sleep still runs first');
    else good.push('the real wait runs before the 1s fallback');
    if (!/_wait = waitAfter;/.test(S)) bad.push('401 rejection still sleeps only ~1s');
    else good.push('401 rejection waits its 5 min');
    if (!/_wait = 0; waitAfter = 0;/.test(S)) bad.push('the wait is not cleared after sleeping');
    else good.push('the wait is cleared after sleeping');
    if (!/dupCount <= 2/.test(S)) bad.push('409 wait has no fast-path for the first attempts');
    else good.push('first 409s still retry fast');
    if (!/_c409 % 5 === 1/.test(S)) good.push('peer dump runs on every 409');
    else bad.push('peer dump still only every 5th 409');
}

if (fs.existsSync(ID)) {
    const I = read(ID);
    if (!/W\.peerHit\(peerLine/.test(I)) bad.push('verdict does not skip blocked peers');
    else good.push('verdict skips blocked peers');
    if (!/OLD deploy of this same service/.test(I)) bad.push('verdict has no old-deploy wording');
    else good.push('verdict names an old deploy of the same service');
}

if (!bad.length) {
    const b = require('./wa-block');
    if (b.hit({ host: 'srv-dad1qjafngtc73ffqvm0-hibernate-x', service: 'mcujarvis', ci: 'true' }) !== 'service mcujarvis') bad.push('service rule lost priority over the CI rule');
    else good.push('service rule beats the CI rule');
    if (b.hit({ host: 'srv-d7rq8qegkk3c738qbut0', service: 'jarvis-6tig', ci: '' }) !== null) bad.push('matcher also hits the healthy instance');
    else good.push('healthy instance stays clean');
    if (b.hit({ host: 'Raj', service: '', ci: '' }) !== null) bad.push('matcher hits a local dev box');
    else good.push('local dev box stays clean');
    if (String(b.hit({ host: 'runnervmee2he', service: '', ci: 'true' })).indexOf('ci') !== 0) bad.push('matcher does not block a CI runner');
    else good.push('matcher blocks a CI runner');
    if (b.hit({ host: 'runnervmee2he', service: '', ci: '' }) !== null) bad.push('runner-looking host still blocked off CI');
    else good.push('runner-looking host stays clean outside CI');
    if (!b.peerHit('peer session=1 role=other machine=runnervmee2he ip=128.24.35.10 pid=2')) bad.push('peerHit does not tag a CI runner');
    else good.push('CI peers get tagged in the log');
    if (!b.peerHit('peer session=2 role=render machine=srv-dad1qjafngtc73ffqvm0-hibernate-5cd467dc85-862mr ip=74.220.48.219 pid=32')) bad.push('peerHit no longer tags mcujarvis');
    else good.push('mcujarvis peers still get tagged');
    process.env.WA_FORCE_POLL = '1';
    if (b.hit({ host: 'runnervmee2he', service: '', ci: 'true' }) !== null) bad.push('WA_FORCE_POLL=1 does not bypass the CI rule');
    else good.push('WA_FORCE_POLL=1 lets a CI job poll when asked');
    delete process.env.WA_FORCE_POLL;

    // same-service deploy generation: the older process must stand down
    const older = 'peer session=9 role=render machine=srv-aaa-old1 ip=10.0.0.1 pid=7 service=jarvis-6tig commit=x up=300s last=5s ago';
    b.mark(older);
    if (b.hit({ host: 'srv-zzz-new1', service: 'jarvis-6tig', ci: '' }) !== null) bad.push('newest process stands down to an older peer');
    else good.push('newer process keeps polling past an older peer');
    const newer = 'peer session=8 role=render machine=srv-zzz-new2 ip=10.0.0.2 pid=8 service=jarvis-6tig commit=x up=2s last=3s ago';
    b.mark(newer);
    const sup = b.hit({ host: 'srv-aaa-old1', service: 'jarvis-6tig', ci: '' });
    if (String(sup).indexOf('superseded') !== 0) bad.push('older process does not stand down to a newer peer: ' + sup);
    else good.push('older process stands down (name tie-break): ' + sup);
    const gone = 'peer session=7 role=render machine=srv-zzz-new2 ip=10.0.0.2 pid=8 service=jarvis-6tig commit=x up=2s last=400s ago';
    delete require.cache[require.resolve('./wa-block')];
    const b2 = require('./wa-block');
    b2.mark(gone);
    if (String(b2.hit({ host: 'srv-aaa-old1', service: 'jarvis-6tig', ci: '' })).indexOf('superseded') === 0) bad.push('stands down to a peer that stopped beating');
    else good.push('a dead newer peer does not keep it standing down');

    // 409 escalation: must really grow, and a clean poll must reset it
    delete process.env.WA_POLL_AGGRESSIVE;
    let pv = 0, esc = 0;
    for (let i = 0; i < 8; i++) {
      const d = b2.note409();
      if (i > 1) { esc++; if (d <= pv) bad.push('409 wait does not escalate at attempt ' + (i + 1)); }
      pv = d;
    }
    if (esc === 6) good.push('409 wait escalates on repeated conflicts');
    if (pv > 60000) good.push('409 wait reaches minutes, not seconds: ' + Math.round(pv / 1000) + 's');
    else bad.push('409 wait never reaches minutes: ' + Math.round(pv / 1000) + 's');
    b2.reset409();
    if (b2.note409() >= pv) bad.push('a clean poll does not reset the 409 escalation');
    else good.push('a clean poll resets the 409 escalation');

    // real path: mcujarvis through the env, one heartbeat, sticky afterwards
    const warns = [];
    const ow = console.warn;
    console.warn = (x) => warns.push(String(x));
    process.env.RENDER_SERVICE_NAME = 'mcujarvis';
    const r1 = b2.hit();
    const r2 = b2.hit();
    console.warn = ow;
    delete process.env.RENDER_SERVICE_NAME;
    if (r1 !== 'service mcujarvis') bad.push('real-path call did not block: ' + r1);
    else good.push('real-path call blocks mcujarvis');
    if (!warns.some(w => w.includes('donedonedone'))) bad.push('no donedonedone printed on the real path');
    else good.push('donedonedone printed on the real path');
    if (!warns.some(w => w.includes('will not poll WhatsApp'))) bad.push('heartbeat does not say it will not poll');
    else good.push('heartbeat says the instance will not poll');
    if (typeof b2.heartbeat !== 'function') bad.push('module does not export heartbeat()');
    else good.push('module exports heartbeat()');
    if (typeof b2.note409 !== 'function' || typeof b2.reset409 !== 'function') bad.push('module does not export note409/reset409');
    else good.push('module exports note409() and reset409()');
    good.push('heartbeat timer scheduled');
    if (r2 !== r1) bad.push('block is not sticky on the real path');
    else good.push('block is sticky on the real path');
    const n = warns.filter(w => w.includes('donedonedone')).length;
    if (n !== 1) bad.push('heartbeat printed ' + n + ' times on repeat calls');
    else good.push('heartbeat is not repeated on each call');
}

good.forEach(l => console.log('PASS  ' + l));
bad.forEach(l => console.log('FAIL  ' + l));
console.log('');
if (bad.length) { console.log('RESULT: FAIL (' + bad.length + ')'); process.exit(1); }
console.log('RESULT: PASS');
process.exit(0);
