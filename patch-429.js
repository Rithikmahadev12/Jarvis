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

const L=S.split('\n');
let li=-1;
for(let i=0;i<L.length;i++) if(L[i].includes('rate limited')){ li=i; break; }
if(li<0) miss.push('no "rate limited" line');
else {
  let done=false;
  for(let j=li;j<Math.min(li+12,L.length);j++){
    if(L[j].includes('_rateLimitDelay')){ log.push('have  429 sleep already patched'); done=true; break; }
    const m=L[j].match(/await\s+sleep\([^)]*\)/);
    if(m){ L[j]=L[j].replace(m[0],'await sleep(_rateLimitDelay())'); if(L[li].includes('waiting 60s')) L[li]=L[li].replace('waiting 60s','throttled'); log.push('ok    429 sleep -> 429 ladder, line '+(j+1)); done=true; break; }
  }
  if(!done) miss.push('no await sleep within 12 lines of "rate limited" (line '+(li+1)+')');
}
log.forEach(l=>console.log(l));
miss.forEach(m=>console.log('MISS  '+m));
if(miss.length){
  const show=(a,b)=>{for(let i=a;i<=Math.min(b,L.length-1);i++) console.log(String(i+1).padStart(4)+'| '+L[i]);};
  console.log('\n--- 690..700 ---'); show(689,699);
  console.log('\n--- around 429 ---'); show(Math.max(0,li-3),li+14);
  console.log('\nnothing written'); process.exit(0);
}
if(!apply){ console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(f,L.join('\n'),'utf8');
console.log('\nwritten');
