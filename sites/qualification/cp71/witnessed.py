"""CP72 reference: external CAS witness for a single trusted Linux host.
No network client, no tokens, no hosted claims. SQLiteWitness is a test double.
External witness must live outside DB/anchor rollback domain; reads must be
linearizable, CAS durable and authorized. It is not a distributed process lock.
"""
import contextlib, sqlite3, json, time, re
from pathlib import Path
from supervisor import Supervisor, Unsafe, Injected, connection, snapshot, signed_read, signed_write, canonical


def committed(s):
    return {'phase':'committed','state':s}

def check_state(s):
    if not isinstance(s,dict) or set(s)!={'identity','epoch','revision','clock','lock_identity','digest_version','digest'}:raise Unsafe('invalid witness state shape')
    if any(type(s[k]) is not int or s[k]<0 for k in ('epoch','revision','clock','digest_version')):raise Unsafe('invalid witness counters')
    for key,pattern in (('identity',r'[a-f0-9]{32}'),('digest',r'[a-f0-9]{64}'),('lock_identity',r'[0-9]+:[0-9]+')):
        if not isinstance(s[key],str) or not re.fullmatch(pattern,s[key]):raise Unsafe('invalid witness identity or digest')
    if s['digest_version']!=2:raise Unsafe('unsupported witness digest version')

def pending(old,new):
    check_state(old);check_state(new)
    if (new['identity']!=old['identity'] or new['revision']!=old['revision']+1
        or new['epoch'] not in (old['epoch'],old['epoch']+1) or new['clock']<old['clock']
        or new['lock_identity']!=old['lock_identity'] or new['digest_version']!=old['digest_version']):
        raise Unsafe('invalid witness transition')
    return {'phase':'pending','previous':old,'next':new}

def check_record(rev,body):
    # Dedicated CAS ledger with immutable initial revision 0; each state change
    # consumes exactly two revisions. Reject re-publishing an old body at a
    # higher CAS revision. Engineering checkpoint revisions are NOT this ledger.
    if type(rev) is not int or rev<0 or not isinstance(body,dict):raise Unsafe('invalid witness record')
    if body.get('phase')=='committed':
        if set(body)!={'phase','state'}:raise Unsafe('invalid committed record')
        check_state(body['state'])
        if rev!=2*body['state']['revision']:raise Unsafe('witness revision/state mismatch')
    elif body.get('phase')=='pending':
        if set(body)!={'phase','previous','next'}:raise Unsafe('invalid pending record')
        if body!=pending(body['previous'],body['next']) or rev!=2*body['previous']['revision']+1:raise Unsafe('witness intent revision mismatch')
    else:raise Unsafe('unknown witness phase')

class SQLiteWitness:
    """Durable CAS test double. Not provider durability or network qualification."""
    def __init__(self,path):self.path=Path(path);self.fault=None
    def provision(self,s):
        if s['revision']!=0 or s['epoch']!=0:raise Unsafe('explicit bootstrap requires fresh state')
        # Exclusive creation; no silent reseeding after loss.
        import os
        fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        with contextlib.closing(connection(self.path)) as c:
            c.execute('CREATE TABLE witness(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,body TEXT NOT NULL)')
            c.execute('INSERT INTO witness VALUES(1,0,?)',(canonical(committed(s)),))
    def read(self):
        if self.fault=='read':raise Unsafe('witness unavailable')
        if not self.path.is_file():raise Unsafe('witness missing')
        try:
            with contextlib.closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True)) as c:
                r=c.execute('SELECT revision,body FROM witness WHERE id=1').fetchone()
                if r is None or type(r[0]) is not int or r[0]<0:raise Unsafe('witness missing or invalid')
                return r[0],json.loads(r[1])
        except (sqlite3.Error,ValueError) as e:raise Unsafe('witness unreadable') from e
    def cas(self,expected,body):
        if self.fault=='before_cas':raise Unsafe('witness write unavailable')
        if not self.path.is_file():raise Unsafe('witness missing')
        with contextlib.closing(connection(self.path)) as c:
            c.execute('BEGIN IMMEDIATE')
            n=c.execute('UPDATE witness SET revision=revision+1,body=? WHERE id=1 AND revision=?',(canonical(body),expected)).rowcount
            if n!=1:c.execute('ROLLBACK');raise Unsafe('witness CAS conflict')
            c.execute('COMMIT')
        if self.fault=='lost_ack':raise Unsafe('witness acknowledgement lost')
        return expected+1

class WitnessedSupervisor(Supervisor):
    def __init__(self,root,witness,clock=time.time):
        self.witness=witness;self.wrev=None;super().__init__(root,clock)
    def advance(self,revision,body):
        check_record(revision+1,body);n=self.witness.cas(revision,body)
        if n!=revision+1 or self.witness.read()!=(n,body):raise Unsafe('unverified witness write')
        return n
    def verify(self,c,resolve=False):
        if self.fd is None or self.poison:raise Unsafe('supervisor not authorized')
        import os
        s=snapshot(c);local=signed_read(self.anchor,self.secret);st=os.fstat(self.fd)
        if st.st_nlink!=1 or s['lock_identity']!=f'{st.st_dev}:{st.st_ino}':raise Unsafe('lock identity changed')
        rev,external=self.witness.read();check_record(rev,external)
        if self.wrev is not None and rev!=self.wrev:raise Unsafe('external witness revision changed during generation')
        # Only exact pending-next may be resolved. Never accept pending-previous.
        if local!=committed(s):
            if not resolve or local.get('phase')!='pending' or local.get('next')!=s or local!=pending(local['previous'],s):raise Unsafe('local anchor mismatch')
        if external!=committed(s):
            if not resolve or external.get('phase')!='pending' or external.get('next')!=s or external!=pending(external['previous'],s):raise Unsafe('stale/foreign DB or ambiguous external commit')
            # Both pending records must agree, not merely share a next digest.
            if local.get('phase')=='pending' and local!=external:raise Unsafe('pending witness mismatch')
            rev=self.advance(rev,committed(s))
        if local!=committed(s):signed_write(self.anchor,self.secret,committed(s))
        if hasattr(self,'current') and s!=self.current:raise Unsafe('state changed during generation')
        self.wrev=rev
        return s
    def tx(self,fn,fault=None):
        with self.mutex,contextlib.closing(connection(self.db)) as c:
            c.execute('BEGIN IMMEDIATE');uncertain=False
            try:
                old=self.verify(c);now=max(old['clock'],int(self.clock()));out,changed=fn(c,old,now)
                if not changed:c.execute('ROLLBACK');return out
                c.execute('UPDATE meta SET revision=revision+1,clock=?',(now,));new=snapshot(c);p=pending(old,new)
                if fault=='before_remote':raise Injected('before witness intent')
                uncertain=True
                n=self.advance(self.wrev,p)
                if fault=='after_remote':raise Injected('remote intent durable; local old')
                signed_write(self.anchor,self.secret,p)
                if fault=='before_commit':raise Injected('both intents durable; local old')
                c.execute('COMMIT')
                if fault=='after_commit':raise Injected('DB committed; witness pending')
                n=self.advance(n,committed(new))
                if fault=='after_finalize':raise Injected('witness committed; local pending')
                signed_write(self.anchor,self.secret,committed(new));self.current=new;self.wrev=n;uncertain=False
                if fault=='lost_ack':raise Injected('completed; response lost')
                return out
            except BaseException:
                if c.in_transaction:c.execute('ROLLBACK')
                if uncertain:self.poison=True
                raise


def restore_witnessed(root,source,witness):
    """Offline exact-current restore under exclusive OS lock + external CAS.
    No remote state change; mismatch/unavailability blocks before replacement.
    A stale witness with rolled-back CAS storage remains outside trust model.
    """
    import fcntl, os, uuid
    from supervisor import Busy, atomic, sha
    root=Path(root);source=Path(source);trust=root/'trust';dst=root/'state.db'
    if source.resolve()==dst.resolve():raise Unsafe('separate restore source required')
    try:fd=os.open(trust/'generation.lock',os.O_RDWR|os.O_NOFOLLOW)
    except OSError as e:raise Unsafe('trusted lock unavailable') from e
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as e:raise Busy('live generation; restore prohibited') from e
        a=signed_read(trust/'anchor.json',(trust/'key').read_bytes())
        rev,external=witness.read();check_record(rev,external)
        if a!=external or a.get('phase')!='committed':raise Unsafe('external/local witness mismatch')
        if any(Path(str(dst)+x).exists() for x in ('-wal','-shm','-journal')):raise Unsafe('database journal present')
        if source.stat().st_size>64*1024*1024:raise Unsafe('backup exceeds reference budget')
        raw=source.read_bytes();tmp=root/('restore-'+uuid.uuid4().hex+'.db');atomic(tmp,raw)
        try:
            with contextlib.closing(sqlite3.connect(tmp.resolve().as_uri()+'?mode=ro',uri=True)) as c:
                if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise Unsafe('backup integrity')
                s=snapshot(c);st=os.fstat(fd)
                if s!=a['state'] or st.st_nlink!=1 or s['lock_identity']!=f'{st.st_dev}:{st.st_ino}':raise Unsafe('stale or foreign backup/lock')
                if c.execute("SELECT count(*) FROM ops WHERE state IN ('RESERVED','RUNNING')").fetchone()[0]:raise Unsafe('backup not quiescent')
            if witness.read()!=(rev,external):raise Unsafe('witness changed during restore')
            os.replace(tmp,dst);dfd=os.open(root,os.O_RDONLY);os.fsync(dfd);os.close(dfd)
            if witness.read()!=(rev,external):raise Unsafe('witness changed after restore; do not resume')
            return {'state':s,'backup_sha256':sha(raw),'witness_revision':rev,'exclusive_lock':True}
        finally:
            if tmp.exists():tmp.unlink()
    finally:os.close(fd)
