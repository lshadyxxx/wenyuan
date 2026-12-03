"""Kill weakened proof gates in child interpreters; never modify source files."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    backend = Path(__file__).resolve().parents[4]
    module = backend/'scripts/acceptance/chat_upload35_qa/normalization_proof.py'
    tests = Path(__file__).with_name('test_authored_source_images.py')
    mutants = [
        ('units', "require([u.model_dump(mode='json', exclude_none=True) for u in output.units] == source['units'],", 'require(True,', 'unit_text'),
        ('full_text', "require(rebuilt['markdown'] == bundle['text'] and digest(rebuilt['markdown'].encode('utf-8')) == bundle['content_hash'],", 'require(True,', 'full_text'),
        ('member_bytes', "require(actual == expected and digest(actual) == artifact['sha256'],", 'require(True,', 'artifact_bytes or artifact_hash'),
        ('manifest', 'require(expected_manifest == actual_manifest,', 'require(True,', 'image_member'),
        ('descriptor', "require({k:v for k,v in expected.items() if k != 'url'} ==", "require(True or {k:v for k,v in expected.items() if k != 'url'} ==", 'swap'),
        ('source_gate', 'def validate_authored_source_images(case):', 'def validate_authored_source_images(case):'+chr(10)+'    return'+chr(10), 'unit_text or full_text or artifact_bytes'),
    ]
    args.output.mkdir(parents=True, exist_ok=False)
    original = module.read_bytes()
    results = []
    for name, old, new, selection in mutants:
        code = original.decode('utf-8')
        assert code.count(old) == 1, (name, code.count(old))
        with TemporaryDirectory(prefix='ac-r7-mutant-') as directory:
            directory = Path(directory)
            mutated = directory/'mutated.py'
            mutated.write_text(code.replace(old,new,1), encoding='utf-8')
            runner = directory/'runner.py'
            runner.write_text(chr(10).join([
                'import sys, types, pathlib, socket, pytest',
                'from unittest.mock import patch',
                'sys.path.insert(0, '+repr(str(module.parent))+')',
                "m = types.ModuleType('normalization_proof')",
                'm.__file__ = '+repr(str(module)),
                "sys.modules['normalization_proof'] = m",
                'exec(compile(pathlib.Path('+repr(str(mutated))+").read_text(encoding='utf-8'), m.__file__, 'exec'), m.__dict__)",
                "with patch.object(socket.socket,'connect',side_effect=AssertionError('offline only')),patch.object(socket,'create_connection',side_effect=AssertionError('offline only')):",
                '    code = pytest.main(['+repr(str(tests))+",'-q','-k',"+repr(selection)+'])',
                'raise SystemExit(code)',
            ]), encoding='utf-8')
            result = subprocess.run([sys.executable, str(runner)], capture_output=True, text=True)
        (args.output/(name+'.log')).write_text(result.stdout+result.stderr, encoding='utf-8')
        status = 'KILLED' if result.returncode==1 and 'failed' in result.stdout else 'SURVIVED_OR_ERROR'
        results.append(dict(gate=name,status=status,exit_code=result.returncode))
        print(name,status)
    assert module.read_bytes() == original, 'source changed during mutation check'
    (args.output/'mutation-summary.json').write_text(json.dumps(results,indent=2), encoding='utf-8')
    return 0 if all(r['status']=='KILLED' for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
