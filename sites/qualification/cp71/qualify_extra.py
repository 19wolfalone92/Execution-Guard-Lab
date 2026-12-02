import json,tempfile,time,os,signal,select,subprocess,shutil,contextlib,sqlite3,statistics,concurrent.futures as cf,sys,hashlib
from pathlib import Path
from supervisor import *
from qualify import Clock,wait_phase,start_hold,children,reject
H=Path(__file__).parent
results=[];measure=[]
def log(id,**kw):results.append({'id':id,'status':'PASS',**kw});print(id,flush=True)
def orphan(root):
 s=Supervisor(root);a,p,l=start_hold(s,make_key());atomic(Path(root)/'orphan.json',canonical({'pid':p.pid,'key':a['key'],'attempt':a['attempt']}).encode());p.wait(timeout=120)
def main():
 with tempfile.TemporaryDirectory() as d:
  base=Path(d);clock=Clock();root=initialize(base/'restore',clock());key=make_key(clock());raw=rpc_request(key)
  with Supervisor(root,clock) as s:
   s.backup(base/'old.db');assert s.run('owner',raw)['status']=='COMPLETED';latest=s.backup(base/'latest.db');reject(lambda:restore_backup(root,base/'latest.db'),Busy)
   log('X01_RESTORE_WHILE_LOCKED_DENIED')
  reject(lambda:restore_backup(root,base/'old.db'));log('X02_RESTORE_STALE_BACKUP_DENIED')
  # Damage local data only, trust state independent. Restore exact latest using backup API.
  with sqlite3.connect(root/'state.db') as c:c.execute("UPDATE ops SET reason='damaged'")
  reject(lambda:Supervisor(root,clock));r=restore_backup(root,base/'latest.db');assert r['state']==latest
  with Supervisor(root,clock) as s:
   n=launches(root);assert s.run('owner',raw)['replay'];assert launches(root)==n;s.recover();log('X03_EXACT_BACKUP_RESTORE_AND_DEDUP',state=r['state'],backup_sha256=r['backup_sha256'],new_wasm_calls=0)
  # Missing lock inode must never be recreated implicitly.
  lock=root/'trust/generation.lock';lock.unlink();reject(lambda:Supervisor(root,clock));reject(lambda:restore_backup(root,base/'latest.db'));log('X04_MISSING_LOCK_FAIL_CLOSED')
  # Replace inode while old FD still open: no automatic reuse of new lock.
  root=initialize(base/'lock-replace',clock());old=Supervisor(root,clock);lock=root/'trust/generation.lock';lock.unlink();atomic(lock,b'');reject(lambda:Supervisor(root,clock));old.close();log('X09_REPLACED_LOCK_INODE_REJECTED')
  root=initialize(base/'binding',clock());s=Supervisor(root,clock);raw=rpc_request(make_key(clock()));a=s.admit('owner',raw);assert s.activate(a);reject(lambda:s.spawn(a,rpc_request(a['key'],{'operation':'add','a':1,'b':2})));assert launches(root)==0;s.close()
  with Supervisor(root,clock) as s:assert s.recover()==1;assert s.run('owner',raw)['status']=='ABORTED'
  log('X05_ATTEMPT_FINGERPRINT_BINDING')
  # Lost trusted anchor and database together: explicitly demonstrate trust assumption.
  root=initialize(base/'trustrollback',clock());anchor=root/'trust/anchor.json';old_anchor=anchor.read_bytes()
  with Supervisor(root,clock) as s:s.backup(base/'trusted-old.db');raw=rpc_request(make_key(clock()));assert s.run('owner',raw)['status']=='COMPLETED'
  shutil.copyfile(base/'trusted-old.db',root/'state.db');anchor.write_bytes(old_anchor)
  with Supervisor(root,clock) as s:assert s.current['revision']==0
  results.append({'id':'X06_TRUST_DOMAIN_ROLLBACK','status':'LIMITATION_CONFIRMED','detail':'If DB and the trusted anchor are both rolled back offline, local HMAC alone cannot detect replay. No new computation executed; requires independently protected monotonic witness.'});print('X06_LIMITATION_CONFIRMED',flush=True)
  # Actual SIGKILL of supervisor with live child; retained OS lock blocks new instance.
  root=initialize(base/'orphan');sup=subprocess.Popen([sys.executable,str(H/'qualify_extra.py'),'--orphan',str(root)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);childfd=None
  try:
   end=time.monotonic()+15;mark=root/'orphan.json'
   while not mark.exists() and time.monotonic()<end:
    if sup.poll() is not None:raise AssertionError('supervisor failed')
    time.sleep(.005)
   assert mark.exists();child=json.loads(mark.read_text());childfd=os.pidfd_open(child['pid']);poll=select.poll();poll.register(childfd,select.POLLIN)
   sup.kill();assert sup.wait()==-9;assert not poll.poll(0);reject(lambda:Supervisor(root),Busy)
   signal.pidfd_send_signal(childfd,signal.SIGKILL);assert poll.poll(5000)
   with Supervisor(root) as s:
    assert s.recover()==1;r=s.run('owner',rpc_request(child['key']));assert r['status']=='ABORTED' and r['proof']['kind']=='exclusive_generation_lock';assert launches(root)==0
   log('X07_SUPERVISOR_SIGKILL_DURABLE_RECEIPT',proof=r['proof'],exit_observed=True,supervisor_exit=-9)
  finally:
   if sup.poll() is None:sup.kill();sup.wait()
   if childfd is not None:
    if not poll.poll(0):signal.pidfd_send_signal(childfd,signal.SIGKILL);poll.poll(5000)
    os.close(childfd)
  # Preserve original 26-tool contracts through the new supervisor; independent baseline fixtures.
  source=H/'baseline/source';report=json.loads((source/'BASELINE_RERUN_RPC.json').read_text());fixtures={}
  for row in report['stdio']:
   req,res=row.get('request',{}),row.get('response',{}).get('result',{})
   if req.get('method')=='tools/call' and not res.get('isError') and 'structuredContent' in res:
    p=req['params'];fixtures[p['name']]=(p['arguments'],res['structuredContent'])
  fixtures.update({'lab_health':({}, {'version':'1.0.4','status':'ok'}),'lab_sha256':({'text':'abc'},{'sha256':hashlib.sha256(b'abc').hexdigest()}),'lab_numeric_verify':({'values':[2,-3,4]},{'count':3,'sum':3,'sum_of_squares':29})});assert len(fixtures)==26
  root=initialize(base/'compatibility');s=Supervisor(root);rows=[]
  def call(item):
   name,(args,expected)=item;key=make_key();raw=rpc_request(key,args,name=name);x=s.run('owner',raw);assert x['status']=='COMPLETED',(name,x);out=json.loads(x['wire'])['result']['structuredContent'];rid=out.pop('request_id');assert out==expected,(name,out,expected)
   y=s.run('owner',rpc_request(key,args,rpc='replay',name=name));assert y['replay'] and y['attempt']==x['attempt'];assert json.loads(y['wire'])['result']['structuredContent']['request_id']==rid
   return {'name':name,'attempt':x['attempt'],'request_id':rid,'proof':x['proof']}
  with cf.ThreadPoolExecutor(4) as pool:rows=list(pool.map(call,fixtures.items()))
  s.close();assert launches(root)==23;log('X08_ALL_26_LEGACY_TOOLS',tools=rows,wasm_calls=23,diagnostic_calls=3,replays=26)
  # State-digest overhead at different synthetic retained payload volumes. Not hosted performance.
  for n,size in [(0,0),(100,1024),(64,128*1024)]:
   root=initialize(base/f'bench-{n}-{size}',clock());s=Supervisor(root,clock)
   if n:
    def fill(c,old,now):
     for _ in range(n):
      k=make_key(now);a=uuid.uuid4().hex;b='x'*size;c.execute('INSERT INTO ops VALUES(?,?,?,?,?,?,\'COMPLETED\',?,?,?,?,?)',('fixture',k,'f',a,'t',old['epoch'],now+TTL,'receipt',b,None,canonical({'response_sha256':sha(b.encode())})))
     return True,True
    s.tx(fill)
   samples=[]
   for _ in range(20):
    t=time.perf_counter_ns()
    with contextlib.closing(connection(s.db)) as c:s.verify(c)
    samples.append((time.perf_counter_ns()-t)/1e6)
   measure.append({'synthetic_cache_rows':n,'body_bytes':n*size,'verify_ms':samples});s.close()
 (H/'EXTRA-TESTS.json').write_text(json.dumps({'scope':'Local reference; synthetic auth, not hosted','results':results,'count_pass':sum(r['status']=='PASS' for r in results),'limitations':sum(r['status']!='PASS' for r in results)},indent=2));(H/'anchor-perf.json').write_text(json.dumps(measure,indent=2));print('extra PASS',sum(r['status']=='PASS' for r in results),flush=True)
if __name__=='__main__':
 if len(sys.argv)>1:orphan(sys.argv[2])
 else:main()
