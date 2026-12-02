import assert from 'node:assert/strict';
import test from 'node:test';
import { createWorker } from '../worker/handler.js';

const endpoint = 'https://synthetic.invalid/mcp';
const headers = {'content-type':'application/json','oai-authenticated-user-id':'synthetic'};
const db = {prepare(){return {bind(){return this},async run(){return {success:true,meta:{changes:1}}}}},async batch(stmts){return stmts.map(()=>({success:true,meta:{changes:1},results:[]}));}};
async function call(reply, name='math_calculate') {
  const worker = createWorker({call(){return reply;}});
  return worker.fetch(new Request(endpoint,{method:'POST',headers,body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name,arguments:{}}})}),{DB:db});
}
for (const n of [2n**31n,2n**32n,2n**53n-1n,2n**53n,2n**63n-1n,2n**63n,-(2n**63n),-(2n**63n)-1n,2n**64n,10n**24n,-(10n**24n),999999999999n**2n]) {
  test('integer wire '+n,async()=>{
    const exact = n.toString();
    const unsafe = n > 2n**53n-1n || n < -(2n**53n-1n);
    const raw = '+{"result":'+exact+(unsafe?',"exact_integer":"'+exact+'"':'')+'}';
    const response = await call(raw);
    assert.equal(response.status,200);
    const text=await response.text();
    const b=JSON.parse(text).result;
    assert.deepEqual(JSON.parse(b.content[0].text),b.structuredContent);
    assert.equal(b.structuredContent.result, Number(n));
    if (unsafe) assert.equal(b.structuredContent.exact_integer,exact);
    else assert.equal(b.structuredContent.exact_integer,undefined);
    const wide = n >= 2n**63n || n < -(2n**63n);
    assert.ok(text.includes('"result":'+exact+(wide?'e0,':',')));
    // Strict signed-64 decoder model: wide results must be floating tokens.
    const token=text.match(/"structuredContent":\{"result":([^,}]+)/)[1];
    if (!/[.eE]/.test(token)) assert.ok(BigInt(token)>=-(2n**63n)&&BigInt(token)<2n**63n);
  });
}
test('decimal result unchanged',async()=>{const r=await call('+{"result":0.125}');assert.equal((await r.json()).result.structuredContent.result,0.125);});
test('inconsistent exact integer fails closed',async()=>{const r=await call('+{"result":9223372036854775808,"exact_integer":"1"}');assert.equal((await r.json()).error.code,-32603);});
test('non-math response unchanged',async()=>{const r=await call('+{"sha256":"abc"}','text_sha256');assert.equal((await r.json()).result.structuredContent.sha256,'abc');});
