#!/usr/bin/python3
import time,shutil,subprocess,sys
from pathlib import Path
s=Path('/var/lib/cis-backup')
bad=[]
metrics=[]
def check(name,value,problem):
 metrics.append(f'cis_mysql_backup_{name} {value}')
 if problem:bad.append(name)
for mode,limit in [('full',26*3600),('binlog',1800)]:
 p=s/(mode+'.ok')
 stamp=int(p.read_text()) if p.exists() else 0
 check(mode+'_timestamp_seconds',stamp,time.time()-stamp>limit)
 failed=subprocess.run(['systemctl','is-failed','--quiet','cis-backup@'+mode]).returncode==0
 check(mode+'_failed',int(failed),failed)
 enabled=subprocess.run(['systemctl','is-active','--quiet','cis-backup@'+mode+'.timer']).returncode==0
 check(mode+'_timer_active',int(enabled),not enabled)
size=int((s/'size').read_text())
check('full_bytes',size,size<596414848)
free=shutil.disk_usage('/var/lib/mysql').free
check('free_bytes',free,free<15*1024**3)
n=int((s/'next').read_text())
logs=[int(x.split()[0].split('.')[1]) for x in subprocess.check_output(['mysql','-NBe','SHOW BINARY LOGS']).decode().splitlines()]
check('chain_gap',int(n not in logs),n not in logs)
check('unarchived_closed_logs',max(logs)-n,False)
f=s/'status.tmp'
f.write_text('\n'.join(metrics)+'\n')
f.replace(s/'status.prom')
if bad:sys.exit('CIS MySQL backup alert: '+', '.join(bad))
print('Backup health OK')
