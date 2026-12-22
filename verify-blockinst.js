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
    if (b.hit({ host: 'srv-dad1qjafngtc73ffqvm0-hibernate-x', service: 'mcujarvis' }) !== 'service mcujarvis') bad.push('matcher does not return "service mcujarvis"');
    else good.push('matcher correct: blocked instance hit, own instance clean');
    if (b.hit({ host: 'srv-d7rq8qegkk3c738qbut0', service: 'jarvis-6tig' }) !== null) bad.push('matcher also hits the healthy instance');
    if (b.hit({ host: 'Raj', service: '' }) !== null) bad.push('matcher hits a local dev box');
}

good.forEach(l => console.log('PASS  ' + l));
bad.forEach(l => console.log('FAIL  ' + l));
console.log('');
if (bad.length) { console.log('RESULT: FAIL (' + bad.length + ')'); process.exit(1); }
console.log('RESULT: PASS');
process.exit(0);
