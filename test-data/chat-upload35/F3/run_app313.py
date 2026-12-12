"""Run current F3 application code in a disposable app Python3.13 image."""
import hashlib, json, os, platform, sys
from pathlib import Path
import app
import importlib.metadata
from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.builtin.extended_office import parse, availability
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source_manifest import load_source_manifest, verify_source_manifest

root=Path('/evidence')
assert Path(app.__file__).resolve()==Path('/workspace/app/__init__.py')
settings=Settings()
results=[]
formats=('xls','odt','ods','odp','docm','xlsm','pptm')
if os.environ.get('F3_FULL_OFFICE')=='1':
 formats += ('doc','ppt','rtf')
for ext in formats:
 data=(root/'samples'/('minimal.'+ext)).read_bytes()
 source=ParserInput(data,'minimal.'+ext,ext,None)
 assert availability(ext,settings) is None,(ext,availability(ext,settings))
 output=parse(source,settings)
 replay=deserialize_output(serialize_output(output))
 normalized=process_result(replay,None,settings,lambda name:'/f3/resources/'+name)
 manifest=load_source_manifest(replay.artifacts['source-manifest.json'])
 verify_source_manifest(manifest,original_data=data,derived_data=replay.files,
  locators=[v.locator for v in [*output.units,*output.segments]])
 assert normalized['locations'] and output.outcome=='succeeded'
 marker='P0O-PPT-TEXT' if ext in ('ppt','pptm','odp') else 'P0O-XLS-TEXT' if ext in ('xls','xlsm','ods') else 'P0O-DOC-TEXT'
 assert marker in output.markdown
 assert output.raw_artifact.data==data
 for segment in output.segments:
  assert segment.locator.kind!='page'
 if ext in ('doc','ppt','rtf'):
  meta=json.loads(output.artifacts['office-adapter.json'])
  assert meta['uid']==10001 and meta['MacroExecutionMode']==0 and meta['UpdateDocMode']==0
  assert meta['filesystem']=='landlock-job-and-runtime-only'
 if len(formats)==10:
  (root/'evidence'/('full-'+ext+'.output.json')).write_bytes(serialize_output(output))
 results.append({'format':ext,'outcome':output.outcome,'original_sha256':hashlib.sha256(data).hexdigest(),
                 'units':len(output.units),'segments':len(output.segments),'locations':len(normalized['locations']), 'raw_media_type':output.raw_artifact.media_type,
                 'manifest_sha256':manifest.sha256, 'derived':{v.filename:v.sha256 for v in manifest.derived}})
record={'python':sys.version,'app_file':app.__file__,'uid':os.getuid(),'results':results,
        'legacy_availability':{ext:availability(ext,settings) for ext in ('doc','ppt','rtf')},
        'versions':{name:importlib.metadata.version(name) for name in ('xlrd','openpyxl','pydantic')},
        'code_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path('/workspace/app/processing/engines/builtin/extended_office').glob('*.py')},
        'probe_sha256':hashlib.sha256(Path('/workspace/app/processing/formats/probes/extended_office.py').read_bytes()).hexdigest()}
(root/('evidence/app313-full.json' if len(formats)==10 else 'evidence/app313.json')).write_text(json.dumps(record,indent=2))
print(json.dumps(record))
