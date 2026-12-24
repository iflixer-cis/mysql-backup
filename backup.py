#!/usr/bin/python3
import sys,os,subprocess as sp,datetime as dt,json,re,hashlib,time,tempfile,shlex,fcntl,shutil
from pathlib import Path
os.umask(0o077)
os.chdir('/')
state=Path('/var/lib/cis-backup')
base='b2:flix-cis-backup/mysql/pv-01-vm-cis/'
cfg='/etc/mysql-backup/'
dbs=['cis_dle','cis_dle_ua','cis_telegram']
mode=sys.argv[1]
lock=open(state/(mode+'.lock'),'w')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
def save(p,v):
 t=p.with_suffix('.tmp')
 t.write_text(str(v));t.replace(p)
def query(q):
 return sp.check_output(['mysql','-NBr'],input=q.encode()).decode().strip()
def pipeline(s,out,data=None):
 with open(out,'wb') as f: sp.run(['bash','-eo','pipefail','-c',s+' | zstd -T1 -3 -q | age -R '+cfg+'recipient'],stdout=f,input=data,check=True)
def upload(p,remote):
 r=['rclone','--config',cfg+'rclone.conf','--retries','4','--transfers','2']
 sp.run(r+['copyto','--immutable',str(p),base+remote],check=True)
 expected=hashlib.file_digest(p.open('rb'),'sha1').hexdigest()
 got=sp.check_output(r+['sha1sum',base+remote]).decode().split()
 if not got or got[0]!=expected: raise ValueError('B2 checksum mismatch '+remote)
 print('verified',remote,p.stat().st_size,flush=True)
def publish(path,files,meta):
 meta['sha256']={p.name:hashlib.file_digest(p.open('rb'),'sha256').hexdigest() for p in files}
 for p in files: upload(p,path+'/'+p.name)
 m=work/'manifest.json';m.write_text(json.dumps(meta,sort_keys=True,indent=2))
 upload(m,path+'/manifest.json')
def full():
 if shutil.disk_usage(work).free<15*1024**3: raise RuntimeError('disk space')
 tier='monthly' if now.day==1 else 'weekly' if now.weekday()==6 else 'daily'
 path=tier+'/'+now.strftime('%Y%m%dT%H%M%SZ')
 db=work/'databases.sql.zst.age';users=work/'users.sql.zst.age'
 names=query("SELECT CONCAT(QUOTE(user),'@',QUOTE(host)) FROM mysql.user WHERE user NOT IN ('mysql.infoschema','mysql.session','mysql.sys','debian-sys-maint','root','cisbackup') ORDER BY user,host").splitlines()
 statements=query('SET SESSION print_identified_with_as_hex=ON;\n'+'\n'.join('SHOW CREATE USER '+n+';' for n in names)+'\n'+'\n'.join('SHOW GRANTS FOR '+n+';' for n in names))
 pipeline('cat',users,(';\n'.join(statements.splitlines())+';\n').encode())
 # Pass the dump header through without storing any SQL in plaintext.
 helper="""import sys,shutil,re
a=sys.stdin.buffer
b=sys.stdout.buffer
h=a.read(8192)
pos=re.search(rb"SOURCE_LOG_FILE='(binlog[.]\\d+)', SOURCE_LOG_POS=(\\d+)",h)
if not pos: raise ValueError('missing coordinates')
with open(sys.argv[1],'wb') as f: f.write(pos[0])
b.write(h)
shutil.copyfileobj(a,b,1048576)"""
 pipeline("runuser -u cisbackup -- mysqldump --no-defaults -ucisbackup --single-transaction --quick --hex-blob --source-data=2 --set-gtid-purged=OFF --no-tablespaces --routines --events --triggers --databases cis_dle cis_dle_ua cis_telegram | python3 -c "+shlex.quote(helper)+" "+str(work/'header'),db)
 header=(work/'header').read_bytes()
 m=re.search(rb"SOURCE_LOG_FILE='(binlog[.]\d+)', SOURCE_LOG_POS=(\d+)",header)
 if not m: raise ValueError('no binlog coordinates')
 (work/'header').unlink()
 if db.stat().st_size<100000000: raise ValueError('unexpectedly small dump')
 tables=query("SELECT table_schema,count(*) FROM information_schema.tables WHERE table_schema IN ('cis_dle','cis_dle_ua','cis_telegram') GROUP BY 1")
 publish(path,[db,users],dict(meta,databases=dbs,tables=dict(x.split('\t') for x in tables.splitlines()),users=len(names),file=m[1].decode(),position=int(m[2])))
 save(state/'latest',path)
 save(state/'size',db.stat().st_size)
def logs():
 cursor=state/'next'
 if not cursor.exists(): raise ValueError('missing cursor')
 first=int(cursor.read_text())
 query('FLUSH BINARY LOGS')
 names=[x.split()[0] for x in query('SHOW BINARY LOGS').splitlines()]
 last=int(names[-1].split('.')[1])
 if first>=last: raise ValueError('unexpected binlog sequence')
 for i in range(first,last):
  name='binlog.%06d'%i
  if name not in names[:-1]: raise ValueError('missing '+name)
  src='/var/lib/mysql/'+name
  sp.run(['mysqlbinlog','--verify-binlog-checksum',src],stdout=sp.DEVNULL,check=True)
  d=state/(name+'.zst.age')
  if not d.exists():
   pipeline('cat '+src,work/d.name);shutil.move(work/d.name,d)
  path='binlog/'+uuid+'/'+name
  # Persist encrypted bytes through retries, including a failed manifest upload.
  publish(path,[d],dict(uuid=uuid,file=name))
  save(cursor,i+1);d.unlink()
now=dt.datetime.now(dt.timezone.utc)
uuid,version=query('SELECT @@server_uuid,@@version').split('\t')
if uuid!='0bb6d995-ff97-11f1-84e4-5254006a530c':raise ValueError('wrong instance')
meta=dict(uuid=uuid,version=version,started=now.isoformat())
with tempfile.TemporaryDirectory(dir='/var/backups/mysql') as tmp:
 work=Path(tmp)
 {'full':full,'binlog':logs}[mode]()
 save(state/(mode+'.ok'),int(time.time()))
