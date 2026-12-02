"""CP71 local reference, trusted owner-only process API, no server or network.
Single-generation inherited OS lock + external authenticated monotonic commit
anchor. Deliberately fail closed on ambiguous commit or missing trust state.
SQLite is NOT hosted D1. Never point at production data.
"""
import contextlib,fcntl,hashlib,hmac,json,math,os,re,secrets,sqlite3,subprocess,threading,time,uuid
from pathlib import Path
from numeric import parse,transform,D,ContractError
HERE=Path(__file__).resolve().parent
MAX_ACTIVE=4; RATE=160; WINDOW=60; TTL=600; MAX_RESULT=384*1024; MAX_STORAGE=32*1024*1024; MAX_ROWS=2048
class Unsafe(RuntimeError):pass
class Busy(RuntimeError):pass
class Injected(RuntimeError):pass

def canonical(v):return json.dumps(v,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)
def sha(b):return hashlib.sha256(b).hexdigest()
def atomic(path,b):
 tmp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
 try:
  fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'wb') as f:f.write(b);f.flush();os.fsync(f.fileno())
  os.replace(tmp,path);fd=os.open(path.parent,os.O_RDONLY);os.fsync(fd);os.close(fd)
 finally:
  if tmp.exists():tmp.unlink()
def encode(v):
 # Conservatively distinguish number representations including signed decimal zero.
 if v is None or isinstance(v,(str,bool)):return ['scalar',v]
 if isinstance(v,int):return ['int',str(v)]
 if isinstance(v,D):return ['decimal',str(v)]
 if isinstance(v,list):return ['array',[encode(x) for x in v]]
 if isinstance(v,dict):return ['object',[[k,encode(v[k])] for k in sorted(v)]]
 raise Unsafe('unsupported input')
def make_key(now=None):return f'v1.{int(time.time() if now is None else now)}.{uuid.uuid4().hex}'
def rpc_request(key,args=None,rpc='rpc',session='unused',contract='legacy',name='math_calculate'):
 meta={'execution-guard/idempotency-key':key,'execution-guard/numeric-contract':contract} if key else {'execution-guard/numeric-contract':contract}
 return canonical({'jsonrpc':'2.0','id':rpc,'method':'tools/call','params':{'name':name,'arguments':args if args is not None else {'operation':'multiply','a':999999999999,'b':999999999999},'_meta':meta}})

def request_info(raw):
 if len(raw.encode())>131072:raise Unsafe('request size')
 p=parse(raw);params=p['params'];meta=params.get('_meta',{})
 if set(p)!={'jsonrpc','id','method','params'} or set(params)-{'name','arguments','_meta'}:raise Unsafe('unexpected RPC field')
 if p.get('jsonrpc')!='2.0' or p.get('method')!='tools/call' or type(p.get('id')) not in (str,int) or isinstance(p.get('id'),int) and abs(p['id'])>2**53-1 or isinstance(p.get('id'),str) and len(p['id'])>256:raise Unsafe('invalid transport')
 if not isinstance(params.get('name'),str) or not isinstance(params.get('arguments',{}),dict) or not isinstance(meta,dict):raise Unsafe('invalid params')
 # Only local reference extensions; unknown metadata cannot affect fingerprint silently.
 if set(meta)-{'execution-guard/idempotency-key','execution-guard/numeric-contract'}:raise Unsafe('unsupported reference metadata')
 mode=meta.get('execution-guard/numeric-contract','legacy')
 if mode not in ('legacy','exact-v2') or mode=='exact-v2' and params['name']!='math_calculate':raise Unsafe('unsupported contract')
 key=meta.get('execution-guard/idempotency-key')
 if key is not None and (not isinstance(key,str) or not re.fullmatch(r'v1\.[0-9]{1,12}\.[a-f0-9]{32}',key)):raise Unsafe('invalid key')
 fp=sha(canonical(['CP69',params['name'],encode(params.get('arguments',{})),mode]).encode())
 return p,key,mode,fp

def connection(db):
 c=sqlite3.connect(db,timeout=5,isolation_level=None);c.execute('PRAGMA synchronous=FULL');c.execute('PRAGMA journal_mode=DELETE');return c

def snapshot(c):
 meta=c.execute('SELECT identity,epoch,revision,clock,lock_identity FROM meta').fetchone()
 schema=c.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
 # Hash every retained byte, but avoid building an escaped copy of the full cache.
 h=hashlib.sha256(b'CP71-state-v2\0')
 def feed(v):
  b=canonical(v).encode();h.update(len(b).to_bytes(8,'big'));h.update(b)
 feed(meta);feed(schema);feed('ops')
 for row in c.execute('SELECT subject,opkey,fingerprint,attempt,fence,epoch,state,expires,receipt,CAST(body AS BLOB),reason,proof,typeof(body) FROM ops ORDER BY subject,opkey'):
  r=list(row);body=r[9]
  if body is not None:
   if r[-1]!='text':raise Unsafe('unexpected body storage type')
   r[9]={'sha256':sha(body),'bytes':len(body)}
  feed(r)
 feed('rate')
 for row in c.execute('SELECT * FROM rate ORDER BY attempt'):feed(row)
 return {'identity':meta[0],'epoch':meta[1],'revision':meta[2],'clock':meta[3],'lock_identity':meta[4],'digest_version':2,'digest':h.hexdigest()}

def signed_write(path,secret,body):atomic(path,canonical({'body':body,'mac':hmac.new(secret,canonical(body).encode(),hashlib.sha256).hexdigest()}).encode())
def signed_read(path,secret):
 try:
  v=json.loads(path.read_text());body=v['body'];mac=hmac.new(secret,canonical(body).encode(),hashlib.sha256).hexdigest()
  if not hmac.compare_digest(mac,v['mac']):raise Unsafe('anchor authentication failed')
  return body
 except (OSError,ValueError,KeyError,TypeError) as e:raise Unsafe('anchor unavailable or corrupt') from e

def initialize(root,now=None):
 root=Path(root);root.mkdir(mode=0o700);trust=root/'trust';trust.mkdir(mode=0o700);(root/'logs').mkdir(mode=0o700);secret=secrets.token_bytes(32);atomic(trust/'key',secret);atomic(trust/'generation.lock',b'')
 with contextlib.closing(connection(root/'state.db')) as c:
  c.executescript('''CREATE TABLE meta(identity TEXT PRIMARY KEY,epoch INTEGER NOT NULL,revision INTEGER NOT NULL,clock INTEGER NOT NULL,lock_identity TEXT NOT NULL);
 CREATE TABLE ops(subject TEXT NOT NULL,opkey TEXT NOT NULL,fingerprint TEXT NOT NULL,attempt TEXT UNIQUE NOT NULL,fence TEXT NOT NULL,epoch INTEGER NOT NULL,state TEXT NOT NULL CHECK(state IN ('RESERVED','RUNNING','COMPLETED','FAILED','ABORTED','CANCELLED')),expires INTEGER NOT NULL,receipt TEXT,body TEXT,reason TEXT,proof TEXT,PRIMARY KEY(subject,opkey));
 CREATE TABLE rate(attempt TEXT PRIMARY KEY,started INTEGER NOT NULL);
 CREATE INDEX active_idx ON ops(state);CREATE INDEX expiry_idx ON ops(expires);''');st=(trust/'generation.lock').stat();c.execute('INSERT INTO meta VALUES(?,0,0,?,?)',(uuid.uuid4().hex,int(time.time() if now is None else now),f'{st.st_dev}:{st.st_ino}'));s=snapshot(c)
 signed_write(trust/'anchor.json',secret,{'phase':'committed','state':s});return root

class Supervisor:
 def __init__(self,root,clock=time.time):
  self.root=Path(root);self.db=self.root/'state.db';self.trust=self.root/'trust';self.anchor=self.trust/'anchor.json';self.clock=clock;self.mutex=threading.RLock();self.children={};self.child_raw={};self.ever_spawned=False;self.fd=None;self.poison=False
  # Lock inode is outside backup domain; never unlink/replace. Only trusted owner can write trust directory.
  try:fd=os.open(self.trust/'generation.lock',os.O_RDWR|os.O_NOFOLLOW)
  except OSError as e:raise Unsafe('trusted generation lock missing or inaccessible') from e
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:os.close(fd);raise Busy('previous generation still live')
  self.fd=fd
  try:
   self.secret=(self.trust/'key').read_bytes()
   if len(self.secret)!=32:raise Unsafe('invalid trusted key')
   with contextlib.closing(connection(self.db)) as c:self.current=self.verify(c,resolve=True)
  except BaseException:self.close();raise
 def verify(self,c,resolve=False):
  if self.fd is None or self.poison:raise Unsafe('supervisor not authorized')
  a=signed_read(self.anchor,self.secret);s=snapshot(c)
  st=os.fstat(self.fd)
  if st.st_nlink!=1 or s['lock_identity']!=f'{st.st_dev}:{st.st_ino}':raise Unsafe('generation lock inode changed')
  if a.get('phase')=='pending':
   # Old state could be a committed DB later rolled back. Never auto-accept it.
   if resolve and s==a.get('next'):
    signed_write(self.anchor,self.secret,{'phase':'committed','state':s});return s
   raise Unsafe('ambiguous commit or stale snapshot; fail closed')
  if a.get('phase')!='committed' or a.get('state')!=s:raise Unsafe('stale or foreign database')
  if hasattr(self,'current') and s!=self.current:raise Unsafe('external state changed during generation')
  return s
 def tx(self,fn,fault=None):
  with self.mutex,contextlib.closing(connection(self.db)) as c:
   c.execute('BEGIN IMMEDIATE');pending=False
   try:
    old=self.verify(c);now=max(old['clock'],int(self.clock()));out,changed=fn(c,old,now)
    if not changed:c.execute('ROLLBACK');return out
    c.execute('UPDATE meta SET revision=revision+1,clock=?',(now,));new=snapshot(c)
    if fault=='before_anchor':raise Injected('before anchor')
    pending=True;signed_write(self.anchor,self.secret,{'phase':'pending','previous':old,'next':new})
    if fault=='before_commit':raise Injected('after anchor before commit')
    c.execute('COMMIT')
    if fault=='after_commit':raise Injected('after commit before anchor finalization')
    signed_write(self.anchor,self.secret,{'phase':'committed','state':new});self.current=new;pending=False
    if fault=='lost_ack':raise Injected('committed; response lost')
    return out
   except BaseException:
    if c.in_transaction:c.execute('ROLLBACK')
    if pending:self.poison=True
    raise
 def recover(self):
  # Exclusive inherited lock proves previous trusted processes have exited.
  # No process from THIS generation may still be alive or start during rotation.
  with self.mutex:
   if self.ever_spawned:raise Unsafe('cannot rotate after spawning children until restart')
   def f(c,old,now):
    rows=c.execute("SELECT attempt,fence,epoch,state FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchall()
    for attempt,fence,epoch,state in rows:
     if epoch!=old['epoch']:raise Unsafe('inconsistent active generation')
     receipt=uuid.uuid4().hex;proof=canonical({'receipt':receipt,'kind':'exclusive_generation_lock','attempt':attempt,'epoch':epoch,'fence_sha256':sha(fence.encode()),'previous_state':state,'observed_at':now})
     c.execute("UPDATE ops SET state='ABORTED',receipt=?,reason='previous process generation terminated',proof=? WHERE attempt=? AND fence=? AND epoch=? AND state=?",(receipt,proof,attempt,fence,epoch,state))
    c.execute('UPDATE meta SET epoch=epoch+1');return len(rows),True
   return self.tx(f)
 def admit(self,subject,raw,fault=None):
  if not isinstance(subject,str) or not subject or len(subject)>256:raise Unsafe('trusted subject required')
  p,key,mode,fp=request_info(raw)
  def f(c,old,now):
   effective=key or make_key(now);issued=int(effective.split('.')[1]);expiry=issued+TTL
   if issued>now+5 or expiry<=now:return {'status':'EXPIRED'},now>old['clock']
   row=c.execute('SELECT fingerprint,attempt,fence,epoch,state,receipt,body,reason,proof FROM ops WHERE subject=? AND opkey=?',(subject,effective)).fetchone()
   if row:
    if row[0]!=fp:return {'status':'CONFLICT'},False
    out={'status':row[4],'attempt':row[1],'receipt':row[5],'replay':True,'reason':row[7],'proof':json.loads(row[8]) if row[8] else None}
    if row[6] is not None:
     if out['proof']['response_sha256']!=sha(row[6].encode()):raise Unsafe('response receipt mismatch')
     out['wire']=replace_id(row[6],p['id'])
    return out,False
   active=c.execute("SELECT count(*) FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchone()[0]
   if active>=MAX_ACTIVE:return {'status':'BUSY'},False
   rate=c.execute('SELECT count(*) FROM rate WHERE started>?',(now-WINDOW,)).fetchone()[0]
   if rate>=RATE:return {'status':'RATE_LIMIT'},False
   # Prune terminal rows only, and persist high-water clock before allowing reuse.
   c.execute("DELETE FROM ops WHERE expires<=? AND state NOT IN ('RESERVED','RUNNING')",(now,));c.execute('DELETE FROM rate WHERE started<=?',(now-WINDOW,))
   rows,size=c.execute('SELECT count(*),coalesce(sum(length(CAST(body AS BLOB))),0) FROM ops').fetchone()
   if rows>=MAX_ROWS or size+(active+1)*MAX_RESULT>MAX_STORAGE:return {'status':'STORAGE_LIMIT'},True
   a=uuid.uuid4().hex;t=secrets.token_hex(32);c.execute('INSERT INTO ops VALUES(?,?,?,?,?,?,\'RESERVED\',?,NULL,NULL,NULL,NULL)',(subject,effective,fp,a,t,old['epoch'],expiry));c.execute('INSERT INTO rate VALUES(?,?)',(a,now))
   return {'status':'ADMITTED','attempt':a,'fence':t,'epoch':old['epoch'],'key':effective,'replay':False},True
  return self.tx(f,fault)
 def activate(self,a,fault=None):
  def f(c,old,now):
   n=c.execute("UPDATE ops SET state='RUNNING' WHERE attempt=? AND fence=? AND epoch=? AND state='RESERVED' AND epoch=?",(a['attempt'],a['fence'],a['epoch'],old['epoch'])).rowcount
   return bool(n),bool(n)
  return self.tx(f,fault)
 def terminal(self,a,status,wire=None,reason=None,fault=None):
  # Only the supervisor's run path calls this after actual process exit or no spawn.
  # Tokens alone are not authorization to release a live process.
  with self.mutex:
   child=self.children.get(a['attempt'])
   if child is None or child.poll() is None:raise Unsafe('no observed process termination')
   if status not in ('COMPLETED','FAILED','ABORTED'):raise Unsafe('invalid terminal')
   body=strip_id(wire) if wire is not None else None
   if body is not None and len(body.encode())>MAX_RESULT:status='FAILED';body=None;wire=None;reason='response exceeds retention limit'
   receipt=uuid.uuid4().hex
   def f(c,old,now):
    proof={'receipt':receipt,'kind':'joined_process','attempt':a['attempt'],'epoch':a['epoch'],'pid':child.pid,'exit_code':child.returncode,'fence_sha256':sha(a['fence'].encode()),'response_sha256':sha(body.encode()) if body else None,'observed_at':now}
    n=c.execute("UPDATE ops SET state=?,receipt=?,body=?,reason=?,proof=? WHERE attempt=? AND fence=? AND epoch=? AND state='RUNNING' AND epoch=?",(status,receipt,body,reason,canonical(proof),a['attempt'],a['fence'],a['epoch'],old['epoch'])).rowcount
    return {'status':status,'attempt':a['attempt'],'receipt':receipt,'proof':proof,'wire':wire,'replay':False} if n else {'status':'STALE'},bool(n)
   out=self.tx(f,fault)
   if out['status']!='STALE':self.children.pop(a['attempt'],None);self.child_raw.pop(a['attempt'],None)
   return out
 def spawn(self,a,raw,mode='normal'):
  with self.mutex:
   if self.fd is None or self.poison:raise Unsafe('closed generation')
   if a['attempt'] in self.children:raise Unsafe('attempt already spawned')
   # Recheck persisted running state and authoritative anchor immediately before spawning.
   with contextlib.closing(connection(self.db)) as c:
    self.verify(c);r=c.execute('SELECT fence,epoch,state,fingerprint,opkey FROM ops WHERE attempt=?',(a['attempt'],)).fetchone()
    _,key,_,fp=request_info(raw)
    if not r or r[:3]!=(a['fence'],a['epoch'],'RUNNING') or r[3]!=fp or key is not None and r[4]!=key:raise Unsafe('attempt/request binding mismatch')
   log=self.root/'logs'/f'{a["attempt"]}.jsonl';err=log.with_suffix('.stderr')
   with err.open('wb') as e:p=subprocess.Popen(['node',str(HERE/'wasm-child.mjs'),str(self.fd),str(log),mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=e,pass_fds=(self.fd,))
   self.children[a['attempt']]=p;self.child_raw[a['attempt']]=sha(raw.encode());self.ever_spawned=True;return p,log
 def validate_wire(self,raw,wire):
  # The negotiated gateway overrides this before terminal commit.
  return None
 def finish(self,a,p,raw,timeout=30,fault=None):
  if self.children.get(a['attempt']) is not p or self.child_raw.get(a['attempt'])!=sha(raw.encode()):raise Unsafe('child/request binding mismatch')
  try:out,_=p.communicate(raw.encode(),timeout=timeout)
  except subprocess.TimeoutExpired:p.kill();p.communicate();return self.terminal(a,'ABORTED',reason='process killed and joined',fault=fault)
  if p.returncode!=0:return self.terminal(a,'ABORTED',reason=f'process exit {p.returncode}',fault=fault)
  try:
   reply=json.loads(out);wire=reply['wire'];req,_,mode,_=request_info(raw)
   if mode=='exact-v2':wire=transform(wire,req)
   self.validate_wire(raw,wire)
   parsed=parse(wire);status='FAILED' if reply['status']!=200 or 'error' in parsed or parsed.get('result',{}).get('isError') else 'COMPLETED'
  except Exception:return self.terminal(a,'FAILED',reason='invalid computation response',fault=fault)
  return self.terminal(a,status,wire=wire,fault=fault)
 def run(self,subject,raw,mode='normal',fault=None):
  a=self.admit(subject,raw)
  if a['status']!='ADMITTED':return a
  if not self.activate(a):raise Unsafe('activation rejected')
  p,_=self.spawn(a,raw,mode);return self.finish(a,p,raw,fault=fault)
 def backup(self,dest):
  with self.mutex,contextlib.closing(connection(self.db)) as c:
   state=self.verify(c)
   if c.execute("SELECT count(*) FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchone()[0]:raise Unsafe('quiescence required')
   with contextlib.closing(sqlite3.connect(dest)) as dst:
    c.backup(dst)
    if dst.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or snapshot(dst)!=state:raise Unsafe('backup integrity or freshness mismatch')
   return state
 def close(self):
  with self.mutex:
   # No LOCK_UN: inherited file description remains held by live child.
   if self.fd is not None:os.close(self.fd);self.fd=None
 def __enter__(self):return self
 def __exit__(self,*args):self.close()

def strip_id(wire):
 # Keep legacy wide lexemes exactly as received. Only replace top-level id using
 # a dedicated wrapper with raw response body; never normalize numeric payload.
 p=parse(wire);ident=p['id']
 # Node JSON.stringify may emit non-ASCII; parse top-level ID with raw_decode.
 m=re.match(r'^\{"jsonrpc":"2\.0","id":',wire)
 if not m:raise Unsafe('unexpected RPC wire envelope')
 val,end=json.JSONDecoder().raw_decode(wire,m.end())
 if val!=ident or wire[end]!=',':raise Unsafe('wire id mismatch')
 return wire[end+1:]
def replace_id(body,id):return '{"jsonrpc":"2.0","id":'+json.dumps(id,ensure_ascii=True,separators=(',',':'))+','+body

def launches(root,phase='wasm_call_begin'):
 return sum(1 for f in (Path(root)/'logs').glob('*.jsonl') for line in f.read_text().splitlines() if json.loads(line)['phase']==phase)

def restore_backup(root,source):
 """Offline atomic restore of the exact latest witnessed quiescent snapshot.
 The trust domain, including the lock inode, is never restored with the DB.
 No recovery of older revisions or ambiguous pending-old commits is authorized.
 """
 root=Path(root);source=Path(source);trust=root/'trust';dst=root/'state.db'
 if source.resolve()==dst.resolve():raise Unsafe('restore source must be separate')
 try:fd=os.open(trust/'generation.lock',os.O_RDWR|os.O_NOFOLLOW)
 except OSError as e:raise Unsafe('trusted lock unavailable') from e
 try:
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError as e:raise Busy('live generation; restore prohibited') from e
  key=(trust/'key').read_bytes();a=signed_read(trust/'anchor.json',key)
  if a.get('phase')!='committed':raise Unsafe('ambiguous commit; restore prohibited')
  # Refuse hot journals: neither remove nor substitute SQLite recovery state.
  if any(Path(str(dst)+suffix).exists() for suffix in ('-wal','-shm','-journal')):raise Unsafe('database journal present')
  if source.stat().st_size>64*1024*1024:raise Unsafe('backup exceeds reference budget')
  raw=source.read_bytes();tmp=root/('restore-'+uuid.uuid4().hex+'.db');atomic(tmp,raw)
  try:
   with contextlib.closing(sqlite3.connect(f'{tmp.resolve().as_uri()}?mode=ro',uri=True)) as c:
    if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise Unsafe('backup integrity')
    s=snapshot(c)
    st=os.fstat(fd)
    if s!=a['state'] or st.st_nlink!=1 or s['lock_identity']!=f'{st.st_dev}:{st.st_ino}':raise Unsafe('stale or foreign backup/lock')
    if c.execute("SELECT count(*) FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchone()[0]:raise Unsafe('backup not quiescent')
   os.replace(tmp,dst);dfd=os.open(root,os.O_RDONLY);os.fsync(dfd);os.close(dfd)
   return {'state':s,'backup_sha256':sha(raw),'exclusive_lock':True}
  finally:
   if tmp.exists():tmp.unlink()
 finally:os.close(fd)
