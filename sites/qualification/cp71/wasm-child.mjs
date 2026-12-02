// Local trusted subprocess; no network endpoint. The inherited generation lock
// survives supervisor death. Inner candidate D1 is disposable per subprocess.
import {DatabaseSync} from 'node:sqlite';
import {readFileSync,appendFileSync,fstatSync} from 'node:fs';
import {default as worker} from './candidate-local.mjs';
import {createInterface} from 'node:readline';
const [fd, log, mode='normal']=process.argv.slice(2);
if(fd!=='batch')fstatSync(Number(fd));
function event(phase){if(log!=='-')appendFileSync(log,JSON.stringify({phase,pid:process.pid,at:Date.now()})+'\n')}
let entries=0,started=0,completed=0;
globalThis.cp71Enter=()=>{entries++;event('wasm_enter');if(mode==='hold')Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,120000);started++;event('wasm_call_begin')};globalThis.cp71Leave=()=>{completed++;event('wasm_leave')};
const db=new DatabaseSync(':memory:');
for(const name of ['0000_admission','0001_reservation_fence'])db.exec(readFileSync(new URL('./baseline/source/sites/drizzle/'+name+'.sql',import.meta.url),'utf8').replaceAll('--> statement-breakpoint',''));
function prepare(q,a=[]){return{bind(...b){return prepare(q,b)},execute(){const s=db.prepare(q);const bindings=/\?\d/.test(q)?[Object.fromEntries(a.map((x,i)=>[String(i+1),x]))]:a;if(/^SELECT/i.test(q))return {success:true,results:s.all(...bindings),meta:{changes:0}};return{success:true,results:[],meta:{changes:Number(s.run(...bindings).changes)}}},async run(){return this.execute()}}}
const env={DB:{prepare,async batch(s){db.exec('BEGIN IMMEDIATE');try{let r=s.map(x=>x.execute());db.exec('COMMIT');return r}catch(e){db.exec('ROLLBACK');throw e}}}};
// Preserve stdout as JSONL transport; runtime logging goes to stderr.
console.info=(...args)=>console.error(...args);
async function call(raw){entries=started=completed=0;const r=await worker.fetch(new Request('https://synthetic.invalid/mcp',{method:'POST',headers:{'content-type':'application/json','oai-authenticated-user-id':'local-cp71-fixture'},body:raw}),env);return{status:r.status,wire:await r.text(),entries,started,completed}}
if(fd==='batch'){
 for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  // Separate qualification invocations; do not evade production rate limiting.
  // Reset only the disposable local admission ledger after each completed call.
  let r=await call(line);console.log(JSON.stringify(r));db.exec('DELETE FROM lab_admission WHERE active=0');
 }
}else {const raw=readFileSync(0,'utf8');const r=await call(raw);event('response');console.log(JSON.stringify(r));}
db.close();
