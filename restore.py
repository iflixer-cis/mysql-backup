#!/usr/bin/env python3
"""Download CIS backup and recover into a fresh isolated Docker container."""
import os,subprocess as sp,sys,tempfile,json,time,hashlib,re,shlex,argparse
from pathlib import Path
os.umask(0o077)
p=argparse.ArgumentParser()
p.add_argument('snapshot',help='daily/YYYYMMDDTHHMMSSZ')
p.add_argument('--last',type=int,help='last binlog number inclusive')
p.add_argument('--position',type=int,help='stop before this event in last log')
p.add_argument('--key',default='recovery/mysql.agekey')
p.add_argument('--via-ssh',action='store_true',help='retrieve ciphertext via pv-01-vm-cis without moving B2 credentials')
p.add_argument('--config',help='rclone configuration with b2 remote, default read from stdin')
p.add_argument('--cleanup',action='store_true',help='destroy test container and volume after verification')
a=p.parse_args()
assert re.fullmatch('(daily|weekly|monthly)/[0-9]{8}T[0-9]{6}Z',a.snapshot)
if a.position and not a.last: p.error('supply --last with --position')
base='b2:flix-cis-backup/mysql/pv-01-vm-cis/'
def run(cmd): sp.run(cmd,check=True)
def pipe(*parts):
 sp.run(['bash','-eo','pipefail','-c',' | '.join(shlex.join(x) for x in parts)],check=True)
def get(remote,name):
 f=tmp/name
 if a.via_ssh:
  with f.open('wb') as out:
   sp.run(['ssh','-o','BatchMode=yes','pv-01-vm-cis','sudo -n rclone --config=/etc/mysql-backup/rclone.conf cat '+shlex.quote(base+remote+'/'+name)],stdout=out,check=True)
 else:run(['rclone','--config',str(cfg),'copyto',base+remote+'/'+name,str(f)])
 return f
def readmeta(remote):
 m=json.loads(get(remote,'manifest.json').read_text())
 if m['uuid']!='0bb6d995-ff97-11f1-84e4-5254006a530c':raise ValueError('wrong instance')
 return m
def unpack(remote,m,name):
 f=get(remote,name)
 with f.open('rb') as r:
  if hashlib.file_digest(r,'sha256').hexdigest()!=m['sha256'][name]:raise ValueError(name)
 print('SHA256 OK',remote,name,flush=True)
 return [['age','-d','-i',a.key,str(f)],['zstd','-dc']]
with tempfile.TemporaryDirectory() as t:
 tmp=Path(t)
 cfg=Path(a.config) if a.config else tmp/'b2.conf'
 if not a.config and not a.via_ssh:cfg.write_bytes(sys.stdin.buffer.read())
 meta=readmeta(a.snapshot)
 print(meta,flush=True)
 first=int(meta['file'].split('.')[1])
 if a.last and a.last<first:raise ValueError('invalid range')
 data=unpack(a.snapshot,meta,'databases.sql.zst.age')
 users=unpack(a.snapshot,meta,'users.sql.zst.age')
 logs=[]
 for i in range(first,(a.last or first-1)+1):
  name='binlog.%06d'%i
  path='binlog/'+meta['uuid']+'/'+name
  lm=readmeta(path)
  if lm['file']!=name:raise ValueError('log mismatch')
  logs.append(unpack(path,lm,name+'.zst.age'))
 if not a.config and not a.via_ssh:cfg.unlink()
 cid=sp.check_output(['docker','run','-d','--network','none','--memory=2g','-e','MYSQL_ALLOW_EMPTY_PASSWORD=yes','mysql:8.4','--skip-log-bin','--innodb-buffer-pool-size=768M','--innodb-flush-log-at-trx-commit=2','--skip-networking']).decode().strip()
 print('Isolated container',cid,flush=True)
 sql=['docker','exec','-i',cid,'mysql','--binary-mode','-uroot','-NB']
 def query(q):return sp.check_output(sql+['-e',q],stderr=sp.DEVNULL).decode().strip()
 try:
  for _ in range(120):
   try:
    if query('select @@pid_file') and 'mysqld' in sp.check_output(['docker','exec',cid,'cat','/proc/1/comm']).decode():break
   except sp.CalledProcessError:pass
   time.sleep(2)
  else:raise TimeoutError()
  pipe(*users,sql)
  print('Accounts restored',flush=True)
  pipe(*data,sql)
  for i,parts in enumerate(logs,first):
   args=['mysqlbinlog','--verify-binlog-checksum']
   if i==first:args+=['--start-position='+str(meta['position'])]
   if i==a.last and a.position:args+=['--stop-position='+str(a.position)]
   if i==a.last and a.position:
    # mysqlbinlog requires a file for --stop-position.
    log=tmp/('binlog.%06d'%i)
    pipe(*parts[:-1],['zstd','-d','-o',str(log)])
    pipe(args+[str(log)],sql)
    log.unlink()
   else:pipe(*parts,args+['-'],sql)
   print('Replayed',i,flush=True)
  tables=dict(row.split('\t') for row in query("select table_schema,count(*) from information_schema.tables where table_schema in ('cis_dle','cis_dle_ua','cis_telegram') group by 1").splitlines())
  print(tables,flush=True)
  if not logs and tables!=meta['tables']:raise ValueError('schema mismatch')
  print(query("select user,host from mysql.user where host='%'"),flush=True)
  print('Restore completed',flush=True)
 finally:
  if a.cleanup:run(['docker','rm','-fv',cid])
