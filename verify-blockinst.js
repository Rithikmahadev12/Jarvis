const fs = require('fs');
const POLL = process.argv[2] || 'whatsapp-poller.js';
const MOD = 'wa-block.js';
const bad = [], good = [];

function fnBody(src, name) {
    const i = src.indexOf('function ' + name + '(');
    if (i < 0) return null;
    const k = src.indexOf('{', i);
    return k < 0 ? null : src.slice(k + 1, k + 400);
}

if (!fs.existsSync(MOD)) bad.push('wa-block.js missing');
else {
    const m = fs.readFileSync(MOD, 'utf8');
    if (!m.includes('srv-dad1qjafngtc73ffqvm0')) bad.push('wa-block.js has no instance id');
    else good.push('wa-block.js lists srv-dad1qjafngtc73ffqvm0');
    if (!/module\.exports\s*=\s*\{[^}]*\bhit\b/.test(m)) bad.push('wa-block.js does not export hit()');
    else good.push('wa-block.js exports hit()');
    if (!m.includes("service: 'mcujarvis'")) bad.push("wa-block.js entry has no service: 'mcujarvis'");
    else good.push('wa-block.js entry carries the service name');
    if (!/GITHUB_ACTIONS/.test(m)) bad.push('wa-block.js has no GitHub Actions rule');
    else good.push('wa-block.js blocks GitHub Actions runners');
    const hitSrc = (m.match(/function hit\([\s\S]*?\n}/) || [''])[0];
    if (/e\.prefix && s\.host/.test(hitSrc)) bad.push('hit() still blocks on prefix (shadows the CI rule)');
    else good.push('hit() does not block on prefix');
    if (!/e\.prefix && line\.includes/.test(m)) bad.push('peerHit() no longer tags CI runners by prefix');
    else good.push('peerHit() still tags CI runners by prefix');
}

if (!fs.existsSync(POLL)) bad.push(POLL + ' missing');
else {
    let S = fs.readFileSync(POLL);
    if (S[0] === 0xFF && S[1] === 0xFE) S = S.toString('utf16le');
    else if (S[0] === 0xFE && S[1] === 0xFF) S = Buffer.from(S).swap16().toString('utf16le');
    else S = S.toString('utf8').replace(/^\uFEFF/, '');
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
}

good.forEach(l => console.log('PASS  ' + l));
bad.forEach(l => console.log('FAIL  ' + l));
console.log('');
if (bad.length) { console.log('RESULT: FAIL (' + bad.length + ')'); process.exit(1); }
console.log('RESULT: PASS');
process.exit(0);
