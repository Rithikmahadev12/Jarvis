const fs=require('fs');
const f='whatsapp-poller.js';
let lines=fs.readFileSync(f,'utf8').split('\n');
const apply=process.argv.includes('--apply');
let hits=0, misses=[];
for (const anchor of ['Mid-run 409','Session held by old process']) {
  let li=-1;
  for (let i=0;i<lines.length;i++){ if(lines[i].includes(anchor)){ li=i; break; } }
  if (li<0){ misses.push('anchor not found: '+anchor); continue; }
  let done=false;
  for (let j=li;j<Math.min(li+20,lines.length);j++){
    const m=lines[j].match(/await\s+sleep\(\s*[^)]*\)/);
    if(m){ lines[j]=lines[j].replace(m[0],'await sleep(_conflictDelay())'); console.log('ok    '+anchor+' -> line '+(j+1)+': '+lines[j].trim()); hits++; done=true; break; }
  }
  if(!done) misses.push('no sleep within 20 lines of '+anchor+' (line '+(li+1)+')');
}
misses.forEach(m=>console.log('MISS  '+m));
console.log('replaced: '+hits);
if(!apply){ console.log('dry - nothing written'); process.exit(0); }
fs.writeFileSync(f, lines.join('\n'), 'utf8');
console.log('written');
