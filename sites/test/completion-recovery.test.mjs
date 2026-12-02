import assert from 'node:assert/strict';
import test from 'node:test';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {createWorker} from '../worker/handler.js';
import {acquire, reserve, activate, release, reservation} from '../worker/admission.js';

// Real local SQLite transactions; transport failures are deterministic, not hosted D1.
function fixture(t) {
  const sql = new DatabaseSync(':memory:');
  t.after(() => sql.close());
  let now = Math.floor(Date.now()/1000);
  sql.function('unixepoch', () => now);
  for (const migration of ['0000_admission','0001_reservation_fence']) {
    sql.exec(readFileSync(new URL('../drizzle/'+migration+'.sql', import.meta.url), 'utf8').replaceAll('--> statement-breakpoint',''));
  }
  function prepare(query, args=[]) {
    return {bind(...values){return prepare(query, values);}, execute(){
      const stmt=sql.prepare(query);
      const bindings=/\?\d/.test(query) ? [Object.fromEntries(args.map((a,i)=>[String(i+1),a]))] : args;
      if (/^SELECT/i.test(query)) return {success:true, results:stmt.all(...bindings),meta:{changes:0}};
      return {success:true,results:[],meta:{changes:Number(stmt.run(...bindings).changes)}};
    }, async run(){return this.execute();}};
  }
  const db={prepare,async batch(stmts){sql.exec('BEGIN IMMEDIATE');try {const results=stmts.map(s=>s.execute());sql.exec('COMMIT');return results;}catch(e){sql.exec('ROLLBACK');throw e;}}};
  const active=()=>sql.prepare('SELECT count(*) AS n FROM lab_admission WHERE active=1').get().n;
  return {db,sql,active,advance(seconds){now+=seconds;},item(lease){return {lease,until:now+30};}};
}
function releaseFault(db, failures, afterCommit=false) {
  let attempts=0;
  return {get attempts(){return attempts;},batch:db.batch,prepare(query){
    const stmt=db.prepare(query);
    if (!query.startsWith('UPDATE lab_admission SET active=0 WHERE')) return stmt;
    return {bind(...args){const bound=stmt.bind(...args);return {async run(){
      if (++attempts<=failures) {if(afterCommit) await bound.run();throw Error('injected release outage');}
      return bound.run();
    }}}};
  }};
}
function invoke(worker, db, ctx) {
  const request=new Request('https://synthetic.invalid/mcp',{method:'POST',headers:{'content-type':'application/json','oai-authenticated-user-id':'synthetic'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'math_calculate',arguments:{operation:'add',a:2,b:3}}})});
  return worker.fetch(request,{DB:db},ctx);
}
const workerWithCounter=()=>{let calls=0;return {worker:createWorker({call(){calls++;return '+{"result":5}';}}),count:()=>calls};};

for (const [name,failures,afterCommit,expected] of [
  ['normal completion',0,false,200],
  ['single precommit failure',1,false,200],
  ['single postcommit failure',1,true,200],
  ['outage longer than initial retry',2,false,200],
  ['two lost completion replies',2,true,200],
  ['recovery during final retry round',4,false,200],
  ['persistent release outage',Infinity,false,503],
  ['persistent lost replies after commit',Infinity,true,503],
]) test(name,async t=>{
  const {db,active}=fixture(t), fault=releaseFault(db,failures,afterCommit), {worker,count}=workerWithCounter();
  const pending=[];const response=await invoke(worker,fault,{waitUntil(p){pending.push(p);}});
  await Promise.all(pending);
  assert.equal(response.status,expected); assert.equal(count(),1);
  assert.equal(active(),expected===503&&!afterCommit?1:0);
  assert.ok(fault.attempts<=6);
  if(expected===200) assert.equal((await response.json()).result.structuredContent.result,5);
});

test('no automatic TTL reclaim of RUNNING after long wall time',async t=>{
  const {db,active,advance,item}=fixture(t);
  for(let i=0;i<4;i++){const x=item('running-'+i);assert.equal((await reserve(db,x)).status,200);assert.equal((await activate(db,x)).status,200);}
  advance(86400); assert.equal((await reserve(db,item('fifth'))).status,429);assert.equal(active(),4);
});
test('expired reservation cannot activate',async t=>{
  const {db,item,advance,active}=fixture(t);const x=item('expired');assert.equal((await reserve(db,x)).status,200);advance(31);assert.equal((await activate(db,x)).status,429);assert.equal(active(),0);
});
test('concurrent activation only one fence wins',async t=>{
  const {db,item,active}=fixture(t);const x=item('race');await reserve(db,x);const results=await Promise.all([activate(db,x),activate(db,x)]);assert.deepEqual(results.map(r=>r.status).sort(),[200,429]);assert.equal(active(),1);await results.find(r=>r.status===200).release();assert.equal(active(),0);
});
test('wrong fence cannot release and real release is idempotent',async t=>{
  const {db,item,active}=fixture(t);const x=item('fence');await reserve(db,x);const slot=await activate(db,x);assert.equal(await release(db,x.lease,'wrong'),false);assert.equal(active(),1);assert.equal(await slot.release(),true);assert.equal(await slot.release(),true);assert.equal(active(),0);
});
test('shared database caps admission across callers',async t=>{
  const {db,active}=fixture(t);const slots=await Promise.all(Array.from({length:8},(_,i)=>acquire(db,'shared-'+i)));assert.equal(slots.filter(s=>s.status===200).length,4);assert.equal(active(),4);for(const s of slots)if(s.status===200)await s.release();assert.equal(active(),0);
});
test('missing D1 never enters compute',async()=>{const {worker,count}=workerWithCounter();assert.equal((await invoke(worker,undefined)).status,503);assert.equal(count(),0);});
test('rate limit remains 160 within window',async t=>{
  const {db,active,advance,item}=fixture(t);for(let i=0;i<160;i++){const s=await acquire(db,'rate-'+i);assert.equal(s.status,200);assert.equal(await s.release(),true);}assert.equal((await acquire(db,'rate-over')).status,429);assert.equal(active(),0);advance(61);const x=item('rate-new');assert.equal((await reserve(db,x)).status,200);const s=await activate(db,x);assert.equal(s.status,200);assert.equal(await s.release(),true);
});
