import path from 'node:path';
import { pathToFileURL } from 'node:url';
const mod = await import(pathToFileURL(path.join(import.meta.dirname,'..','index.js')).href);
const tools = new Map();
mod.apply({tools:{register(d){tools.set(d.name,d);return ()=>{};}}, on(){return ()=>{};}});
const status=await tools.get('singer_status').execute({}, {});
console.log('STATUS', JSON.stringify(status).slice(0,600));
const t0=Date.now();
try{
 const r=await tools.get('singer_sing').execute({title:'风轻的小歌',lyrics:'今天风很轻\n海也很安静\n花生陪你唱\n唱到心里去',subtitle:'花生唱歌机 0.1 · 插件初试'}, {});
 console.log('SING OK in', ((Date.now()-t0)/1000).toFixed(1)+'s');
 console.log(JSON.stringify(r,null,1));
}catch(e){ console.log('SING FAILED', e.message); }
