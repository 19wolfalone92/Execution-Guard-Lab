import assert from 'node:assert/strict';
import test from 'node:test';
import { createWorker } from '../worker/handler.js';

const endpoint = 'https://synthetic.invalid/mcp';
function request(id=42, name='math_calculate', owner=true) {
  return new Request(endpoint, {method:'POST', headers:{'content-type':'application/json', ...(owner ? {'oai-authenticated-user-id':'synthetic'} : {})}, body:JSON.stringify({jsonrpc:'2.0',id,method:'tools/call',params:{name,arguments:{operation:'add',a:2,b:3}}})});
}
function dbWithAdmission(changes) {
  return {prepare(){return {bind(){return this;}}},async batch(stmts){return stmts.map(()=>({success:true,meta:{changes},results:[]}));}};
}
async function verify(response, status, id=42) {
  assert.equal(response.status,status);
  assert.equal(response.headers.get('retry-after'),'60');
  assert.equal(response.headers.get('cache-control'),'no-store');
  const body=await response.json();
  assert.equal(body.jsonrpc,'2.0');
  assert.equal(body.id,id);
  assert.equal(body.error.code,-32603);
  assert.equal(body.error.message,'Admission unavailable');
  assert.match(body.error.data.request_id,/^[0-9a-f-]{36}$/);
  assert.equal(body.result,undefined);
}
test('missing D1: transport 503, standard server error, no compute', async()=>{
  const worker=createWorker({call(){assert.fail('unexpected compute');}});
  await verify(await worker.fetch(request()),503);
});
test('rejected reservation: transport 429, standard server error, no compute',async()=>{
  const worker=createWorker({call(){assert.fail('unexpected compute');}});
  await verify(await worker.fetch(request('limited'),{DB:dbWithAdmission(0)}),429,'limited');
});
test('unavailable D1 transition: transport 503 and no compute',async()=>{
  const worker=createWorker({call(){assert.fail('unexpected compute');}});
  const db=dbWithAdmission(0);db.batch=async()=>{throw Error('offline');};
  await verify(await worker.fetch(request(),{DB:db}),503);
});
test('unconfirmed completion: 503, compute occurs once',async()=>{
  let calls=0;
  const worker=createWorker({call(){calls++;return '+{"result":5}';}});
  const db=dbWithAdmission(1);
  db.prepare=()=>({bind(){return this;},async run(){throw Error('offline');}});
  await verify(await worker.fetch(request(),{DB:db}),503);
  assert.equal(calls,1);
});
test('unrelated auth and invalid tool errors preserved',async()=>{
  const worker=createWorker({call(){assert.fail('unexpected compute');}});
  const auth=await worker.fetch(request(42,'math_calculate',false));
  assert.equal(auth.status,401);assert.equal((await auth.json()).error.code,-32001);
  const unknown=await worker.fetch(request(42,'missing'));
  assert.equal(unknown.status,200);assert.equal((await unknown.json()).error.code,-32602);
});
