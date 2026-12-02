import json,subprocess,random,math,struct,statistics,time,uuid,sys
from pathlib import Path
from fractions import Fraction
from decimal import Decimal as D
from jsonschema import Draft202012Validator,FormatChecker
from numeric import parse,transform,encode_number,SAFE,ContractError
from supervisor import canonical,rpc_request
H=Path(__file__).parent
old=json.loads((H/'cp70-vectors.json').read_text())
schema=Draft202012Validator(json.loads((H/'numeric-schema.json').read_text()),format_checker=FormatChecker());rng=random.Random(71004)
vectors=[{'id':f'CP70-{i+1:02}','op':'multiply','a':x['a'],'b':x['b'],'expected':x['target']} for i,x in enumerate(old)]
def vector(id,op,a,b,expected=None,error=False,raw=None):vectors.append(dict(id=id,op=op,a=a,b=b,expected=expected,error=error,raw=raw))
vector('2^31-1','add',2147483646,1,str(2**31-1));vector('-2^63-1','multiply',-132871111,69408894039,None) # replace with valid factorization below
vectors[-1].update(a=-27*19*43*5419,b=77158673929,expected=str(-(2**63+1)))
vector('-10^24','multiply',-10**12,10**12,str(-10**24));vector('max-add','add',10**12,10**12,str(2*10**12));vector('min-sub','subtract',-10**12,10**12,str(-2*10**12));vector('fraction-1/3','divide',1,3);vector('fraction-add','add',0.1,0.2);vector('fraction-multiply-large','multiply',999999999999.5,999999999999.5);vector('negative-zero','multiply',-0.0,1.0);vector('min-subnormal','multiply',5e-324,1.0);vector('underflow','divide',5e-324,2);vector('overflow','divide',10**12,5e-324,error=True);vector('zero-divisor','divide',1,0,error=True);vector('outside-max','add',10**12+1,1,error=True);vector('NaN','add',0,1,error=True,raw='NaN');vector('Infinity','add',0,1,error=True,raw='1e9999')
for i in range(160):
 a=rng.randrange(-10**12,10**12+1);b=rng.randrange(-10**12,10**12+1);op=rng.choice(['add','subtract','multiply']);val={'add':a+b,'subtract':a-b,'multiply':a*b}[op];vector('property-int-%03d'%i,op,a,b,str(val))
for i in range(80):
 a=rng.uniform(-1e10,1e10);b=rng.uniform(1,1e10);op=rng.choice(['add','subtract','multiply','divide']);vector('property-float-%03d'%i,op,a,b)
# Run same compiled real WASM batch; no subprocess per scenario.
requests=[]
for x in vectors:
 raw=rpc_request(None,{'operation':x['op'],'a':x['a'],'b':x['b']},rpc=x['id'],contract='exact-v2')
 if x.get('raw'):raw=raw.replace('"a":0,','"a":'+x['raw']+',')
 requests.append(raw)
proc=subprocess.run(['node',str(H/'wasm-child.mjs'),'batch','-'],input='\n'.join(requests)+'\n',text=True,capture_output=True,check=True,timeout=60)
(H/'numeric-wasm.stderr').write_text(proc.stderr)
replies=[json.loads(line) for line in proc.stdout.splitlines()];assert len(replies)==len(vectors),(len(replies),len(vectors))
rows=[];wires=[];times=[]
for x,req,reply in zip(vectors,requests,replies):
 raw=reply['wire'];j=parse(raw);err='error' in j or j.get('result',{}).get('isError')
 if x.get('error'):
  assert err,(x,raw);rows.append({'id':x['id'],'status':'PASS','expected_error':True,'http_status':reply['status'],'raw':raw});continue
 assert not err,(x,raw)
 t=time.perf_counter_ns();out=transform(raw,parse(req));times.append((time.perf_counter_ns()-t)/1e6);sc=json.loads(out)['result']['structuredContent'];schema.validate(sc)
 if x.get('expected') is not None:
  assert sc['kind']=='integer' and int(sc['result'])==int(x['expected']),(x,sc)
  assert D(str(sc['result']))==D(x['expected']);assert Fraction(str(sc['result']))==Fraction(int(x['expected']))
 else:
  a,b=x['a'],x['b']; op=x['op'];f={'add':lambda:a+b,'subtract':lambda:a-b,'multiply':lambda:a*b,'divide':lambda:a/b}[op]();assert math.isfinite(f)
  if sc['kind']=='binary64':assert struct.pack('>d',float(sc['result']))==struct.pack('>d',float(f)),(x,sc,f)
  else:assert int(sc['result'])==f,(x,sc,f)
 wires.append(out);rows.append({'id':x['id'],'status':'PASS','raw':raw,'tagged':out,'kind':sc['kind'],'result':sc['result'],'expected':x.get('expected'),'request_id':sc['request_id'],'scope':'real archived WASM'})
# 2^53+1 is not reachable with bounded +,-,* integral operands; direct codec fixture.
# Direct synthetic boundary for exact transport only, independent of actual WASM domain.
for val in [2**53+1,-2**53-1]:
 sc=encode_number({'result':val,'exact_integer':str(val),'request_id':str(uuid.uuid4())},'multiply',True);schema.validate(sc)
 wire=canonical({'jsonrpc':'2.0','id':f'codec-{val}','result':{'resultType':'complete','_meta':{'io.modelcontextprotocol/serverInfo':{'name':'Execution Guard Lab local fixture','version':'1.0.4'}},'isError':False,'structuredContent':sc,'content':[{'type':'text','text':canonical(sc)}]}});wires.append(wire);rows.append({'id':f'codec-{val}','status':'PASS','tagged':wire,'kind':'integer','result':sc['result'],'expected':str(val),'scope':'synthetic codec fixture; not reachable with bounded integral multiply'})
# Simulated signed/unsigned parsers: all JSON integer tokens must fit BOTH signed and unsigned union range; new payload numbers <= 2^53-1.
def bounded(raw):
 def p(s):
  n=int(s)
  if n<-(2**63) or n>2**63-1:raise OverflowError(s)
  return n
 return json.loads(raw,parse_int=p)
normal=subprocess.run(['node',str(H/'normalize.mjs')],input='\n'.join(json.dumps(w) for w in wires)+'\n',text=True,capture_output=True,check=True,timeout=30)
norm=[json.loads(x) for x in normal.stdout.splitlines()];assert len(norm)==len(wires)
for row,n in zip([r for r in rows if 'tagged' in r],norm):
 j=bounded(n['wire']);sc=j['result']['structuredContent'];assert sc==json.loads(j['result']['content'][0]['text']);bounded(j['result']['content'][0]['text']);schema.validate(sc)
 assert sc==json.loads(row['tagged'])['result']['structuredContent']
 if sc['kind']=='integer':assert n['exact_next']==str(int(sc['result'])+1)
 row['normalized_5x']=True;row['bigint_next']=n['exact_next']
# Reproduce CP70 actual old wire normalization using exact saved original outputs.
oldw=[r['raw'] for r in rows if r['id'].startswith('CP70-')];p=subprocess.run(['node',str(H/'normalize.mjs')],input='\n'.join(json.dumps(w) for w in oldw)+'\n',text=True,capture_output=True,check=True)
legacy_risks=[]
for r,line in zip([r for r in rows if r['id'].startswith('CP70-')],p.stdout.splitlines()):
 n=json.loads(line);v=json.loads(n['wire']);
 # Match CP70 modeled union of signed negative/unsigned positive integer decoders.
 def union(s):
  n=int(s)
  if n<-(2**63) or n>2**64-1:raise OverflowError(s)
  return n
 try:json.loads(n['wire'],parse_int=union);json.loads(v['result']['content'][0]['text'],parse_int=union)
 except OverflowError as e:legacy_risks.append({'id':r['id'],'token':str(e),'new_contract_pass':r['normalized_5x']})
assert len(legacy_risks)==4,legacy_risks
(H/'NUMERIC-TRANSPORT-TESTS.json').write_text(json.dumps({'scope':'Archived CP69 CPython/WASM/Worker plus separate CP71 negotiated local adapter; normalization uses Node; bounded decoder simulated; not hosted MCP SDK','count':len(rows),'archived_worker_requests':len(vectors),'real_wasm_entries':sum(r['entries'] for r in replies),'real_wasm_count':sum(r['started'] for r in replies),'real_wasm_completed':sum(r['completed'] for r in replies),'codec_only_count':2,'legacy_risks':legacy_risks,'results':rows,'transform_ms':times},indent=2));print('numeric',len(rows),'archived Worker requests',len(vectors),'actual WASM calls',sum(r['started'] for r in replies),'legacy counterexamples',len(legacy_risks),'PASS')
