const fs=require('fs');
const f='whatsapp-poller.js';
let S=fs.readFileSync(f,'utf8');
const apply=process.argv.includes('--apply');
const log=[], miss=[];

const ret='return ladder[Math.min(_c409 - 1, ladder.length - 1)] + Math.floor(Math.random() * 700);';
if(/WA_POLL_AGGRESSIVE/.test(S)) log.push('have  aggressive lock');
else if(!S.includes(ret)) miss.push('_conflictDelay return line missing (run patch-409c --apply first)');
else {
  S=S.replace(ret, [
    "const aggro = /^(1|true|yes|on)$/i.test(String(process.env.WA_POLL_AGGRESSIVE || '').trim());",
    "const ms = aggro ? 700 + Math.floor(Math.random() * 800) : ladder[Math.min(_c409 - 1, ladder.length - 1)] + Math.floor(Math.random() * 700);",
    "console.log('[WA-POLLER] retry in ' + ms + 'ms' + (aggro ? ' (aggressive lock)' : ''));",
    "return ms;"
  ].join('\n'));
  log.push('ok    aggressive branch replaces the ladder peak');
}

const dump='ls.forEach(function (x) { console.warn(x); });';
if(S.includes('_c409 % 5')) log.push('have  peer dump throttle');
else if(!S.includes(dump)) miss.push('reportConflict dump line missing');
else { S=S.replace(dump, 'if (_c409 % 5 === 1) ls.forEach(function (x) { console.warn(x); });'); log.push('ok    throttle the peer dump'); }

log.forEach(l=>console.log(l));
miss.forEach(m=>console.log('MISS  '+m));
if(miss.length){
  console.log('\n--- 685..720 ---');
  const L=S.split('\n');
  for(let i=684;i<=719&&i<L.length;i++) console.log(String(i+1).padStart(4)+'| '+L[i]);
  console.log('\nnothing written'); process.exit(0);
}
if(!apply){ console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(f,S,'utf8');
console.log('\nwritten');
