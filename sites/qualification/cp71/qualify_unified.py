"""CP73 qualification of the unified existing Linux reference. No hosted writes."""
import contextlib,copy,hashlib,json,math,os,resource,select,shutil,signal,struct,subprocess,sys,tempfile,time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from supervisor import *
from witnessed import *
from unified import *
H=Path(__file__).parent
rows=[];numeric=[];metrics={}
def ok(id,**kw):
    rows.append({'id':id,'status':'PASS',**kw});print(id,flush=True)
def reject(fn):
    try:fn()
    except (Unsafe,Busy,Injected):return
    raise AssertionError('unsafe operation accepted')
class CountWitness(SQLiteWitness):
    def __init__(self,path):super().__init__(path);self.reads=0;self.cas_calls=0
    def read(self):self.reads+=1;return super().read()
    def cas(self,expected,body):self.cas_calls+=1;return super().cas(expected,body)
def fresh(base,label):
    root=initialize(base/label);w=CountWitness(base/(label+'.witness.db'))
    with contextlib.closing(connection(root/'state.db')) as c:w.provision(snapshot(c))
    return root,w
def sc(r):return json.loads(r['wire'])['result']['structuredContent']
def consistent(s,w):
    with contextlib.closing(connection(s.db)) as c:
        state=s.verify(c);assert w.read()==(2*state['revision'],committed(state))
        n=c.execute("SELECT count(*) FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchone()[0]
        return state,n
def held(s,key):
    raw=rpc_request(key,contract='exact-v2');a=s.admit('owner',raw);assert a['status']=='ADMITTED';assert s.activate(a);p,log=s.spawn(a,raw,'hold');p.stdin.write(raw.encode());p.stdin.close();p.stdin=None
    end=time.monotonic()+15
    while time.monotonic()<end:
        if log.exists() and any(json.loads(x)['phase']=='wasm_enter' for x in log.read_text().splitlines()):return a,p,log,raw
        if p.poll() is not None:raise AssertionError('held child died')
        time.sleep(.005)
    raise AssertionError('child did not reach WASM entry')
def orphan(root,wpath):
    s=UnifiedSupervisor(root,CountWitness(wpath),load_catalog());a,p,log,raw=held(s,make_key());atomic(Path(root)/'orphan.json',canonical({'pid':p.pid,'key':a['key']}).encode());p.wait(timeout=120)
def fixtures():
    f={};report=json.loads((H/'baseline/source/BASELINE_RERUN_RPC.json').read_text())
    for row in report['stdio']:
        req,res=row.get('request',{}),row.get('response',{}).get('result',{})
        if req.get('method')=='tools/call' and not res.get('isError') and 'structuredContent' in res:
            p=req['params'];f[p['name']]=(p['arguments'],res['structuredContent'])
    f.update({'lab_health':({}, {'version':'1.0.4','status':'ok'}),'lab_sha256':({'text':'abc'},{'sha256':hashlib.sha256(b'abc').hexdigest()}),'lab_numeric_verify':({'values':[2,-3,4]},{'count':3,'sum':3,'sum_of_squares':29})});assert len(f)==26
    return f
def stats(seq):
    v=sorted(seq);return {f'p{p}':round(v[max(0,math.ceil(p/100*len(v))-1)],4) for p in (50,95,99)}|{'max':round(max(v),4),'n':len(v)}
def continuous(base,cat):
    root,w=fresh(base,'continuous');s=UnifiedSupervisor(root,w,cat);g=Gateway(s,'owner','exact-v2');legacy=Gateway(s,'owner','legacy')
    assert legacy.discovery()==cat and sum(x!=y for x,y in zip(g.discovery(),cat))==1
    rev=s.current['revision'];bad=[rpc_request(make_key(),{'operation':'multiply','a':True,'b':1},contract='exact-v2'),rpc_request(make_key(),{'operation':'multiply','a':1e13,'b':1},contract='exact-v2'),rpc_request(make_key(),{'operation':'add','a':1,'b':2,'owner':'other'},contract='exact-v2'),rpc_request(make_key(),name='unknown'),rpc_request(make_key()),rpc_request(make_key(),contract='exact-v2').replace('"operation":"multiply"','"operation":"add","operation":"multiply"')]
    for raw in bad:reject(lambda:g.call(raw))
    assert launches(root)==0 and s.current['revision']==rev;ok('U01_PRE_ADMISSION_SCHEMA_AND_CONTRACT',rejected=len(bad),wasm_calls=0,state_revision=rev)
    def legacy_case(item):
        name,(args,expected)=item;k=make_key();a=legacy.call(rpc_request(k,args,name=name));assert a['status']=='COMPLETED',(name,a);out=sc(a);rid=out.pop('request_id');assert out==expected,(name,out,expected)
        b=legacy.call(rpc_request(k,args,rpc='retry-'+name,name=name));assert b['replay'] and b['receipt']==a['receipt'] and sc(b)['request_id']==rid
        if name!='math_calculate':
            c=g.call(rpc_request(k,args,rpc='negotiated-retry-'+name,name=name));assert c['replay'] and c['receipt']==a['receipt'] and sc(c)==sc(b)
        return {'tool':name,'attempt':a['attempt'],'receipt':a['receipt'],'request_id':rid,'response_sha256':a['proof']['response_sha256']}
    with ThreadPoolExecutor(4) as pool:catalog_rows=list(pool.map(legacy_case,fixtures().items()))
    assert launches(root)==23;ok('U02_ALL_26_TOOLS_WITNESSED_GATEWAY',legacy_tools=catalog_rows,wasm_calls=23,diagnostics=3,replays=26,negotiated_nonmath_replays=25)
    vectors=[dict(x,op='multiply') for x in json.loads((H/'cp70-vectors.json').read_text())]
    vectors.extend([{'target':str(-2**63-1),'a':-27*19*43*5419,'b':77158673929,'op':'multiply'},{'target':str(-10**24),'a':-10**12,'b':10**12,'op':'multiply'},{'a':1,'b':3,'op':'divide','binary64':1/3},{'a':0.1,'b':0.2,'op':'add','binary64':0.1+0.2},{'a':-0.0,'b':1.0,'op':'multiply','binary64':-0.0}])
    def numeric_case(x):
        args={'operation':x['op'],'a':x['a'],'b':x['b']};k=make_key();a=g.call(rpc_request(k,args,contract='exact-v2'));assert a['status']=='COMPLETED',(x,a);b=g.call(rpc_request(k,args,rpc='retry',contract='exact-v2'));assert b['replay'] and b['receipt']==a['receipt'] and sc(a)==sc(b)
        y=sc(a)
        if 'target' in x:assert y['kind']=='integer' and int(y['result'])==int(x['target']) and Decimal(str(y['result']))==Decimal(x['target']) and Fraction(str(y['result']))==Fraction(int(x['target'])),(x,y)
        else:assert y['kind']=='binary64' and struct.pack('>d',float(y['result']))==struct.pack('>d',x['binary64']),(x,y)
        return {'vector':x,'first':a['wire'],'replay':b['wire'],'attempt':a['attempt'],'receipt':a['receipt']}
    before=launches(root)
    with ThreadPoolExecutor(4) as pool:numeric.extend(pool.map(numeric_case,vectors))
    assert launches(root)-before==len(vectors)
    norm=subprocess.run(['node',str(H/'normalize.mjs')],input='\n'.join(json.dumps(r['replay']) for r in numeric)+'\n',text=True,capture_output=True,check=True,timeout=20)
    def signed_int(s):
        n=int(s)
        if not -2**63<=n<=2**63-1:raise OverflowError(s)
        return n
    sdk_count=0
    try:from mcp.types import CallToolResult,Tool
    except ImportError:CallToolResult=None
    if '--require-sdk' in sys.argv:assert CallToolResult
    if CallToolResult:
        import importlib.metadata
        assert importlib.metadata.version('mcp')=='2.3.0'
        for t in legacy.discovery()+g.discovery():Tool.model_validate(t)
    for row,line in zip(numeric,norm.stdout.splitlines(),strict=True):
        q=json.loads(line);v=json.loads(q['wire'],parse_int=signed_int);c=v['result']['structuredContent'];assert c==json.loads(v['result']['content'][0]['text'],parse_int=signed_int)==sc({'wire':row['replay']})
        if c['kind']=='integer':assert q['exact_next']==str(int(c['result'])+1)
        if CallToolResult:CallToolResult.model_validate(v['result']);sdk_count+=1
        row['normalized_5x']=True;row['bigint_next']=q['exact_next']
    ok('U03_EXACT_V2_WASM_TO_WITNESS_TO_REPLAY_TO_JSON',real_wasm=len(vectors),replays=len(vectors),normalizations=len(numeric)*5,sdk_models=sdk_count,codec_only_prior='2^53+1 codec proof retained from CP71')
    before=launches(root);count=24;keys=[make_key() for _ in range(count)]
    def series(i):
        args={'operation':'multiply','a':999999999999-i,'b':999999999999};r=rpc_request(keys[i],args,contract='exact-v2');t=time.perf_counter_ns();a=g.call(r);elapsed=(time.perf_counter_ns()-t)/1e6;assert a['status']=='COMPLETED';assert int(sc(a)['result'])==args['a']*args['b'];b=g.call(rpc_request(keys[i],args,rpc='replay',contract='exact-v2'));assert b['replay'] and a['receipt']==b['receipt'];return elapsed
    t=time.perf_counter();cas0=w.cas_calls;reads0=w.reads
    with ThreadPoolExecutor(4) as pool:timings=list(pool.map(series,range(count)))
    dur=time.perf_counter()-t;assert launches(root)-before==count;state,n=consistent(s,w);assert n==0
    ok('U04_CONTINUOUS_MIXED_SERIES',new=count,replays=count,wasm_calls=count,state=state,active=n,witness_cas=w.cas_calls-cas0,witness_reads=w.reads-reads0)
    metrics['continuous']={'wall_ms':stats(timings),'new_and_replay_pairs':count,'duration_s':dur,'pairs_per_second':count/dur,'witness_cas':w.cas_calls-cas0,'witness_reads':w.reads-reads0,'scope':'local SQLite, four threads'}
    k=make_key();before=launches(root)
    with ThreadPoolExecutor(8) as pool:rr=list(pool.map(lambda i:g.call(rpc_request(k,rpc=f'r{i}',contract='exact-v2')),range(8)))
    assert sum(x['status']=='COMPLETED' and not x['replay'] for x in rr)==1;assert launches(root)-before==1
    a=g.call(rpc_request(k,contract='exact-v2'));assert a['replay'];b=g.call(rpc_request(k,{'operation':'add','a':1,'b':2},contract='exact-v2'));assert b['status']=='CONFLICT';other=Gateway(s,'other-owner','exact-v2');assert other.call(rpc_request(k,contract='exact-v2'))['status']=='COMPLETED';assert g.call(rpc_request(make_key(),contract='exact-v2'))['status']=='COMPLETED';assert launches(root)-before==3
    ok('U05_IDEMPOTENCY_CONFLICT_ISOLATION_INTENTIONAL_REPEAT',same_key_launches=1,other_owner_launches=1,fresh_key_launches=1,concurrent_statuses=[x['status'] for x in rr])
    initial=s.backup(base/'before.db');old_anchor=(root/'trust/anchor.json').read_bytes();k=make_key();r=g.call(rpc_request(k,contract='exact-v2'));assert r['status']=='COMPLETED';latest=s.backup(base/'after.db');new_anchor=(root/'trust/anchor.json').read_bytes();s.close();before=launches(root)
    shutil.copyfile(base/'before.db',root/'state.db');(root/'trust/anchor.json').write_bytes(old_anchor);reject(lambda:UnifiedSupervisor(root,w,cat));reject(lambda:restore_witnessed(root,base/'before.db',w));(root/'trust/anchor.json').write_bytes(new_anchor);assert restore_witnessed(root,base/'after.db',w)['state']==latest
    with UnifiedSupervisor(root,w,cat) as s:
        r2=Gateway(s,'owner','exact-v2').call(rpc_request(k,rpc='after-restore',contract='exact-v2'));assert r2['replay'] and r2['receipt']==r['receipt'] and sc(r2)==sc(r);assert launches(root)==before
    ok('U06_JOINT_ROLLBACK_REJECT_EXACT_RESTORE_REPLAY',previous=initial['revision'],latest=latest['revision'],additional_wasm=0,total_wasm=before)

def recovery(base,cat):
    root,w=fresh(base,'bad-output');k=make_key();raw=rpc_request(k,contract='exact-v2');import supervisor as sm
    orig=sm.transform
    def corrupt(wire,req):
        v=json.loads(orig(wire,req));v['result']['structuredContent']['exact_integer']='1';return canonical(v)
    with UnifiedSupervisor(root,w,cat) as s:
        g=Gateway(s,'owner','exact-v2');sm.transform=corrupt
        try:r=g.call(raw);assert r['status']=='FAILED' and 'error' in json.loads(r['wire']);assert launches(root)==1
        finally:sm.transform=orig
        assert g.call(raw)['replay'];assert launches(root)==1;assert consistent(s,w)[1]==0
    ok('U07_INVALID_REAL_RESULT_NOT_COMMITTED_AS_SUCCESS',wasm_calls=1,terminal='FAILED')
    for fault in ('before_remote','after_remote','before_commit','after_commit','after_finalize','lost_ack'):
        root,w=fresh(base,'cut-'+fault);k=make_key();raw=rpc_request(k,contract='exact-v2')
        with UnifiedSupervisor(root,w,cat) as s:
            g=Gateway(s,'owner','exact-v2');reject(lambda:g.call(raw,fault=fault));assert launches(root)==1
        if fault in ('after_remote','before_commit'):
            reject(lambda:UnifiedSupervisor(root,w,cat));outcome='FAIL_CLOSED_AMBIGUOUS'
        else:
            with UnifiedSupervisor(root,w,cat) as s:
                g=Gateway(s,'owner','exact-v2')
                if fault=='before_remote':assert s.recover()==1;assert g.call(raw)['status']=='ABORTED';outcome='ABORTED_NO_REPLAY_EXECUTION'
                else:res=g.call(rpc_request(k,rpc='after-crash',contract='exact-v2'));assert res['replay'] and res['status']=='COMPLETED' and int(sc(res)['result'])==999999999998000000000001;outcome='COMMITTED_REPLAY'
                assert launches(root)==1;assert consistent(s,w)[1]==0
        ok('U08_TERMINAL_CUT_'+fault.upper(),wasm_calls=1,outcome=outcome)
    # Real SQLiteWitness CAS commits, then acknowledgement is lost on terminal intent/finalization.
    for phase in ('pending','committed'):
        root,w=fresh(base,'ack-'+phase);k=make_key();raw=rpc_request(k,contract='exact-v2');original=w.cas
        def lost(expected,body):
            n=original(expected,body)
            if expected>=4 and body['phase']==phase:raise Unsafe('witness response lost after durable CAS')
            return n
        with UnifiedSupervisor(root,w,cat) as s:
            w.cas=lost;reject(lambda:Gateway(s,'owner','exact-v2').call(raw));assert launches(root)==1
        w.cas=original
        if phase=='pending':reject(lambda:UnifiedSupervisor(root,w,cat));outcome='FAIL_CLOSED'
        else:
            with UnifiedSupervisor(root,w,cat) as s:
                r=Gateway(s,'owner','exact-v2').call(raw);assert r['status']=='COMPLETED' and r['replay'] and launches(root)==1;outcome='COMMITTED_REPLAY'
        ok('U16_DURABLE_CAS_ACK_LOST_'+phase.upper(),wasm_calls=1,outcome=outcome,witness_revision=w.read()[0])
    root,w=fresh(base,'unavailable');k=make_key();raw=rpc_request(k,contract='exact-v2')
    with UnifiedSupervisor(root,w,cat) as s:
        g=Gateway(s,'owner','exact-v2');w.fault='read';reject(lambda:g.call(raw));assert launches(root)==0;w.fault=None;assert g.call(raw)['status']=='COMPLETED' and launches(root)==1
    ok('U09_WITNESS_UNAVAILABLE_THEN_RECOVERED',wasm_calls=1)
    root,w=fresh(base,'four');jobs=[];s=UnifiedSupervisor(root,w,cat)
    try:
        g=Gateway(s,'owner','exact-v2')
        for _ in range(4):jobs.append(held(s,make_key()))
        assert launches(root,'wasm_enter')==4 and launches(root)==0;assert consistent(s,w)[1]==4;assert g.call(rpc_request(make_key(),contract='exact-v2'))['status']=='BUSY';assert g.call(jobs[0][3])['status']=='RUNNING'
        a,p,_,_=jobs[0];bad=dict(a,fence='0'*64);reject(lambda:s.cancel_join(bad,p));assert p.poll() is None
        assert s.cancel_join(a,p)['status']=='ABORTED';assert p.poll()==-9;assert consistent(s,w)[1]==3;s.close();reject(lambda:UnifiedSupervisor(root,w,cat))
        for a,p,_,_ in jobs[1:]:
            fd=os.pidfd_open(p.pid)
            try:
                poll=select.poll();poll.register(fd,select.POLLIN);signal.pidfd_send_signal(fd,signal.SIGKILL);assert poll.poll(5000);assert p.wait()==-9
            finally:os.close(fd);p.stdout.close()
        t=time.perf_counter_ns()
        with UnifiedSupervisor(root,w,cat) as s:
            assert s.recover()==3;recovery_ms=(time.perf_counter_ns()-t)/1e6;g=Gateway(s,'owner','exact-v2');assert all(g.call(raw)['status']=='ABORTED' for _,_,_,raw in jobs)
            with ThreadPoolExecutor(4) as pool:rs=list(pool.map(lambda _:g.call(rpc_request(make_key(),contract='exact-v2')),range(4)))
            assert all(x['status']=='COMPLETED' for x in rs);assert launches(root)==4 and consistent(s,w)[1]==0
        ok('U10_FOUR_HELD_PIDFD_CANCEL_RECOVER_REUSE',old_held_at_wasm_entry=4,actual_old_wasm_calls=0,new_wasm_calls=4,controlled_cancel=1,exclusive_recovery=3,fifth='BUSY',recovery_ms=recovery_ms)
    finally:
        s.close()
        for _,p,_,_ in jobs:
            if p.poll() is None:p.kill();p.wait()
            if p.stdout and not p.stdout.closed:p.stdout.close()
    root,w=fresh(base,'orphan');sup=subprocess.Popen([sys.executable,'-B',str(H/'qualify_unified.py'),'--orphan',str(root),str(w.path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);fd=None
    try:
        mark=root/'orphan.json';end=time.monotonic()+15
        while not mark.exists() and time.monotonic()<end:
            if sup.poll() is not None:raise AssertionError('orphan supervisor died before cut')
            time.sleep(.005)
        assert mark.exists();child=json.loads(mark.read_text());fd=os.pidfd_open(child['pid']);poll=select.poll();poll.register(fd,select.POLLIN);sup.kill();assert sup.wait()==-9;assert not poll.poll(0);reject(lambda:UnifiedSupervisor(root,w,cat));signal.pidfd_send_signal(fd,signal.SIGKILL);assert poll.poll(5000)
        with UnifiedSupervisor(root,w,cat) as s:
            assert s.recover()==1;g=Gateway(s,'owner','exact-v2');assert g.call(rpc_request(child['key'],contract='exact-v2'))['status']=='ABORTED';assert g.call(rpc_request(make_key(),contract='exact-v2'))['status']=='COMPLETED';assert launches(root)==1 and consistent(s,w)[1]==0
        ok('U11_ACTUAL_SUPERVISOR_SIGKILL_WITNESS_RECOVERY',supervisor_exit=-9,child_exit_pidfd=True,new_wasm_calls=1)
    finally:
        if sup.poll() is None:sup.kill();sup.wait()
        if fd is not None:
            if not poll.poll(0):signal.pidfd_send_signal(fd,signal.SIGKILL);poll.poll(5000)
            os.close(fd)
    root,w=fresh(base,'cas-race');r,b=w.read();state=copy.deepcopy(b['state']);state['revision']+=1;state['digest']='1'*64;intent=pending(b['state'],state)
    def write(_):
        try:return w.cas(r,intent)
        except Unsafe:return 'conflict'
    with ThreadPoolExecutor(2) as pool:res=list(pool.map(write,range(2)))
    assert sorted(map(str,res))==['1','conflict'];assert w.read()==(1,intent);reject(lambda:UnifiedSupervisor(root,w,cat));ok('U12_CONCURRENT_CAS_ONE_WINNER',results=res,ambiguous_intent_blocks=True)

def events(log):
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
def wait_event(p,log,phase):
    end=time.monotonic()+15
    while time.monotonic()<end:
        hit=[x for x in events(log) if x['phase']==phase]
        if hit:return hit[0]
        if p.poll() is not None:raise AssertionError('child terminated before '+phase)
        time.sleep(.001)
    raise AssertionError('missing child marker '+phase)
def parallel(base,cat):
    source='\n'.join(f'a{i}=1+2*3' for i in range(1100));assert len(source)<=16000
    root,w=fresh(base,'real-overlap');jobs=[]
    with UnifiedSupervisor(root,w,cat) as s,ThreadPoolExecutor(4) as pool:
        try:
            for i in range(4):
                raw=rpc_request(make_key(),{'source':source},name='code_structure_analyze',rpc=f'heavy-{i}');a=s.admit('owner',raw);assert a['status']=='ADMITTED' and s.activate(a);p,log=s.spawn(a,raw,'barrier');f=pool.submit(s.finish,a,p,raw);jobs.append((a,p,log,raw,f))
            for a,p,log,raw,f in jobs:wait_event(p,log,'wasm_enter')
            assert consistent(s,w)[1]==4;g=Gateway(s,'owner','legacy');assert g.call(rpc_request(make_key()))['status']=='BUSY';(root/'logs/go').touch()
            done=[f.result(timeout=30) for a,p,log,raw,f in jobs];assert all(x['status']=='COMPLETED' for x in done);intervals=[];measure=[]
            for a,p,log,raw,f in jobs:
                ev=events(log);start=next(x['at'] for x in ev if x['phase']=='wasm_call_begin');end=next(x['at'] for x in ev if x['phase']=='wasm_leave');intervals.append([start,end]);measure.append(next(x for x in ev if x['phase']=='response'))
                b=g.call(raw);assert b['replay'] and b['attempt']==a['attempt']
            overlap=min(x[1] for x in intervals)-max(x[0] for x in intervals);assert overlap>0,intervals;assert launches(root)==4 and consistent(s,w)[1]==0
            ok('U14_FOUR_ACTUAL_WASM_INTERVALS_OVERLAP',common_overlap_ms=overlap,intervals_ms=intervals,wasm_calls=4,replays=4,metrics=measure,fifth='BUSY')
        finally:
            for a,p,log,raw,f in jobs:
                if p.poll() is None:p.kill()
    root,w=fresh(base,'real-kill')
    with UnifiedSupervisor(root,w,cat) as s,ThreadPoolExecutor(1) as pool:
        raw=rpc_request(make_key(),{'source':source},name='code_structure_analyze');a=s.admit('owner',raw);assert s.activate(a);p,log=s.spawn(a,raw,'barrier');f=pool.submit(s.finish,a,p,raw);fd=None
        try:
            wait_event(p,log,'wasm_enter');fd=os.pidfd_open(p.pid);(root/'logs/go').touch();begin=wait_event(p,log,'wasm_call_begin');signal.pidfd_send_signal(fd,signal.SIGSTOP)
            # Stop observation via waitpid(WUNTRACED); no exit/reap while child stopped.
            wp,st=os.waitpid(p.pid,os.WUNTRACED);assert wp==p.pid and os.WIFSTOPPED(st);assert not any(x['phase']=='wasm_leave' for x in events(log));assert consistent(s,w)[1]==1;signal.pidfd_send_signal(fd,signal.SIGKILL);poll=select.poll();poll.register(fd,select.POLLIN);assert poll.poll(5000);r=f.result(timeout=10);assert r['status']=='ABORTED' and r['proof']['exit_code']==-9;g=Gateway(s,'owner','legacy');assert g.call(raw)['status']=='ABORTED';assert launches(root)==1;assert g.call(rpc_request(make_key()))['status']=='COMPLETED';assert launches(root)==2 and consistent(s,w)[1]==0
            ok('U15_KILL_INSIDE_REAL_CALL_INTERVAL',start_marker=begin,exit_code=-9,leave_marker_absent=True,physical_exit_pidfd=True,aborted_wasm_calls=1,replacement_wasm_calls=1,scope='markers bracket real lab_call; exact Wasm instruction not sampled')
        finally:
            if p.poll() is None:p.kill()
            if fd is not None:os.close(fd)

def benchmark(base,cat):
    for label in ('CP69-cold','CP71','CP72','CP73'):
        root,w=fresh(base,'perf-'+label);samples=[];cpu=[];replay=[];inner=[];t0=time.perf_counter();count=8
        if label=='CP69-cold':
            for _ in range(count):
                raw=rpc_request(None);t=time.perf_counter_ns();c0=time.process_time();c1=resource.getrusage(resource.RUSAGE_CHILDREN);p=subprocess.run(['node',str(H/'wasm-child.mjs'),'batch','-'],input=raw+'\n',text=True,capture_output=True,check=True,timeout=10);a=json.loads(p.stdout);assert a['started']==1;inner.append(a['metrics']);assert int(parse(a['wire'])['result']['structuredContent']['exact_integer'])==999999999998000000000001;cr=resource.getrusage(resource.RUSAGE_CHILDREN);cpu.append((time.process_time()-c0+cr.ru_utime+cr.ru_stime-c1.ru_utime-c1.ru_stime)*1000);samples.append((time.perf_counter_ns()-t)/1e6)
        else:
            sup=Supervisor(root) if label=='CP71' else WitnessedSupervisor(root,w) if label=='CP72' else UnifiedSupervisor(root,w,cat)
            with sup as s:
                g=Gateway(s,'owner','legacy') if label=='CP73' else None
                for _ in range(count):
                    k=make_key();raw=rpc_request(k);call=g.call if g else lambda x:s.run('owner',x);t=time.perf_counter_ns();c0=time.process_time();c1=resource.getrusage(resource.RUSAGE_CHILDREN);a=call(raw);cr=resource.getrusage(resource.RUSAGE_CHILDREN);cpu.append((time.process_time()-c0+cr.ru_utime+cr.ru_stime-c1.ru_utime-c1.ru_stime)*1000);samples.append((time.perf_counter_ns()-t)/1e6);assert a['status']=='COMPLETED';t=time.perf_counter_ns();b=call(raw);replay.append((time.perf_counter_ns()-t)/1e6);assert b['replay']
                assert launches(root)==count
                inner=[next(x for x in events(log) if x['phase']=='response') for log in (root/'logs').glob('*.jsonl')];assert len(inner)==count
        metrics[label]={'wall_ms':stats(samples),'cpu_parent_plus_child_ms':stats(cpu),'cached_replay_ms':stats(replay) if replay else None,'witness_cas':w.cas_calls,'witness_reads':w.reads,'elapsed_s':time.perf_counter()-t0,'samples':count,'inner_sql_ops':sum(x['inner_sql_ops'] for x in inner),'wasm_ms':stats([x['wasm_ms'] for x in inner]),'worker_wall_ms':stats([x['worker_wall_ms'] for x in inner]),'max_child_rss_kib':max(x['max_rss_kib'] for x in inner),'result_bytes':stats([x['result_bytes'] for x in inner]),'scope':'cold subprocess each request; CP69 batch mode one request then exit; local SQLite, no network; p95/p99 small-sample maxima'}
    ok('U13_COMPARABLE_LOCAL_COLD_AND_REPLAY_BENCHMARK',scopes=list(metrics),samples_each=8)

def main():
    cat=load_catalog()
    with tempfile.TemporaryDirectory() as d:
        base=Path(d);continuous(base,cat);recovery(base,cat);parallel(base,cat);benchmark(base,cat)
    evidence={'scope':'CP73 integrated local reference, actual original CP69 WASM; local SQLite witness test double; no hosted route','results':rows,'pass':len(rows),'limitation':'Combined rollback of every trust domain remains undetectable; no machine Pro connection, no hosted ACL or termination guarantees.'}
    (H/'UNIFIED-TESTS.json').write_text(json.dumps(evidence,indent=2));(H/'EXACT-V2-E2E.json').write_text(json.dumps({'scope':evidence['scope'],'results':numeric,'count':len(numeric),'sdk_models':next(x['sdk_models'] for x in rows if x['id'].startswith('U03_'))},indent=2));(H/'UNIFIED-PERF.json').write_text(json.dumps(metrics,indent=2));print('UNIFIED PASS',len(rows),flush=True)
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--orphan':orphan(sys.argv[2],sys.argv[3])
    else:main()
