import assert from 'node:assert/strict';
import test from 'node:test';
import { createWorker } from '../worker/handler.js';

const protocol='2026-07-28';
const vkey='io.modelcontextprotocol/protocolVersion';
const ckey='io.modelcontextprotocol/clientCapabilities';
const skey='io.modelcontextprotocol/serverInfo';
const endpoint='https://synthetic.invalid/mcp';
const headers={'content-type':'application/json','oai-authenticated-user-id':'synthetic'};
function make(method='tools/list', params={}, opts={}) {
  const version=opts.version??protocol;
  const msg={jsonrpc:'2.0',id:7,method,params:{...params,_meta:{[vkey]:version,[ckey]:{}}}};
  if(opts.edit)opts.edit(msg);
  const h={...headers,'mcp-protocol-version':version,'mcp-method':method};
  if(method==='tools/call')h['mcp-name']=params.name;
  Object.assign(h,opts.headers);
  for(const key of opts.omit??[])delete h[key];
  return new Request(endpoint,{method:'POST',headers:h,body:JSON.stringify(msg)});
}
function db() {return {prepare(){return {bind(){return this},async run(){return {success:true,meta:{changes:1}}}}},async batch(stmts){return stmts.map(()=>({success:true,meta:{changes:1},results:[]}));}}}
const worker=createWorker({call(){return '+{"result":9007199254740993,"exact_integer":"9007199254740993"}'}});
async function check(req,status,code) {const r=await worker.fetch(req,{DB:db()});assert.equal(r.status,status);const b=await r.json();if(code!==undefined)assert.equal(b.error.code,code);else {assert.equal(b.result.resultType,'complete');assert.equal(b.result._meta[skey].name,'Execution Guard Lab');}return b;}
test('method mismatch rejected before admission',async()=>{await check(make('tools/list',{}, {headers:{'mcp-method':'tools/call'}}),400,-32020)});
test('case-sensitive method value',async()=>{await check(make('tools/list',{}, {headers:{'mcp-method':'TOOLS/LIST'}}),400,-32020)});
test('unknown method HTTP 404',async()=>{await check(make('not-supported'),404,-32601)});
test('discover complete metadata and compatible serverInfo',async()=>{const b=await check(make('server/discover'),200);assert.deepEqual(b.result.supportedVersions,[protocol]);assert.equal(b.result.serverInfo.version,'1.0.4')});
test('catalog complete and stable',async()=>{const b=await check(make(),200);assert.equal(b.result.tools.length,26);assert.equal(new Set(b.result.tools.map(x=>x.name)).size,26)});
test('version header mismatch',async()=>{await check(make('tools/list',{}, {headers:{'mcp-protocol-version':'2025-11-25'}}),400,-32020)});
test('unsupported version lists supported versions',async()=>{const b=await check(make('tools/list',{}, {version:'2025-11-25'}),400,-32022);assert.deepEqual(b.error.data.supported,[protocol]);assert.equal(b.error.data.requested,'2025-11-25')});
for(const key of ['mcp-method','mcp-protocol-version'])test('missing '+key,async()=>{await check(make('tools/list',{}, {omit:[key]}),400,-32020)});
test('missing client capabilities',async()=>{await check(make('tools/list',{}, {edit:m=>delete m.params._meta[ckey]}),400,-32602)});
test('missing body protocol metadata',async()=>{await check(make('tools/list',{}, {edit:m=>delete m.params._meta}),400,-32602)});
for(const [title,options] of [['wrong name',{headers:{'mcp-name':'lab_sha256'}}],['missing name',{omit:['mcp-name']}],['invalid base64',{headers:{'mcp-name':'=?base64?%%%%?='}}],['encoded wrong name',{headers:{'mcp-name':'=?base64?bGFiX3NoYTI1Ng==?='}}]])test(title,async()=>{await check(make('tools/call',{name:'lab_health',arguments:{}},options),400,-32020)});
test('valid encoded name',async()=>{const b=await check(make('tools/call',{name:'lab_health',arguments:{}},{headers:{'mcp-name':'=?base64?bGFiX2hlYWx0aA==?='}}),200);assert.equal(b.result.structuredContent.status,'ok')});
test('tool errors complete without structured content',async()=>{const b=await check(make('tools/call',{name:'lab_health',arguments:{extra:1}}),200);assert.equal(b.result.isError,true);assert.equal(b.result.structuredContent,undefined)});
test('compute preserves raw exact lexemes and result metadata',async()=>{const r=await worker.fetch(make('tools/call',{name:'math_calculate',arguments:{}}),{DB:db()});const text=await r.text();assert.match(text,/"result":9007199254740993/);const b=JSON.parse(text);assert.equal(b.result.resultType,'complete');assert.equal(b.result._meta[skey].version,'1.0.4');assert.equal(b.result.structuredContent.exact_integer,'9007199254740993')});
test('invalid Origin rejected',async()=>{const r=await worker.fetch(make('tools/list',{}, {headers:{origin:'https://evil.invalid'}}));assert.equal(r.status,403)});
test('same origin and known ChatGPT origin allowed',async()=>{for(const origin of ['https://synthetic.invalid','https://chatgpt.com'])await check(make('tools/list',{}, {headers:{origin}}),200)});
test('legacy gateway headerless envelope preserved',async()=>{const r=await worker.fetch(new Request(endpoint,{method:'POST',headers,body:JSON.stringify({jsonrpc:'2.0',id:7,method:'tools/call',params:{name:'lab_health',arguments:{}}})}),{DB:db()});assert.equal(r.status,200);assert.equal((await r.json()).result.structuredContent.status,'ok')});
test('invalid params type rejected',async()=>{await check(make('tools/list',{}, {edit:m=>m.params=[]}),400,-32602)});
test('invalid envelope cannot masquerade as request',async()=>{await check(make('tools/list',{}, {edit:m=>m.result={}}),400,-32600)});
test('invalid id not echoed',async()=>{const b=await check(make('tools/list',{}, {edit:m=>m.id=null}),400,-32600);assert.equal(Object.hasOwn(b,'id'),false)});

test("discovery and list have non-sharing mandatory cache hints",async()=>{for(const method of ["server/discover","tools/list"]){const b=await check(make(method),200);assert.equal(b.result.ttlMs,0);assert.equal(b.result.cacheScope,"private")}});
