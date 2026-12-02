import assert from 'node:assert/strict';
import test from 'node:test';
import { setup, endpoint, headers } from './runtime.mjs';
import { createServer } from 'node:http';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { mkdir, writeFile } from 'node:fs/promises';
const p='2026-07-28';
const meta={'io.modelcontextprotocol/protocolVersion':p,'io.modelcontextprotocol/clientCapabilities':{}};
const call=(name,args)=>({name,arguments:args});
function request(method,params={},extra={}){return {method:'POST',headers:{...headers,'mcp-protocol-version':p,'mcp-method':method,...(method==='tools/call'?{'mcp-name':params.name}:{}),...extra},body:JSON.stringify({jsonrpc:'2.0',id:1,method,params:{...params,_meta:meta}})}}
test('built workerd modern MCP routing, original WASM and independent SDK',async t=>{
 const {mf,db,sessions:[agent]}=await setup(['modern']);t.after(()=>mf.dispose());
 const send=(method,params,extra)=>agent.fetch(endpoint,request(method,params,extra));
 const rows=[];
 for(const [method,params,extra,status,code] of [
  ['tools/list',{}, {'mcp-method':'tools/call'},400,-32020],
  ['not-supported',{}, {},404,-32601],
  ['tools/call',call('lab_health',{}),{'mcp-name':'lab_sha256'},400,-32020],
  ['tools/list',{}, {origin:'https://evil.invalid'},403,-32600],
  ['tools/list',{}, {},200,null],
  ['server/discover',{}, {},200,null],
  ['tools/call',call('math_calculate',{operation:'add',a:2,b:3}),{},200,null],
  ['tools/call',call('math_calculate',{operation:'divide',a:2,b:0}),{},200,null],
 ]){const r=await send(method,params,extra);const wire=await r.text();assert.equal(r.status,status);let b;try{b=JSON.parse(wire)}catch{assert.equal(status,403);assert.match(wire,/Invalid Origin/i);rows.push({method,status,body:wire,scope:"workerd rejected before handler"});continue}if(code!==null)assert.equal(b.error.code,code);else assert.equal(b.result.resultType,'complete');if(params.name==='math_calculate'){if(params.arguments.operation==='add')assert.equal(b.result.structuredContent.result,5);else assert.equal(b.result.isError,true)}rows.push({method,status,body:b});}
 // Test adapter forwards actual SDK headers and body unchanged, except for the
 // synthetic owner identity that the real Sites gateway normally establishes.
 const observed=[];
 const server=createServer(async(req,res)=>{try{
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  const h=new Headers();for(const [k,v] of Object.entries(req.headers))if(typeof v==='string'&&!['host','connection','content-length','transfer-encoding'].includes(k))h.set(k,v);
  h.set('oai-authenticated-user-id','synthetic-sdk-fixture');
  const response=await agent.fetch(endpoint,{method:req.method,headers:h,...(req.method==='POST'?{body:Buffer.concat(chunks)}:{})});
  const bytes=Buffer.from(await response.arrayBuffer());let msg={};try{msg=JSON.parse(Buffer.concat(chunks).toString())}catch{}
  observed.push({method:msg.method,protocol:h.get('mcp-protocol-version'),mirrored_method:h.get('mcp-method'),mirrored_name:h.get('mcp-name'),status:response.status});
  res.writeHead(response.status,Object.fromEntries(response.headers));res.end(bytes);
 }catch{res.writeHead(500);res.end('fixture transport error')}});
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve)});
 try{
  const {stdout}=await promisify(execFile)(process.env.LAB_PYTHON??'python3',['-B','test/mcp-sdk-probe.py',`http://127.0.0.1:${server.address().port}/mcp`],{timeout:45000,maxBuffer:2**20});
  const report=JSON.parse(stdout);assert.equal(report.protocol,p);assert.equal(report.tools,26);assert.equal(report.status,'PASS');assert.ok(observed.some(x=>x.method==='server/discover'&&x.mirrored_method==='server/discover'&&x.protocol===p));assert.ok(observed.some(x=>x.method==='tools/call'&&x.mirrored_name==='lab_health'));
  await mkdir('.evidence',{recursive:true});await writeFile('.evidence/MCP-SDK-QUALIFICATION.json',JSON.stringify({scope:'official SDK via loopback proxy to tested workerd build; synthetic owner only',report,observed,rows},null,2));
 }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
 assert.equal(await db.prepare('SELECT count(*) n FROM lab_admission WHERE active=1').first('n'),0);
});
