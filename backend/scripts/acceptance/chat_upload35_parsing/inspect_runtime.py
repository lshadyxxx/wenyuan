"""Read-only isolated runtime inventory. Never starts/restarts or changes a service."""
import json
from pathlib import Path
import subprocess
from hashlib import sha256
from matrix import ROOT
from run import EVIDENCE, now, save

def command(argv):
    return subprocess.check_output(argv,text=True,encoding='utf-8').strip()

def tree_digest(root,suffixes):
    result=sha256();count=0
    for path in sorted(p for p in root.rglob('*') if p.is_file() and p.suffix in suffixes and 'node_modules' not in p.parts and 'dist' not in p.parts):
        result.update(path.relative_to(root).as_posix().encode());result.update(bytes(1));result.update(path.read_bytes());count+=1
    return dict(sha256=result.hexdigest(),files=count)

IN_CONTAINER = '''import json,hashlib
from pathlib import Path
from app.core.config import Settings
import app
s=Settings();root=Path(app.__file__).resolve().parent;result=hashlib.sha256();count=0
for path in sorted(root.rglob('*.py')):
 result.update(path.relative_to(root).as_posix().encode());result.update(bytes(1));result.update(path.read_bytes());count+=1
keys=('minio_bucket','milvus_collection','celery_task_default_queue','app_env')
print(json.dumps(dict(app_file=str(root),source_digest=result.hexdigest(),python_files=count,settings={k:getattr(s,k,None) for k in keys})))
'''

def main():
    result=dict(observed_at=now(),read_only=True,containers={})
    for role,name in [('api','wenyuan-api-1'),('worker','wenyuan-worker-1')]:
        inspect=json.loads(command(['docker','inspect',name]))[0]
        result['containers'][role]=dict(name=name,image_id=inspect['Image'],running=inspect['State']['Running'],started_at=inspect['State']['StartedAt'],user=inspect['Config']['User'],pids_limit=inspect['HostConfig'].get('PidsLimit'),security_options=inspect['HostConfig'].get('SecurityOpt',[]),mounts=[dict(source=m['Source'],destination=m['Destination'],read_write=m['RW']) for m in inspect['Mounts']],filesystem_source=json.loads(command(['docker','exec',name,'python','-c',IN_CONTAINER])))
    integration=ROOT
    result['integration_head']=command(['git','-C',str(integration),'rev-parse','HEAD'])
    result['host_backend_source']=tree_digest(integration/'backend/app',{'.py'})
    result['host_frontend_source']=tree_digest(integration/'frontend/src',{'.ts','.vue','.css'})
    save(EVIDENCE/'runtime-readonly-fingerprints.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
