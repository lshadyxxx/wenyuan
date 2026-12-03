"""Offline collector safety tests; never invoke real HTTP/Docker/DB/providers."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
SCRIPTS = Path(__file__).resolve().parents[4] / 'scripts/acceptance/chat_upload35_qa'
sys.path.insert(0, str(SCRIPTS))
import lifecycle_live as live
from common import InvalidEvidence

def identity_state():
    return dict(Id=live.WORKER, Name='/wenyuan-chat35-worker', Image='image', Config=dict(User='11035:11035'), State=dict(Running=True, Restarting=False, Paused=False, Pid=1842, StartedAt='start'))

class SafetyTests(unittest.TestCase):

    def test_module_points_to_own_backend(self):
        import app
        self.assertEqual(Path(app.__file__).resolve().parents[1], SCRIPTS.parents[2])

    def test_worker_exact_id_and_user(self):
        state = identity_state()
        expected = live.worker_identity(state)
        self.assertEqual(expected['container_id'], live.WORKER)
        for field, value in [('Id', 'other'), ('Name', '/other')]:
            bad = copy.deepcopy(state)
            bad[field] = value
            with self.assertRaises(InvalidEvidence):
                live.worker_identity(bad)
        state['Config']['User'] = '0'
        with self.assertRaises(InvalidEvidence):
            live.worker_identity(state)

    def test_running_process_identity_pinned(self):
        state = identity_state()
        expected = live.worker_identity(state)
        for key, value in [('Pid', 100), ('StartedAt', 'new'), ('Running', False), ('Restarting', True)]:
            bad = copy.deepcopy(state)
            bad['State'][key] = value
            with self.assertRaises(InvalidEvidence):
                live.worker_identity(bad, expected)

    def test_save_exclusive_and_credential_rejection(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / 'x.json'
            live.save(target, dict(ok=True))
            with self.assertRaises(FileExistsError):
                live.save(target, dict(ok=False))
            with self.assertRaises(InvalidEvidence):
                live.save(Path(root) / 'secret.json', dict(api_key='sk-' + 'a' * 40))

    def test_stable_run_detects_context_and_sequence_drift(self):
        run = dict(content='stopped', run_state='cancelled', turn_context=dict(state='pending'), last_seq=7)
        for key, value in [('content', 'new'), ('last_seq', 8), ('turn_context', dict(state='frozen'))]:
            bad = copy.deepcopy(run)
            bad[key] = value
            self.assertNotEqual(live.stable_run(run), live.stable_run(bad))

    def test_recovery_only_unpauses_pinned_worker(self):
        state = identity_state()
        state['State']['Paused'] = True
        expected = live.worker_identity(state)
        after = copy.deepcopy(state)
        after['State']['Paused'] = False
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', side_effect=[state, after]), patch.object(live, 'command') as command:
            live.recover_watchdog(root, expected, seconds=0)
            command.assert_called_once_with(['docker', 'unpause', live.WORKER])
            self.assertFalse(json.loads((Path(root) / 'watchdog-recovery.json').read_text())['paused'])

    def test_recovery_refuses_replaced_process(self):
        state = identity_state()
        expected = live.worker_identity(state)
        state['State']['Pid'] = 99
        state['State']['Paused'] = True
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', return_value=state), patch.object(live, 'command') as command:
            live.recover_watchdog(root, expected, seconds=0)
            command.assert_not_called()
            self.assertTrue((Path(root) / 'watchdog-error.json').exists())

    def test_recovery_does_not_unpause_other_state(self):
        state = identity_state()
        expected = live.worker_identity(state)
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', return_value=state), patch.object(live, 'command') as command:
            live.recover_watchdog(root, expected, seconds=0)
            command.assert_not_called()

    def test_import_is_opt_in(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('HTTP forbidden')), patch('subprocess.run', side_effect=AssertionError('CLI forbidden')):
            spec = importlib.util.spec_from_file_location('lifecycle_import_test', SCRIPTS / 'lifecycle_live.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

class GuardFailureTests(unittest.TestCase):

    def test_exception_during_case_always_unpauses(self):
        state = identity_state()
        expected = live.worker_identity(state)

        class Child:

            def poll(self):
                return None

            def wait(self, timeout):
                return 0

        def popen(argv, **kwargs):
            live.save(Path(argv[argv.index('--recover-watchdog') + 1]) / 'watchdog-started.json', dict(test=True))
            return Child()

        def command(argv, **kwargs):
            if argv[1] == 'pause':
                state['State']['Paused'] = True
            if argv[1] == 'unpause':
                state['State']['Paused'] = False
            return ''
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', side_effect=lambda: copy.deepcopy(state)), patch.object(live.subprocess, 'Popen', side_effect=popen), patch.object(live, 'command', side_effect=command) as execute:
            guard = live.WorkerGuard(root, expected)
            with self.assertRaisesRegex(RuntimeError, 'injected phase failure'):
                with guard.paused('fault'):
                    self.assertTrue(state['State']['Paused'])
                    raise RuntimeError('injected phase failure')
            self.assertFalse(state['State']['Paused'])
            self.assertEqual([x.args[0][1] for x in execute.call_args_list], ['pause', 'unpause'])
            self.assertFalse(guard.records[0]['paused_after'])

    def test_existing_pause_refused_without_mutation(self):
        state = identity_state()
        state['State']['Paused'] = True
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', return_value=state), patch.object(live, 'command') as execute:
            guard = live.WorkerGuard(root, live.worker_identity(state))
            with self.assertRaisesRegex(InvalidEvidence, 'already paused'):
                with guard.paused('refused'):
                    self.fail('entered invalid phase')
            execute.assert_not_called()

    def test_failed_watchdog_prevents_pause(self):
        state = identity_state()

        class FailedChild:

            def poll(self):
                return 1
        with tempfile.TemporaryDirectory() as root, patch.object(live, 'inspect_worker', return_value=state), patch.object(live.subprocess, 'Popen', return_value=FailedChild()), patch.object(live, 'command') as execute:
            guard = live.WorkerGuard(root, live.worker_identity(state))
            with self.assertRaisesRegex(InvalidEvidence, 'watchdog failed'):
                with guard.paused('refused'):
                    self.fail('entered unsafe phase')
            execute.assert_not_called()
EVIDENCE = SCRIPTS.parents[3] / 'docs/implementation/chat-upload-35/evidence/AC/lifecycle-live'

@unittest.skipUnless(EVIDENCE.is_dir(), 'Historical HTTP evidence not migrated; no Wenyuan live acceptance claimed.')
class ActualEvidenceTests(unittest.TestCase):

    def verify(self):
        with patch('urllib.request.OpenerDirector.open', side_effect=AssertionError('HTTP forbidden')), patch('socket.create_connection', side_effect=AssertionError('network forbidden')), patch('subprocess.run', side_effect=AssertionError('CLI forbidden')):
            return live.verify_bundle(EVIDENCE)

    def test_actual_bundle_replays_offline(self):
        result = self.verify()
        self.assertTrue(result['passed'])
        self.assertEqual(len(result['cases']), 3)
        self.assertEqual(result['http_requests'], 244)
        self.assertEqual(result['actual_observer_counts']['main_model'], 1)

    def mutate(self, suffix, edit):
        original = live.read_json

        def read(path):
            value = original(path)
            if Path(path).as_posix().endswith(suffix):
                value = copy.deepcopy(value)
                edit(value)
            return value
        with patch.object(live, 'read_json', side_effect=read):
            with self.assertRaises(InvalidEvidence):
                self.verify()

    def test_raw_http_hash_cannot_be_forged(self):
        self.mutate('http/00001.json', lambda x: x.update(response_sha256='0' * 64))

    def test_observer_zero_is_required(self):
        self.mutate('61c24521-021c-4405-b201-9e5cf37b953d/observation-summary.json', lambda x: x['counters'].update(main_model=1))

    def test_hidden_retrieval_is_rejected(self):
        self.mutate('df069889-6fa9-4a95-9a69-21147bb1bb8a/observation-summary.json', lambda x: x['counters'].update(kb_retrieval=1))

    def test_frozen_snapshot_drift_is_rejected(self):
        self.mutate('cases/deadline-late-ready/raw.json', lambda x: x['after_late_ready']['turn_context'].update(state='pending'))

    def test_timeout_is_not_raised_or_shortened(self):
        for seconds in (3, 70):
            with self.subTest(seconds=seconds):
                self.mutate('cases/deadline-late-ready/raw.json', lambda x: x.update(elapsed_seconds=seconds))

    def test_cancelled_parse_task_is_rejected(self):
        self.mutate('cases/stop-during-wait/raw.json', lambda x: x['task_while_paused'].update(task_status='cancelled'))

    def test_db_attachment_scope_is_checked(self):
        self.mutate('cases/stop-during-wait/raw.json', lambda x: x['task_after'].update(session_id='other'))

    def test_late_source_generation_is_checked(self):
        self.mutate('cases/deadline-late-ready/raw.json', lambda x: x['source_after'].update(generation_id='other'))

    def test_missing_watchdog_cannot_pass(self):
        self.mutate('pause-02-deadline-late-ready/released.json', lambda x: x.update(watchdog_triggered=True))

    def test_model_receipt_must_match_runtime_and_prompt(self):
        self.mutate('838064dc-90cb-457a-a4ad-a3b3a4b61b6a.json', lambda x: x['model_receipts'][0].update(sha256='0' * 64))

    def test_unowned_session_is_rejected(self):
        self.mutate('registry/007.json', lambda x: x['sessions'].pop('857c14b5-1e8c-4702-b63d-a57012cebef4'))

if __name__ == '__main__':
    unittest.main()
