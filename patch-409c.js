const fs=require('fs');
const f='whatsapp-poller.js';
let s=fs.readFileSync(f,'utf8');
const apply=process.argv.includes('--apply');
const log=[];

if(/function _conflictDelay\s*\(/.test(s)){ log.push('have  _conflictDelay already defined'); }
else {
  const a=s.match(/^const POLLER_ID[^\n]*$/m);
  if(!a) log.push('MISS  const POLLER_ID line');
  else {
    s=s.replace(/^const POLLER_ID[^\n]*$/m, a[0]+'\n'+[
      'let _c409 = 0, _last409 = 0;',
      'function _conflictDelay() {',
      '  const now = Date.now();',
      '  if (now - _last409 > 60000) _c409 = 0;',
      '  _last409 = now; _c409++;',
      '  const ladder = [1200, 1500, 2000, 2500, 3000, 4000, 6000, 10000, 20000, 45000];',
      '  return ladder[Math.min(_c409 - 1, ladder.length - 1)] + Math.floor(Math.random() * 700);',
      '}'].join('\n'));
    log.push('ok    added _conflictDelay after POLLER_ID');
  }
}

if(/const BOOT_DELAY_MS\s*=\s*8_000;/.test(s)) log.push('have  boot delay already 8s');
else if(/const BOOT_DELAY_MS\s*=\s*35_000;/.test(s)){ s=s.replace(/const BOOT_DELAY_MS\s*=\s*35_000;/,'const BOOT_DELAY_MS    = 8_000;'); log.push('ok    boot delay 35s -> 8s'); }
else log.push('MISS  BOOT_DELAY_MS line');

const L=s.split('\n');
let hits=0; const miss=[];
for(const anchor of ['Mid-run 409','Session held by old process']){
  let li=-1;
  for(let i=0;i<L.length;i++) if(L[i].includes(anchor)){ li=i; break; }
  if(li<0){ miss.push('anchor missing: '+anchor); continue; }
  let done=false;
  for(let j=li;j<Math.min(li+60,L.length);j++){
    if(L[j].includes('_conflictDelay')){ log.push('have  '+anchor+' already patched, line '+(j+1)); hits++; done=true; break; }
    const m=L[j].match(/await\s+sleep\([^)]*\)/);
    if(m){ L[j]=L[j].replace(m[0],'await sleep(_conflictDelay())'); log.push('ok    '+anchor+' -> line '+(j+1)); hits++; done=true; break; }
  }
  if(!done) miss.push('no await sleep within 60 lines of '+anchor+' (line '+(li+1)+')');
}
log.forEach(function(l){console.log(l);});
miss.forEach(function(m){console.log('MISS  '+m);});
console.log('replaced: '+hits);
if(miss.length || hits<2){
  console.log('\n--- context (numbered) ---');
  const show=function(a,b){ for(let i=a;i<=Math.min(b,L.length-1);i++) console.log(String(i+1).padStart(4)+'| '+L[i]); };
  show(560,600); console.log('   ...'); show(685,760);
  console.log('\nnothing written');
  process.exit(0);
}
if(!apply){ console.log('\ndry - nothing written'); process.exit(0); }
fs.writeFileSync(f,L.join('\n'),'utf8');
console.log('\nwritten');
