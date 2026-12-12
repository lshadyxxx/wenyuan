"""Prove the exact worker's Linux network/filesystem filters and time limit."""
import errno, hashlib, json, os
from pathlib import Path
import subprocess, sys, tempfile, time, shutil

worker='/f3/uno_worker.py'
# Apply exact production helper functions inside a fresh process.
with tempfile.TemporaryDirectory(prefix='f3-safety-') as directory:
 root=Path(directory)
 (root/'allowed.txt').write_text('allowed')
 sentinel=Path('/tmp/f3-outside-secret.txt');sentinel.write_text('must-not-leak')
 code='''
import sys, pathlib, socket, json
sys.path.insert(0, '/f3')
import uno_worker as w
root=pathlib.Path(sys.argv[1])
w.restrict_network();w.restrict_filesystem(root)
checks={}
assert (root/'allowed.txt').read_text()=='allowed'
for name in ['/tmp/f3-outside-secret.txt','/etc/shadow','/proc/self/environ','/samples/minimal.doc']:
 try: pathlib.Path(name).read_bytes();checks[name]=False
 except PermissionError: checks[name]=True
for family in [socket.AF_INET,socket.AF_INET6]:
 try: socket.socket(family,socket.SOCK_STREAM);checks[str(family)]=False
 except PermissionError: checks[str(family)]=True
(root/'result.json').write_text(json.dumps(checks))
assert all(checks.values())
print(json.dumps(checks))
'''
 result=subprocess.run(['/usr/bin/python3','-c',code,str(root)],capture_output=True,timeout=8)
 assert result.returncode==0,(result.stdout,result.stderr)
 checks=json.loads(result.stdout)
 check=subprocess.run(['/usr/bin/python3','-I',worker,'--check',str(root)],capture_output=True,timeout=8)
 assert check.returncode==0,(check.stdout,check.stderr)
 checks['runtime_check']=json.loads(check.stdout)
# A 1-second UNO time budget must terminate/reap actual Office children.
with tempfile.TemporaryDirectory(prefix='f3-timeout-') as directory:
 root=Path(directory);shutil.copyfile('/samples/minimal.ppt',root/'input.ppt')
 job={'root':str(root),'format':'ppt','soffice':'/usr/bin/soffice','timeout':1,'output_limit':104857600}
 before=time.monotonic()
 process=subprocess.run(['/usr/bin/python3','-I',worker],input=json.dumps(job).encode(),capture_output=True,timeout=10)
 elapsed=time.monotonic()-before
 assert elapsed<8 and process.returncode!=0,(elapsed,process.returncode)
 survivors=[]
 for entry in Path('/proc').iterdir():
  if entry.name.isdecimal():
   try:
    command=(entry/'cmdline').read_bytes()
    if str(root).encode() in command:survivors.append(entry.name)
   except OSError:pass
 assert not survivors,survivors
 checks['timeout']={'elapsed_seconds':elapsed,'returncode':process.returncode,'survivors':survivors}
Path('/evidence/evidence/sandbox.json').write_text(json.dumps(checks,indent=2))
print(json.dumps(checks))
