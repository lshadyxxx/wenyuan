"""Real F3 runtime checks; opt in inside the existing production dependency image.

No pytest installation is needed: python -m unittest discover -s /repair.
Set F3_REPAIR_RUNTIME=1, mount source at /app/app and the existing F3
samples read-only at /samples; never mount the application's .env.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import threading
import unittest

from app.core.config import Settings
from app.processing.engines import ParserInput
from app.processing.engines.builtin import BuiltinEngine
from app.processing.engines.local import parse_local
from app.processing.normalization.output import serialize_output, deserialize_output
from app.processing.normalization.pipeline import process_result
from app.processing.normalization.source_manifest import (
    load_source_manifest, verify_source_manifest, lookup_source_manifest,
)

EXPECTED = {
    'doc': 'e02ed054898732a6f5782407b8951d7b201c6664cc467cb1e862697fe36ce6ce',
    'ppt': '96a75c74040b2d8456d45051fbe53c5f01b9ee936dea25d365114f69a095eb83',
    'rtf': '86f90020062ce99decb614aef3b4ec284b08cd5852e9927e1db30695b019f0bb',
}


@unittest.skipUnless(os.environ.get('F3_REPAIR_RUNTIME') == '1', 'production image runtime opt-in')
class ProductionRuntimeTests(unittest.TestCase):
    def test_builtin_parse_local_legacy_bytes_semantics_manifest_under_uid_load(self):
        self.assertIn(os.getuid(), (10001, 11035))
        self.assertEqual(Path(__import__('app').__file__).resolve(), Path('/app/app/__init__.py'))
        stop = threading.Event()
        threads = [threading.Thread(target=stop.wait, daemon=True) for _ in range(20)]
        for thread in threads:
            thread.start()
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(self.assert_full_output, ('doc', 'ppt', 'rtf') * 3))
            self.assertEqual(len(results), 9)
            print(json.dumps({'runtime_conversions': results}), flush=True)
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=2)


    def assert_full_output(self, ext):
        settings = Settings(_env_file=None)
        data = (Path('/samples') / ('minimal.' + ext)).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), EXPECTED[ext])
        source = ParserInput(data, 'F6-source.' + ext, ext, None)
        try:
            output = parse_local(BuiltinEngine(settings), source, 120)
        except Exception as error:
            self.fail('complete parse_local failed for %s: %s' % (ext, repr(error)))
        self.assertEqual(output.outcome, 'succeeded')
        self.assertEqual(output.raw_artifact.data, data)
        self.assertEqual(output.raw_artifact.extension, ext)
        self.assertEqual(output.raw_artifact.media_type, {'doc': 'application/msword', 'ppt': 'application/vnd.ms-powerpoint', 'rtf': 'application/rtf'}[ext])
        for text in (('P0O-PPT-TEXT', 'P0O-HIDDEN-SLIDE', 'P0O-SPEAKER-NOTES-1')
                     if ext == 'ppt' else ('P0O-DOC-TEXT', 'P0O-TABLE', '00123')):
            self.assertIn(text, output.markdown)
        replay = deserialize_output(serialize_output(output))
        self.assertEqual(serialize_output(replay), serialize_output(output))
        manifest = load_source_manifest(replay.artifacts['source-manifest.json'])
        locators = [item.locator for item in [*replay.units, *replay.segments]]
        verify_source_manifest(manifest, original_data=data,
                               derived_data=replay.files, locators=locators)
        self.assertEqual(manifest.original.sha256, EXPECTED[ext])
        normalized = process_result(replay, None, settings, lambda name: '/resources/' + name)
        self.assertTrue(normalized['locations'])
        for location in normalized['locations']:
            self.assertNotEqual(location['locator']['kind'], 'page')
            entry = lookup_source_manifest(manifest, location['locator'])
            self.assertIsNotNone(entry)
            self.assertEqual(entry.target.kind, 'derived_position')
        adapter = json.loads(replay.artifacts['office-adapter.json'])
        for key, value in {'uid': os.getuid(), 'MacroExecutionMode': 0, 'UpdateDocMode': 0,
                           'network': 'seccomp-af-unix-only',
                           'filesystem': 'landlock-job-and-runtime-only'}.items():
            self.assertEqual(adapter[key], value)
        self.assertEqual(adapter['task_limit'], 128)
        self.assertEqual(adapter['task_limit_scope'], 'cgroup-v2-container')
        return {'format': ext, 'original_sha256': manifest.original.sha256,
                'manifest_sha256': manifest.sha256, 'units': len(replay.units),
                'segments': len(replay.segments), 'locations': len(normalized['locations']),
                'derived': {item.filename: item.sha256 for item in manifest.derived},
                'uid': adapter['uid'], 'task_limit': adapter['task_limit']}

if __name__ == '__main__':
    unittest.main(verbosity=2)
