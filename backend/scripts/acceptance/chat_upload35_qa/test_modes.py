"""Classification and four-mode offline contract tests; no execution fixtures."""
from copy import deepcopy
import unittest
from common import HERE, read_json
from mode_checker import check_lifecycle,check_mode,classify
from synthetic import sample_case

class ModeTests(unittest.TestCase):
    def test_classes_distinguish_partial_empty_failure_timeout(self):
        for status,expected in [('ready','ready'),('partially_ready','partial'),('no_text_content','no_text_content'),('failed','failed'),('queued','waiting'),('parsing','waiting'),('expired','expired')]:
            self.assertEqual(classify(parse_status=status),expected)
        self.assertEqual(classify(parse_status='parsing',timed_out=True),'timeout')
        self.assertEqual(classify(run_state='cancelled'),'cancelled')
        self.assertEqual(classify(run_state='interrupted'),'interrupted')

    def test_every_planned_scenario_stays_nonpass(self):
        modes=read_json(HERE/'modes.json')
        self.assertEqual(len(modes['scenarios']),17)
        for spec in modes['scenarios']:
            self.assertFalse(check_lifecycle(spec,spec)['passed'])

    def test_four_modes_have_fixed_questions(self):
        modes=read_json(HERE/'modes.json')
        self.assertEqual({c['mode'] for c in modes['cases']},{'plain','knowledge_base','attachment','combined'})
        self.assertTrue(all(c['question'] and c['expected'] for c in modes['cases']))
        self.assertIsNone(modes['hooks']['expiration']['exec_command'])
        self.assertIsNone(modes['hooks']['worker_recovery']['exec_command'])

    def test_db_fixture_cannot_prove_http_path(self):
        spec=next(s for s in read_json(HERE/'modes.json')['scenarios'] if s['id']=='expiration')
        observation=dict(status='completed',executed=True,provenance='live_http',scenario_id=spec['id'],
            raw_http_evidence_sha256='a'*64,run_ids=['r'],attachment_ids=['a'],review=dict(verdict='pass',reviewer='checker',notes='fixture only'),
            hook_evidence=dict(coordinator_message_id='approval',evidence_sha256='a'*64,isolated=True,proves_http_lifecycle=False))
        self.assertFalse(check_lifecycle(observation,spec)['passed'])

    def test_synthetic_evidence_cannot_pass_four_modes(self):
        case,_=sample_case()
        for spec in read_json(HERE/'modes.json')['cases']:
            self.assertFalse(check_mode(case,spec)['passed'])

    def test_plain_answer_alone_is_not_zero_retrieval(self):
        case,_=sample_case()
        spec=read_json(HERE/'modes.json')['cases'][0]
        case.update(case_id=spec['id'],status='completed',provenance='live_http',run_state='succeeded',
                    actual_model_calls=1,model_call_receipt_sha256='a'*64,raw_evidence_index_sha256='b'*64,
                    submitted_scope=dict(knowledge_base_ids=[],attachment_ids=[]),answer='42',source_references=[])
        case['context'].update(mode='plain',selected_attachment_ids=[],retrieved=[],included=[],cited_ref_nos=[])
        case['prompt_capture']['kind']='live_model_boundary'
        result=check_mode(case,spec)
        self.assertFalse(result['passed'])
        self.assertIn('zero retrieval',result['errors'][0])

if __name__=='__main__':
    unittest.main()
