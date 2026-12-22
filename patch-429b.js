const fs=require('fs');
const f='whatsapp-poller.js';
let S=fs.readFileSync(f,'utf8');
const apply=process.argv.includes('--apply');
const log=[], miss=[];

const rl=['let _c429 = 0, _last429 = 0;','function _rateLimitDelay() {','  const now = Date.now();','  if (now - _last429 > 120000) _c429 = 0;','  _last429 = now; _c429++;','  const l = [2000, 3000, 5000, 8000, 12000, 30000];','  return l[Math.min(_c429 - 1, l.length - 1)];','}'].join('\n');
if(/function _rateLimitDelay/.test(S)) log.push('have  429 ladder');
else if(!S.includes('let _c409 = 0, _last409 = 0;')) miss.push('_c409 decl line missing');
else { S=S.replace('let _c409 = 0, _last409 = 0;', rl+'\nlet _c409 = 0, _last409 = 0;'); log.push('ok    added 429 ladder'); }

if(/const BOOT_DELAY_MS\s*=\s*3_000;/.test(S)) log.push('have  boot 3s');
else if(/const BOOT_DELAY_MS\s*=\s*8_000;/.test(S)){ S=S.replace(/const BOOT_DELAY_MS\s*=\s*8_000;/,'const BOOT_DELAY_MS    = 3_000;'); log.push('ok    boot 8s -> 3s'); }
else miss.push('BOOT_DELAY_MS not 8_000');

if(S.includes('waitAfter  = -1;')) log.push('have  429 sentinel');
else if(S.includes('waitAfter  = 60_000;')){ S=S.replace('waitAfter  = 60_000;','waitAfter  = -1;'); log.push('ok    429 branch -> sentinel -1'); }
else miss.push('waitAfter  = 60_000; not found');

if(S.includes('rate limited, throttled.')) log.push('have  log text');
else if(S.includes('rate limited, waiting 60s.')){ S=S.replace('rate limited, waiting 60s.','rate limited, throttled.'); log.push('ok    log text'); }
else log.push('note  log text unchanged');

const oldS='if (waitAfter > 0) await sleep(_conflictDelay());';
if(S.includes('await sleep(_rateLimitDelay())')) log.push('have  dispatch');
else if(S.includes(oldS)){ S=S.replace(oldS, oldS+'\n    else if (waitAfter === -1) await sleep(_rateLimitDelay());'); log.push('ok    dispatch 429 to its own ladder'); }
else miss.push('sleep dispatch line not found');

log.forEach(l=>console.log(l));
miss.forEach(m=>console.log('MISS  '+m));
if(miss.length){ console.log('\nnothing written'); process.exit(0); }
if(!apply){ console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(f,S,'utf8');
console.log('\nwritten');
