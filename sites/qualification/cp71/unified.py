"""CP73 integrated local gateway for the existing witnessed supervisor.
No network listener, no extra MCP tools; trusted transport supplies owner and
negotiated schema. Only the original bounded candidate is executed.
"""
import contextlib, copy, json, math, os, re, select, signal, subprocess, time
from pathlib import Path
from decimal import Decimal
from jsonschema import Draft202012Validator, FormatChecker, validators
from supervisor import Unsafe, Busy, Injected, request_info, canonical, sha, strip_id, connection
from numeric import parse, ContractError, SAFE
from witnessed import WitnessedSupervisor
from catalog_check import catalog_for_contract
H=Path(__file__).parent

def load_catalog():
    raw=canonical({'jsonrpc':'2.0','id':'catalog','method':'tools/list','params':{}})
    p=subprocess.run(['node',str(H/'wasm-child.mjs'),'batch','-'],input=raw+'\n',text=True,capture_output=True,check=True,timeout=10)
    reply=json.loads(p.stdout); assert reply['status']==200 and reply['started']==0
    tools=json.loads(reply['wire'])['result']['tools']
    if len(tools)!=26 or len({t['name'] for t in tools})!=26:raise Unsafe('candidate catalog mismatch')
    for t in tools:
        for k in ('inputSchema','outputSchema'):Draft202012Validator.check_schema(t[k])
    return tools

def number(checker,x):return type(x) in (int,float,Decimal) and (type(x)==int or math.isfinite(x))
def integer(checker,x):return number(checker,x) and (type(x)==int or x==int(x))
Validator=validators.extend(Draft202012Validator,type_checker=Draft202012Validator.TYPE_CHECKER.redefine('number',number).redefine('integer',integer))

class UnifiedSupervisor(WitnessedSupervisor):
    def __init__(self,root,witness,catalog,clock=time.time):
        self.catalog=copy.deepcopy(catalog)
        self.validators={}
        for mode in ('legacy','exact-v2'):
            self.validators[mode]={t['name']:(Validator(t['inputSchema'],format_checker=FormatChecker()),Validator(t['outputSchema'],format_checker=FormatChecker())) for t in catalog_for_contract(catalog,mode)}
        super().__init__(root,witness,clock)
    def preflight(self,raw,contract):
        try:
            p,key,mode,fp=request_info(raw)
            expected=contract if p['params']['name']=='math_calculate' else 'legacy'
            if mode!=expected:raise Unsafe('contract not negotiated')
            v=self.validators[mode].get(p['params']['name'])
            if v is None:raise Unsafe('unknown tool')
            v[0].validate(p['params'].get('arguments',{}))
            return p
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OverflowError) as e:raise Unsafe('invalid request') from e
        except Exception as e:raise Unsafe('schema validation failed') from e
    def validate_wire(self,raw,wire):
        p,_,mode,_=request_info(raw);r=parse(wire)
        if r.get('jsonrpc')!='2.0' or type(r.get('id'))!=type(p['id']) or r.get('id')!=p['id']:raise Unsafe('response correlation failed')
        if ('error' in r)==('result' in r):raise Unsafe('ambiguous response envelope')
        if 'error' in r:
            if type(r['error'].get('code'))!=int or not isinstance(r['error'].get('message'),str):raise Unsafe('malformed error')
            return
        result=r['result']
        if result.get('isError') is True:
            if not isinstance(result.get('content'),list) or not result['content']:raise Unsafe('malformed tool error')
            return
        if result.get('isError',False) is not False:raise Unsafe('invalid success marker')
        sc=result['structuredContent'];content=result['content']
        if len(content)!=1 or content[0].get('type')!='text' or parse(content[0]['text'])!=sc:raise Unsafe('content/structuredContent mismatch')
        self.validators[mode][p['params']['name']][1].validate(sc)
        if mode=='exact-v2':
            if 'exact_integer' in sc and (sc['result']!=sc['exact_integer'] or abs(int(sc['result']))<=SAFE):raise Unsafe('invalid exact representation')
    def admit(self,subject,raw,fault=None):
        # Also validate internal callers before reserving; gateway separately binds negotiated mode.
        _,_,mode,_=request_info(raw);self.preflight(raw,mode)
        return super().admit(subject,raw,fault)
    def cancel_join(self,a,p):
        """Trusted split-phase owner path only; no concurrent finish/communicate.
        No client-supplied PID. A pidfd plus wait establishes physical termination.
        """
        with self.mutex:
            if self.children.get(a['attempt']) is not p:raise Unsafe('foreign process')
            with contextlib.closing(connection(self.db)) as c:
                current=self.verify(c)
                row=c.execute('SELECT fence,epoch,state FROM ops WHERE attempt=?',(a['attempt'],)).fetchone()
                if row!=(a['fence'],a['epoch'],'RUNNING') or a['epoch']!=current['epoch']:raise Unsafe('stale cancellation')
            # Never signal a PID if this owned child already terminated.
            if p.poll() is None:
                fd=os.pidfd_open(p.pid)
                try:
                    if p.poll() is None:
                        try:signal.pidfd_send_signal(fd,signal.SIGKILL)
                        except ProcessLookupError:pass
                    poll=select.poll();poll.register(fd,select.POLLIN)
                    if not poll.poll(5000):raise Unsafe('termination unconfirmed')
                    p.wait(timeout=5)
                finally:os.close(fd)
            p.communicate(timeout=5)
            return self.terminal(a,'ABORTED',reason='owned child physically terminated and joined')

class Gateway:
    """Local transport binding. owner is trusted transport context, never RPC data."""
    def __init__(self,supervisor,owner,contract):
        if not isinstance(owner,str) or not owner or len(owner)>256:raise Unsafe('authenticated owner required')
        if contract not in ('legacy','exact-v2'):raise Unsafe('unsupported negotiated contract')
        self.s=supervisor;self.owner=owner;self.contract=contract
    def discovery(self):return catalog_for_contract(self.s.catalog,self.contract)
    def call(self,raw,*,fault=None):
        p=self.s.preflight(raw,self.contract);out=self.s.run(self.owner,raw,fault=fault)
        if out.get('wire') is not None:
            wire=out['wire'];self.s.validate_wire(raw,wire)
            proof=out.get('proof') or {}
            if proof.get('receipt')!=out.get('receipt') or proof.get('attempt')!=out.get('attempt') or proof.get('response_sha256')!=sha(strip_id(wire).encode()):raise Unsafe('terminal receipt mismatch')
        else:
            if out['status']=='COMPLETED':raise Unsafe('missing committed result')
            # Local adapter mapping; not part of hosted discovery or legacy schema.
            wire=canonical({'jsonrpc':'2.0','id':p['id'],'error':{'code':-32000,'message':out['status']}})
        return {'wire':wire,'status':out['status'],'replay':out.get('replay',False),'attempt':out.get('attempt'),'receipt':out.get('receipt'),'proof':out.get('proof')}
