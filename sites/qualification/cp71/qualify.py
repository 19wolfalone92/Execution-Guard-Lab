import tempfile,concurrent.futures as cf,threading,os,signal,time,select,shutil,json,sqlite3,statistics,subprocess,sys,contextlib
from supervisor import *
HERE=Path(__file__).parent
results=[]; recovery=[]; perf=[]; children=[]
class Clock:
 def __init__(self):self.now=int(time.time())
 def __call__(self):return self.now

def record(out,name,root,**detail):
 row={'id':name,'status':'PASS','wasm_entries':launches(root,'wasm_enter'),'wasm_calls_started':launches(root),'wasm_calls_completed':launches(root,'wasm_leave'),**detail};out.append(row);print(name,row['wasm_calls_started'],flush=True)
def reject(fn,typ=Unsafe):
 try:fn()
 except typ:return
 raise AssertionError('expected rejection')
def wait_phase(log,phase,timeout=10):
 end=time.monotonic()+timeout
 while time.monotonic()<end:
  if log.exists():
   for line in log.read_text().splitlines():
    if json.loads(line)['phase']==phase:return
  time.sleep(.005)
 raise TimeoutError(phase)
def start_hold(s,key,subject='owner'):
 raw=rpc_request(key);a=s.admit(subject,raw);assert a['status']=='ADMITTED' and s.activate(a);p,log=s.spawn(a,raw,'hold');children.append(p);p.stdin.write(raw.encode());p.stdin.close();p.stdin=None;wait_phase(log,'wasm_enter');return a,p,log

def run():
 with tempfile.TemporaryDirectory(prefix='eglab-cp71-') as td:
  base=Path(td); clock=Clock();root=initialize(base/'main',clock());key=make_key(clock());raw=rpc_request(key,contract='exact-v2')
  with Supervisor(root,clock) as s:
   t=time.perf_counter();a=s.run('owner',raw);cold=(time.perf_counter()-t)*1000;assert a['status']=='COMPLETED'
   b=s.run('owner',raw);assert b['attempt']==a['attempt'] and b['replay'] and launches(root)==1;record(results,'I01_SAME_KEY',root,attempt=a['attempt'])
   samples=[]
   for i in range(50):
    t=time.perf_counter_ns();b=s.run('owner',rpc_request(key,rpc=i,contract='exact-v2'));samples.append((time.perf_counter_ns()-t)/1e6);assert b['status']=='COMPLETED' and parse(b['wire'])['id']==i
   record(results,'I07_COMPLETED_REPLAY',root,replays=50);perf.append({'scope':'one cold full subprocess + 50 cached replays','cold_ms':cold,'cached_ms':samples})
   b=s.run('owner',rpc_request(key,{'operation':'add','a':1,'b':2},contract='exact-v2'));assert b['status']=='CONFLICT' and launches(root)==1;record(results,'I10_CHANGED_PARAMETERS',root)
   c=s.run('owner',rpc_request(make_key(clock()),contract='exact-v2'));assert c['status']=='COMPLETED' and c['attempt']!=a['attempt'];record(results,'I17_INTENTIONAL_REPEAT',root)
   c=s.run('owner',rpc_request(make_key(clock()),rpc='same'));d=s.run('owner',rpc_request(make_key(clock()),rpc='same'));assert c['attempt']!=d['attempt'];record(results,'I03_SAME_RPC_ID_DISTINCT_OPERATIONS',root)
   c=s.run('other-subject',raw);assert c['attempt']!=a['attempt'];record(results,'I19_SUBJECT_ISOLATION',root)
   bad=rpc_request(make_key(clock()),{'operation':'divide','a':1,'b':0});n=launches(root);c=s.run('owner',bad);assert c['status']=='FAILED';d=s.run('owner',bad);assert d['status']=='FAILED' and d['replay'] and launches(root)==n+1;record(results,'I08_FAILED_REPLAY',root)
   rr=rpc_request(make_key(clock()));n=launches(root);reject(lambda:s.run('owner',rr,fault='lost_ack'),Injected);d=s.run('owner',rr);assert d['status']=='COMPLETED' and d['replay'] and launches(root)==n+1;record(results,'I05_RESPONSE_LOSS',root)
   s.backup(base/'current.db')
  with Supervisor(root,clock) as s:
   b=s.run('owner',rpc_request(key,rpc='reconnect',contract='exact-v2'));assert b['replay'] and b['attempt']==a['attempt'];record(results,'I04_RECONNECT',root)
   assert s.recover()==0;b=s.run('owner',raw);assert b['replay'] and b['attempt']==a['attempt'];record(results,'I11_RESTART',root)
  root=initialize(base/'concurrency',clock());k=make_key(clock());raw=rpc_request(k)
  with Supervisor(root,clock) as s:
   barrier=threading.Barrier(8)
   def same(i):barrier.wait();return s.run('owner',rpc_request(k,rpc=i))
   with cf.ThreadPoolExecutor(8) as pool:out=list(pool.map(same,range(8)))
   assert sum(not x.get('replay',False) and x['status']=='COMPLETED' for x in out)==1 and launches(root)==1;assert len({x['attempt'] for x in out})==1;record(results,'I02_CONCURRENT_DUPLICATES',root,statuses=[x['status'] for x in out])
   k=make_key(clock());a,p,l=start_hold(s,k);assert s.run('owner',rpc_request(k))['status']=='RUNNING' and launches(root)==1;record(results,'I06_RUNNING_DUPLICATE',root)
   reject(lambda:s.terminal(a,'ABORTED'));record(recovery,'R01_LIVE_TERMINATION_REFUSED',root)
   p.kill();p.wait();p.stdout.close();bad={**a,'fence':'wrong'};assert s.terminal(bad,'ABORTED')['status']=='STALE';record(results,'I14_STALE_FENCE',root)
   assert s.terminal(a,'ABORTED')['status']=='ABORTED';assert s.run('owner',rpc_request(k))['status']=='ABORTED';record(results,'I09_ABORTED_REPLAY',root)
  root=initialize(base/'four',clock());s=Supervisor(root,clock);jobs=[start_hold(s,make_key(clock())) for _ in range(4)];assert launches(root,'wasm_enter')==4
  assert s.run('owner',rpc_request(jobs[0][0]['key']))['status']=='RUNNING';assert s.run('owner',rpc_request(make_key(clock())))['status']=='BUSY';record(results,'I18_FULL_CAP_DUPLICATE',root)
  s.close();reject(lambda:Supervisor(root,clock),Busy);record(recovery,'R02_GENERATION_LOCK_WHILE_CHILDREN_LIVE',root)
  for a,p,l in jobs:
   fd=os.pidfd_open(p.pid);poll=select.poll();poll.register(fd,select.POLLIN);signal.pidfd_send_signal(fd,signal.SIGKILL);assert poll.poll(5000);os.close(fd);p.wait();p.stdout.close()
  with Supervisor(root,clock) as s:
   assert s.recover()==4;assert all(s.run('owner',rpc_request(a['key']))['status']=='ABORTED' for a,p,l in jobs);assert launches(root)==0
   with cf.ThreadPoolExecutor(4) as pool:out=list(pool.map(lambda _:s.run('owner',rpc_request(make_key(clock()))),range(4)))
   assert all(x['status']=='COMPLETED' for x in out) and launches(root)==4;record(recovery,'R03_FOUR_SLOT_RECOVERY_AND_REPLAY',root,recovered=4,new_wasm_calls=4,old_child_exit_confirmed=True)
  root=initialize(base/'faults',clock());rr=rpc_request(make_key(clock()))
  with Supervisor(root,clock) as s:
   reject(lambda:s.admit('owner',rr,'before_anchor'),Injected);assert launches(root)==0;assert s.run('owner',rr)['status']=='COMPLETED';record(results,'I12_SQLITE_ERROR_BEFORE_COMMIT',root)
   rr=rpc_request(make_key(clock()));reject(lambda:s.run('owner',rr,fault='after_commit'),Injected);reject(lambda:s.run('owner',rr));assert launches(root)==2
  with Supervisor(root,clock) as s:
   b=s.run('owner',rr);assert b['status']=='COMPLETED' and b['replay'] and launches(root)==2;record(results,'I13_LOST_TRANSACTION_ACK',root);record(recovery,'R04_COMMIT_RECEIPT_RECOVERY',root)
   rr=rpc_request(make_key(clock()));reject(lambda:s.run('owner',rr,fault='before_commit'),Injected);assert launches(root)==3
  reject(lambda:Supervisor(root,clock));record(recovery,'R05_TERMINAL_WRITE_AMBIGUITY',root,fail_closed=True)
  root=initialize(base/'stale',clock());rr=rpc_request(make_key(clock()))
  with Supervisor(root,clock) as s:
   s.backup(base/'rev0.db');assert s.run('owner',rr)['status']=='COMPLETED';s.backup(base/'rev3.db');assert s.run('owner',rpc_request(make_key(clock())))['status']=='COMPLETED';s.backup(base/'rev6.db')
  shutil.copyfile(base/'rev3.db',root/'state.db');reject(lambda:Supervisor(root,clock));record(recovery,'R06_SAME_EPOCH_ROLLBACK',root)
  shutil.copyfile(base/'rev0.db',root/'state.db');reject(lambda:Supervisor(root,clock));record(results,'I15_STALE_SNAPSHOT',root);record(recovery,'R07_MULTI_REVISION_ROLLBACK',root)
  shutil.copyfile(base/'rev6.db',root/'state.db')
  with Supervisor(root,clock) as s:
   assert s.run('owner',rr)['replay'];s.recover();s.backup(base/'new_epoch.db')
  shutil.copyfile(base/'rev6.db',root/'state.db');reject(lambda:Supervisor(root,clock));record(recovery,'R08_OLD_GENERATION_ROLLBACK',root)
  shutil.copyfile(base/'new_epoch.db',root/'state.db');anchor=root/'trust/anchor.json';auth=anchor.read_bytes();anchor.write_text('{}');reject(lambda:Supervisor(root,clock));record(recovery,'R09_CORRUPT_ANCHOR',root)
  anchor.unlink();reject(lambda:Supervisor(root,clock));record(recovery,'R10_MISSING_ANCHOR',root)
  anchor.write_bytes(auth)
  with Supervisor(root,clock) as s:
   assert s.run('owner',rr)['replay'];record(recovery,'R11_RESTORE_EXACT_TRUSTED_PAIR',root)
  with sqlite3.connect(root/'state.db') as c:c.execute("UPDATE ops SET reason='tampered' WHERE state='COMPLETED'")
  reject(lambda:Supervisor(root,clock));record(recovery,'R12_SAME_REVISION_TAMPER',root)
  shutil.copyfile(base/'rev3.db',root/'state.db');(root/'local-journal.json').write_text('{"revision":3}');reject(lambda:Supervisor(root,clock));record(recovery,'R13_DB_AND_LOCAL_JOURNAL_ROLLBACK',root)
  shutil.copyfile(base/'new_epoch.db',root/'state.db')
  with Supervisor(root,clock) as s:
   reject(lambda:Supervisor(root,clock),Busy);record(recovery,'R14_CONCURRENT_SUPERVISORS',root)
  root=initialize(base/'expiry',clock());rr=rpc_request(make_key(clock()))
  with Supervisor(root,clock) as s:
   assert s.run('owner',rr)['status']=='COMPLETED';clock.now+=TTL+1;assert s.run('owner',rr)['status']=='EXPIRED';assert s.run('owner',rpc_request(make_key(clock())))['status']=='COMPLETED';clock.now-=TTL+1;assert s.run('owner',rr)['status']=='EXPIRED';assert launches(root)==2;record(results,'I16_TERMINAL_RETENTION_AND_CLOCK_ROLLBACK',root)
  root=initialize(base/'rate',clock())
  with Supervisor(root,clock) as s:
   def fill(c,old,now):c.executemany('INSERT INTO rate VALUES(?,?)',[(uuid.uuid4().hex,now) for _ in range(RATE)]);return True,True
   s.tx(fill);assert s.run('owner',rpc_request(make_key(clock())))['status']=='RATE_LIMIT';assert launches(root)==0;record(recovery,'R15_RATE_LIMIT_SYNTHETIC_LEDGER',root)
  root=initialize(base/'legacy',clock())
  with Supervisor(root,clock) as s:
   x=s.run('owner',rpc_request(None));y=s.run('owner',rpc_request(None));assert x['attempt']!=y['attempt'] and launches(root)==2;record(results,'I20_LEGACY_WITHOUT_KEY_NOT_DEDUPED',root)
  print('IDEMPOTENCY',len(results),'RECOVERY',len(recovery),flush=True)

def main():
 try:run()
 finally:
  for p in children:
   if p.poll() is None:p.kill();p.wait()
  (HERE/'IDEMPOTENCY-TESTS.json').write_text(json.dumps({'scope':'CP71 local trusted subprocess reference, not candidate hosted MCP; counters are observed event markers','results':results,'count':len(results)},indent=2))
  (HERE/'RECOVERY-TESTS.json').write_text(json.dumps({'scope':'Local SQLite and external trust directory; no hosted D1','results':recovery,'count':len(recovery)},indent=2))
  (HERE/'perf-raw.json').write_text(json.dumps(perf,indent=2))
if __name__=='__main__':main()
