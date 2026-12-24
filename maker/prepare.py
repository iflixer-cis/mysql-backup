import sys,re,uuid
from pathlib import Path
if len(sys.argv)<5:sys.exit('python3 prepare.py HOST UUID BUCKET DB [DB ...]')
host,uid,bucket,*db=sys.argv[1:]
if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9.-]*',host) or not re.fullmatch('[a-zA-Z0-9-]+',bucket):sys.exit('Invalid host or bucket')
if any(not re.fullmatch('[A-Za-z0-9_-]+',n) or n.lower() in ['sys','mysql','performance_schema','information_schema'] for n in db):sys.exit('Invalid schema')
uid=str(uuid.UUID(uid))
if uid=='0bb6d995-ff97-11f1-84e4-5254006a530c' or (host=='pv-01-vm-cis' and bucket=='flix-cis-backup'):sys.exit('Use a new UUID and prefix')
out=Path('generated')
out.mkdir()
for name in ['backup.py','restore.py','check.py']:
 s=(Path('templates')/name).read_text()
 for old,new in [('pv-01-vm-cis',host),('flix-cis-backup',bucket),('0bb6d995-ff97-11f1-84e4-5254006a530c',uid),("'cis_dle','cis_dle_ua','cis_telegram'",','.join(map(repr,db))),('cis_dle cis_dle_ua cis_telegram',' '.join(db)),('100000000','1024'),('596414848',"int((s/'baseline').read_text())//2")]:
  s=s.replace(old,new)
 compile(s,name,'exec')
 (out/name).write_text(s)
sql=["CREATE USER 'cisbackup'@'localhost' IDENTIFIED WITH auth_socket;","GRANT RELOAD, REPLICATION CLIENT, SHOW_ROUTINE ON *.* TO 'cisbackup'@'localhost';"]
for n in db:
 sql.append("GRANT SELECT, SHOW VIEW, TRIGGER, EVENT ON `"+n.replace('_',r'\_')+"`.* TO 'cisbackup'@'localhost';")
(out/'grants.sql').write_text('\n'.join(sql)+'\n')
print(f'B2: {bucket}/mysql/{host}/')
