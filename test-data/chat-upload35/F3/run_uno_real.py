"""Disposable image runner for the exact production UNO child (no app dependency)."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile

worker=Path('/f3/uno_worker.py')
results=[]
for ext in ('doc','ppt','rtf'):
 with tempfile.TemporaryDirectory(prefix='f3-real-') as directory:
  root=Path(directory)
  original=Path('/samples/minimal.'+ext).read_bytes()
  (root/('input.'+ext)).write_bytes(original)
  (root/('input.'+ext)).chmod(0o400)
  job={'root':str(root),'format':ext,'soffice':'/usr/bin/soffice','timeout':60,'output_limit':104857600}
  process=subprocess.run(['/usr/bin/python3','-I',str(worker)],input=json.dumps(job).encode(),
       stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=70)
  record={'format':ext,'returncode':process.returncode,'wire':process.stdout.decode(),
          'stderr':process.stderr.decode()[-3000:]}
  if process.returncode:
   print(json.dumps(record),flush=True)
   raise SystemExit(1)
  metadata=json.loads(process.stdout)
  content=(root/metadata['output']).read_bytes()
  assert original==(root/('input.'+ext)).read_bytes()
  assert metadata['uid']==10001
  assert metadata['filesystem']=='landlock-job-and-runtime-only'
  destination=Path('/evidence/evidence')/('minimal.'+ext+'.'+metadata['output'].split('.')[-1])
  destination.write_bytes(content)
  record.update({'output':destination.name,'sha256':hashlib.sha256(content).hexdigest(),
                 'original_sha256':hashlib.sha256(original).hexdigest()})
  results.append(record)
  print(json.dumps(record),flush=True)
Path('/evidence/evidence/uno-real.json').write_text(json.dumps(results,indent=2))
