"""Focused CP72 regression, no production or network access."""
import contextlib, json, shutil, tempfile, time, sys, os, signal, select, statistics
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from supervisor import *
from witnessed import *
H=Path(__file__).parent
results=[]
def ok(id,**kw):results.append({'id':id,'status':'PASS',**kw});print(id,flush=True)
def reject(fn):
 try:fn()
 except (Unsafe,Busy,Injected):return
 raise AssertionError('unsafe operation accepted')
def fresh(base,label):
 root=initialize(base/label);w=SQLiteWitness(base/(label+'.witness.db'))
 with contextlib.closing(connection(root/'state.db')) as c:w.provision(snapshot(c))
 return root,w

def main():
 with tempfile.TemporaryDirectory() as d:
  base=Path(d);root,w=fresh(base,'joint');raw=rpc_request(make_key());anchor=root/'trust/anchor.json';old_anchor=anchor.read_bytes()
  with WitnessedSupervisor(root,w) as s:
   old=s.backup(base/'old.db');first=s.run('owner',raw);assert first['status']=='COMPLETED';new=s.backup(base/'new.db');new_anchor=anchor.read_bytes()
   assert s.run('owner',raw)['replay'];assert launches(root)==1
  assert old['epoch']==new['epoch'] and new['revision']==old['revision']+3
  shutil.copyfile(base/'old.db',root/'state.db');anchor.write_bytes(old_anchor)
  with Supervisor(root) as s:assert s.current==old
  reject(lambda:WitnessedSupervisor(root,w));assert launches(root)==1
  ok('W01_JOINT_DB_HMAC_ROLLBACK_REJECTED',old=old,new=new,wasm_calls=1)
  # Restore exact witnessed state under quiescence. CP71 restore helper alone is
  # insufficient against joint rollback; witness verifies before resuming.
  reject(lambda:restore_witnessed(root,base/'old.db',w));assert launches(root)==1
  anchor.write_bytes(new_anchor);res=restore_witnessed(root,base/'new.db',w);assert res['state']==new
  with WitnessedSupervisor(root,w) as s:
   assert s.run('owner',raw)['replay'];assert launches(root)==1
  ok('W02_EXACT_STATE_REPLAY',wasm_calls=1)
  r,b=w.read();reject(lambda:w.cas(r-1,b));assert w.read()==(r,b);ok('W03_STALE_CAS_REJECTED',revision=r)
  # Even a successful CAS with stale body at a new revision fails on boot.
  w.cas(r,committed(old));shutil.copyfile(base/'old.db',root/'state.db');anchor.write_bytes(old_anchor)
  reject(lambda:WitnessedSupervisor(root,w));ok('W11_OLD_BODY_NEW_CAS_REVISION_REJECTED')
  # Separate per-fault test roots; no uncertainty resolved by TTL.
  for fault,allowed,rev in [('before_remote',True,0),('after_remote',False,0),('before_commit',False,0),('after_commit',True,1),('after_finalize',True,1),('lost_ack',True,1)]:
   root,w=fresh(base,fault);raw=rpc_request(make_key())
   with WitnessedSupervisor(root,w) as s:reject(lambda:s.admit('owner',raw,fault=fault))
   if allowed:
    with WitnessedSupervisor(root,w) as s:
     assert s.current['revision']==rev;assert w.read()[1]==committed(s.current)
     if rev:assert s.admit('owner',raw)['status']=='RESERVED';assert launches(root)==0
   else:reject(lambda:WitnessedSupervisor(root,w))
   ok('W04_'+fault.upper(),restart_allowed=allowed,wasm_calls=launches(root))
  root,w=fresh(base,'lost-remote-ack')
  with WitnessedSupervisor(root,w) as s:
   w.fault='lost_ack';reject(lambda:s.admit('owner',rpc_request(make_key())))
  w.fault=None;reject(lambda:WitnessedSupervisor(root,w));ok('W05_REMOTE_INTENT_ACK_LOSS_FAIL_CLOSED')
  root,w=fresh(base,'remote-read')
  with WitnessedSupervisor(root,w) as s:
   w.fault='read';reject(lambda:s.run('owner',rpc_request(make_key())));assert launches(root)==0
  w.fault=None;ok('W06_REMOTE_UNAVAILABLE_NO_EXECUTION')
  root,w=fresh(base,'concurrent')
  with WitnessedSupervisor(root,w) as s:
   raw=rpc_request(make_key())
   with ThreadPoolExecutor(8) as pool:rs=list(pool.map(lambda i:s.run('owner',raw),range(8)))
   assert sum(x['status']=='COMPLETED' and not x['replay'] for x in rs)==1;assert launches(root)==1
   assert s.run('owner',raw)['replay']
  ok('W07_EIGHT_CONCURRENT_ONE_WASM',wasm_calls=1,statuses=[x['status'] for x in rs])
  root,w=fresh(base,'four')
  with WitnessedSupervisor(root,w) as s:
   raw=[rpc_request(make_key()) for _ in range(5)];aa=[s.admit('owner',x) for x in raw];assert [a['status'] for a in aa]==['ADMITTED']*4+['BUSY'];assert all(s.activate(a) for a in aa[:4])
  # No process was started in this particular cut. Reacquire exclusive OS lock.
  with WitnessedSupervisor(root,w) as s:
   assert s.recover()==4;assert all(s.admit('owner',x)['status']=='ABORTED' for x in raw[:4]);assert s.run('owner',raw[4])['status']=='COMPLETED';assert launches(root)==1
  ok('W08_FOUR_RESERVED_RUNNING_RECOVERY',wasm_calls=1,scope='crash cut before spawn, physical process recovery previously CP70/71')
  root,w=fresh(base,'missing');w.path.unlink();reject(lambda:WitnessedSupervisor(root,w));assert not w.path.exists();ok('W09_MISSING_WITNESS_NO_AUTO_RESEED')
  root,w=fresh(base,'foreign');root2,w2=fresh(base,'foreign2');reject(lambda:WitnessedSupervisor(root,w2));ok('W10_FOREIGN_WITNESS_REJECTED')
  root,w=fresh(base,'terminal-failure')
  raw=rpc_request(make_key())
  with WitnessedSupervisor(root,w) as s:
   a=s.admit('owner',raw);assert s.activate(a);p,_=s.spawn(a,raw);w.fault='before_cas';reject(lambda:s.finish(a,p,raw));assert p.poll()==0;assert launches(root)==1
  w.fault=None
  with WitnessedSupervisor(root,w) as s:
   assert s.recover()==1;assert s.run('owner',raw)['status']=='ABORTED';assert launches(root)==1
  ok('W12_TERMINAL_WITNESS_FAILURE_ABORT_WITHOUT_REPLAY',wasm_calls=1)
  root,w=fresh(base,'finalize-ack');raw=rpc_request(make_key())
  with WitnessedSupervisor(root,w) as s:
   original=w.cas
   def lose_finalize(expected,body):
    n=original(expected,body)
    if body.get('phase')=='committed':raise Unsafe('finalize ack lost')
    return n
   w.cas=lose_finalize;reject(lambda:s.admit('owner',raw));w.cas=original
  with WitnessedSupervisor(root,w) as s:assert s.admit('owner',raw)['status']=='RESERVED';assert launches(root)==0
  ok('W13_FINALIZE_ACK_LOSS_RECOVERS_COMMITTED_DB')
  root,w=fresh(base,'live-four')
  from qualify import start_hold
  s=WitnessedSupervisor(root,w);jobs=[]
  try:
   for _ in range(4):jobs.append(start_hold(s,make_key()))
   assert launches(root,'wasm_enter')==4
   assert s.run('owner',rpc_request(make_key()))['status']=='BUSY'
   assert s.run('owner',rpc_request(jobs[0][0]['key']))['status']=='RUNNING'
   s.close();reject(lambda:WitnessedSupervisor(root,w))
   for a,p,l in jobs:
    fd=os.pidfd_open(p.pid)
    try:
     poll=select.poll();poll.register(fd,select.POLLIN);signal.pidfd_send_signal(fd,signal.SIGKILL);assert poll.poll(5000);assert p.wait()==-9
    finally:os.close(fd);p.stdout.close()
   with WitnessedSupervisor(root,w) as s:
    assert s.recover()==4;assert all(s.run('owner',rpc_request(a['key']))['status']=='ABORTED' for a,p,l in jobs);assert launches(root)==0
    with ThreadPoolExecutor(4) as pool:out=list(pool.map(lambda _:s.run('owner',rpc_request(make_key())),range(4)))
    assert all(x['status']=='COMPLETED' for x in out);assert launches(root)==4
   ok('W14_FOUR_LIVE_CHILDREN_WITNESS_AND_OS_LOCK',wasm_entries_old=4,old_child_exit_confirmed=True,new_wasm_calls=4,scope='instrumented hold at WASM boundary before actual call; actual four replacement WASM calls')
  finally:
   s.close()
   for a,p,l in jobs:
    if p.poll() is None:p.kill();p.wait()
    if p.stdout and not p.stdout.closed:p.stdout.close()
  root,w=fresh(base,'corrupt-witness');r,b=w.read();w.cas(r,{'phase':'committed','state':{}});reject(lambda:WitnessedSupervisor(root,w));ok('W15_MALFORMED_WITNESS_REJECTED')
  root,w=fresh(base,'bench');samples=[];baseline=[]
  with WitnessedSupervisor(root,w) as s:
   for _ in range(60):
    t=time.perf_counter_ns()
    with contextlib.closing(connection(s.db)) as c:s.verify(c)
    samples.append((time.perf_counter_ns()-t)/1e6)
  with Supervisor(root) as s:
   for _ in range(60):
    t=time.perf_counter_ns()
    with contextlib.closing(connection(s.db)) as c:s.verify(c)
    baseline.append((time.perf_counter_ns()-t)/1e6)
  # Joint rollback including external witness is explicitly outside trust model.
  (H/'WITNESS-TESTS.json').write_text(json.dumps({'scope':'Local reference; separate SQLite CAS test double; not hosted','results':results,'count_pass':len(results),'limitations':['External witness itself rolled back or compromised: not detectable','Single trusted Linux host only; not distributed process isolation','No runtime connector to Pro, no hosted qualification'],'local_verify_ms':samples,'baseline_verify_ms':baseline},indent=2))
  print('PASS',len(results))
if __name__=='__main__':main()
