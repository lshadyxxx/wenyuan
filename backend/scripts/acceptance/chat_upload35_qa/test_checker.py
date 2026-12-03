"""Offline checker adversarial tests. No API/OCR/MinerU/model or database access."""
import base64
from copy import deepcopy
import importlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
from audit import audit
from checker import check_case, summarize, validate_prompt
from common import ContractBlocked, HERE, ROOT, InvalidEvidence, canonical_bytes, digest, read_json, validate_no_credentials, validate_runtime, write_new
from adapters import FrozenQ2Adapter
from plan import build_plan
from synthetic import sample_case

class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.case,self.spec=sample_case()

    def rejected(self):
        result=check_case(self.case,self.spec)
        self.assertFalse(result['checker_passed'],result)
        self.assertFalse(result['live_passed'])
        self.assertTrue(result['errors'])
        return result

    def test_valid_offline_sample_proves_checker_only(self):
        self.assertTrue(check_case(self.case,self.spec)['checker_passed'])
        self.assertFalse(check_case(self.case,self.spec)['live_passed'])
        self.assertFalse(check_case(self.case,self.spec,live=True)['live_passed'])

    def test_wrong_source_hash(self):
        self.case['attachment']['source_hash']='0'*64
        self.rejected()

    def test_wrong_text_hash(self):
        self.case['source_references'][0]['content_hash']='0'*64
        self.rejected()

    def test_cross_attachment_session_attempt_generation(self):
        for key in ('attachment_id','session_id','attempt_id','generation_id'):
            with self.subTest(key=key):
                self.case,_=sample_case()
                self.case['source_references'][0][key]='foreign'
                self.rejected()

    def test_current_generation_cannot_replace_submitted_generation(self):
        self.case['submitted_selection']['generation_id']='previous'
        self.rejected()

    def test_forged_citation(self):
        self.case['answer']='采购总额2514元[999]；验收误差上限0.50 °C[1]。'
        self.rejected()

    def test_cited_numbers_not_in_answer(self):
        self.case['context']['cited_ref_nos']=[1,2]
        self.rejected()

    def test_token_presence_not_sufficient(self):
        self.case['answer']='采购总额2514元；验收误差上限0.50 °C。参考来源[1]'
        self.rejected()

    def test_no_prompt_cannot_claim_freeze(self):
        self.case['context']['prompt_messages']=[]
        self.rejected()

    def test_prompt_not_actual_model_messages(self):
        self.case['prompt_capture']['messages'][0]['content']='different'
        self.rejected()

    def test_exact_prompt_bytes_hash_required(self):
        self.case['prompt_capture']['logical_messages_sha256']='0'*64
        self.rejected()

    def test_adopted_text_must_exist_in_prompt(self):
        self.case['context']['prompt_messages'][0]['content']='unrelated'
        msgs=self.case['context']['prompt_messages']
        payload=canonical_bytes(dict(messages=msgs))
        self.case['prompt_capture'].update(messages=deepcopy(msgs),messages_sha256=digest(canonical_bytes(msgs)),logical_messages_sha256=digest(canonical_bytes(msgs)),logical_messages_bytes_base64=base64.b64encode(canonical_bytes(msgs)).decode(),request_body_sha256=digest(payload),request_body_base64=base64.b64encode(payload).decode())
        self.rejected()

    def test_logical_prompt_does_not_claim_sdk_wire_bytes(self):
        self.case['prompt_capture'].pop('request_body_base64')
        self.case['prompt_capture'].pop('request_body_sha256')
        self.assertTrue(check_case(self.case,self.spec)['checker_passed'])

    def test_original_retained_bytes_must_match_hash(self):
        self.case['original']['body_base64']=base64.b64encode(b'wrong').decode()
        self.rejected()

    def test_unfinished_and_skip_never_pass(self):
        for state in ('planned','pending','skipped','timeout','failed'):
            with self.subTest(state=state):
                self.case['status']=state
                self.rejected()

    def test_parse_statuses_are_not_ready_success(self):
        for state in ('queued','parsing','no_text_content','failed','expired','deleted'):
            with self.subTest(state=state):
                self.case['attachment']['parse_status']=state
                self.rejected()

    def test_missing_extension_cannot_pass35(self):
        specs=read_json(HERE/'questions.json')['cases']
        summary=summarize([self.case],specs)
        self.assertFalse(summary['exact_35_extensions'])
        self.assertFalse(summary['acceptance_passed'])
        self.assertEqual(summary['checker_passed'],1)
        self.assertEqual(summary['live_passed'],0)

    def test_aliases_cannot_merge(self):
        m=read_json(HERE/'questions.json')
        m['cases']=[x for x in m['cases'] if x['extension']!='markdown']
        self.assertFalse(audit(m)['offline_audit_passed'])
        m=read_json(HERE/'questions.json')
        next(x for x in m['cases'] if x['extension']=='yml')['extension']='yaml'
        self.assertFalse(audit(m)['offline_audit_passed'])

    def test_offsets_out_of_bounds(self):
        for key in ('start','end','unit_start','unit_end','unit_index'):
            with self.subTest(key=key):
                self.case,_=sample_case()
                self.case['source_references'][0]['source_locations'][0][key]=100000
                self.case['context']['included']=[deepcopy(self.case['source_references'][0])]
                result=self.rejected()
                self.assertIn('out of bounds',result['errors'][0])

    def test_source_mapping_wrong_text(self):
        self.case['source']['units'][0]['text']='X'*100
        self.rejected()

    def test_source_mapping_partial_token_not_whole_adopted_text(self):
        loc=self.case['source_references'][0]['source_locations'][0]
        loc['end']=loc['unit_end']=1
        self.case['context']['included']=[deepcopy(self.case['source_references'][0])]
        result=self.rejected()
        self.assertIn('unmapped',result['errors'][0])

    def test_parsed_text_units_are_not_native_file_input(self):
        for kind in ('native_file','page_image','asr'):
            self.case['input_kind']=kind
            self.rejected()

    def test_native_model_payload_rejected(self):
        self.case['context']['prompt_messages'][0]['content']=[dict(type='file',file_id='f')]
        self.rejected()

    def test_hidden_document_or_kb_reference_rejected(self):
        for key in ('document_id','knowledge_base_id'):
            self.case,_=sample_case()
            self.case['source_references'][0][key]='invented'
            self.rejected()

    def test_wrong_original_hash_etag(self):
        for key in ('sha256','etag'):
            self.case,_=sample_case()
            self.case['original'][key]='wrong'
            self.rejected()

    def test_incomplete_coverage_fulltext_claim(self):
        self.case['claims_full_document']=True
        self.case['source']['coverage']=dict(complete=False,total_units=2,available_units=1,missing=[dict(unit=2)],limitations=[])
        self.case['attachment']['coverage']=deepcopy(self.case['source']['coverage'])
        result=self.rejected()
        self.assertIn('full-document',result['errors'][0])

    def test_missing_real_model_call_cannot_count_pass(self):
        self.case['model_calls']['main_model']=0
        self.rejected()

class AuditAndSafetyTests(unittest.TestCase):
    def test_all128_fixture_bytes_and_independent_questions(self):
        result=audit()
        self.assertTrue(result['offline_audit_passed'],result['problems'])
        self.assertEqual(result['fixtures_checked'],128)
        self.assertEqual(result['extensions'],35)
        self.assertEqual(result['actual_calls'],dict(http=0,main_model=0,ocr=0,mineru=0))

    def test_changed_hash_independent_expectation_rejected(self):
        m=read_json(HERE/'questions.json')
        m['cases'][0]['source_expectation']['sha256']='0'*64
        self.assertFalse(audit(m)['offline_audit_passed'])

    def test_dryrun_bounds_all_actions(self):
        plan=build_plan()
        self.assertEqual(len(plan['extension_cases']),35)
        self.assertEqual(plan['attachment35_budget']['minimum_real_main_model_calls'],35)
        self.assertEqual(plan['attachment35_budget']['http_minimum'],315)
        self.assertEqual(plan['attachment35_budget']['http_maximum'],8785)
        self.assertEqual(plan['dangerous_actions'],[])

    def test_offline_never_calls_network(self):
        with patch.object(urllib.request.OpenerDirector,'open',side_effect=AssertionError('network forbidden')):
            self.assertTrue(audit()['offline_audit_passed'])
            self.assertEqual(build_plan()['actual_calls']['http'],0)

    def test_execute_adapter_gate_blocks_before_network(self):
        with patch.object(urllib.request.OpenerDirector,'open',side_effect=AssertionError('network forbidden')):
            with self.assertRaises(ContractBlocked):
                FrozenQ2Adapter().preflight()

    def test_runtime_requires_precise_versions_namespaces_and_authority(self):
        with self.assertRaises(InvalidEvidence):
            validate_runtime({},'http://127.0.0.1:1')

    def test_runtime_each_service_pinned_to_acceptance_commit(self):
        from synthetic import sample_runtime
        r=sample_runtime()
        self.assertEqual(validate_runtime(r,r['base_url']),r)
        for name in ('api','worker','frontend'):
            changed=deepcopy(r)
            changed['services'][name]['commit']='d'*40
            with self.assertRaises(InvalidEvidence):
                validate_runtime(changed,changed['base_url'])

    def test_execute_full_runtime_still_blocked_before_http(self):
        from synthetic import sample_runtime
        from live import execute
        r=sample_runtime()
        with tempfile.TemporaryDirectory(prefix='acp-no-http-') as folder:
            output=Path(folder)/'never-created'
            with patch.object(urllib.request.OpenerDirector,'open',side_effect=AssertionError('network forbidden')):
                with self.assertRaises(ContractBlocked):
                    execute(base_url=r['base_url'],runtime=r,output=output,adapter=FrozenQ2Adapter(),plan=build_plan())
            self.assertFalse(output.exists())

    def test_runtime_template_not_executable(self):
        with self.assertRaises(InvalidEvidence):
            validate_runtime(read_json(HERE/'runtime-template.json'),'http://127.0.0.1:1')

    def test_no_existing_evidence_overwrite(self):
        with tempfile.TemporaryDirectory(prefix='acp-checker-') as folder:
            path=Path(folder)/'one.json'
            write_new(path,dict(status='failed'),preparation_only=False)
            with self.assertRaises(FileExistsError):
                write_new(path,dict(status='passed'),preparation_only=False)
            self.assertEqual(read_json(path)['status'],'failed')

    def test_credential_logs_rejected(self):
        for obj in (dict(authorization='secret'),dict(api_key='secret'),dict(cookie='private'),dict(url='https://user:pass@example.org'),dict(url='https://example.org/?token=secret')):
            with self.subTest(obj=list(obj)):
                with self.assertRaises(InvalidEvidence):
                    validate_no_credentials(obj)

    def test_app_is_this_worktree(self):
        import app
        self.assertEqual(Path(app.__file__).resolve(),ROOT/'backend/app/__init__.py')

if __name__=='__main__':
    unittest.main()
