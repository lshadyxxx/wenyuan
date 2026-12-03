"""Offline only: real A1 retained-report shape; explicitly synthetic Q2 wire tests."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

QA = Path(__file__).resolve().parents[4]/'scripts/acceptance/chat_upload35_qa'
sys.path.insert(0,str(QA))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import FrozenQ2Adapter, coverage_projection, project_locations
from checker import check_case
from common import ContractBlocked, ROOT, InvalidEvidence, canonical_bytes, digest, read_json
from observations import DirectoryObservations, KINDS, PROFILE, model_capture
from wire_samples import blob, sample_wire, sync_wire, update_receipt


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.raw,self.spec,self.runtime = sample_wire()
        self.adapter = FrozenQ2Adapter()

    def normalize(self):
        return self.adapter.normalize(raw=self.raw,spec=self.spec,runtime=self.runtime,live=False)

    def rejected(self, token=None):
        with self.assertRaises((InvalidEvidence,KeyError,TypeError)) as caught:
            self.normalize()
        if token:
            self.assertIn(token,str(caught.exception))

    def test_synthetic_wire_projection_and_excerpt_offset_rebase(self):
        result = self.normalize()
        self.assertEqual(result['provenance'],'synthetic_wire_fixture')
        self.assertTrue(check_case(result,self.spec)['checker_passed'])
        self.assertFalse(check_case(result,self.spec,live=True)['live_passed'])
        loc = result['source_references'][0]['source_locations'][0]
        self.assertEqual(loc['start'],0)
        self.assertEqual(loc['unit_start'],0)
        self.assertEqual(loc['unit_index'],1)
        self.assertGreater(self.raw['context']['included'][0]['span_start'],0)
        self.assertNotEqual(loc['unit_start'],self.raw['context']['included'][0]['span_start'])
        self.assertEqual(result['context']['retrieved'],self.raw['context']['retrieved'])
        self.assertNotIn('actual_text',result['context']['retrieved'][0])
        self.assertTrue(result['adapter_projection']['coverage_rule']['warnings_verified'])

    def test_synthetic_receipts_cannot_be_live(self):
        with self.assertRaises(InvalidEvidence):
            self.adapter.normalize(raw=self.raw,spec=self.spec,runtime=self.runtime,live=True)

    def test_wire_raw_hash_and_body_binding(self):
        self.raw['http_journal'][0]['response_sha256'] = '0'*64
        self.rejected('raw HTTP')
        self.raw,_,_ = sample_wire()
        self.raw['run']['content'] += ' changed outside raw body'
        self.rejected('retained HTTP body')

    def test_wrong_each_frozen_identity(self):
        for key in ('attachment_id','session_id','attempt_id','generation_id','source_hash'):
            with self.subTest(key=key):
                self.raw,_,_ = sample_wire()
                self.raw['run']['execution_context']['attachment_selections'][0][key] = 'foreign'
                sync_wire(self.raw)
                self.rejected('cross attachment')

    def test_question_body_scope_and_request_hash(self):
        self.raw['question']['knowledge_base_ids'] = ['foreign']
        self.rejected('scope/question')
        self.raw,_,_ = sample_wire()
        row = next(r for r in self.raw['http_journal'] if r['method']=='POST' and r['path'].endswith('/questions'))
        row['request_sha256'] = '0'*64
        self.rejected('request bytes/hash')

    def test_current_source_generation_cannot_fill_old_selection(self):
        self.raw['source']['generation_id'] = 'different'
        sync_wire(self.raw)
        self.rejected('cross attachment')

    def test_no_full_text_bundle_cannot_guess_from_units(self):
        self.raw['observations']['source_context_receipts'] = []
        self.rejected('__context.json')

    def test_full_text_hash_checked_against_body(self):
        update_receipt(self.raw,'source_context_receipts',lambda v:v['bundle'].update(content_hash='0'*64),index=0)
        self.rejected('full-text body/hash')

    def test_wrong_included_content_hash(self):
        for value in (self.raw['context'], self.raw['run']['turn_context']):
            value['included'][0]['content_hash'] = '0'*64
        self.raw['run']['source_references'][0]['content_hash'] = '0'*64
        sync_wire(self.raw)
        self.rejected('text hash mismatch')

    def test_wrong_full_offset_cannot_be_treated_as_unit_offset(self):
        self.raw['context']['included'][0]['span_start'] = 0
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        self.raw['run']['source_references'] = deepcopy(self.raw['context']['included'])
        sync_wire(self.raw)
        self.rejected('text hash mismatch')

    def test_excerpt_inside_unit_rebases_unicode_not_fulltext_offset(self):
        ref = self.raw['context']['included'][0]
        source = self.raw['source']
        bundle = json.loads(base64.b64decode(self.raw['observations']['source_context_receipts'][0]['body_base64']))['bundle']
        ref['span_start'] += 2
        ref['actual_text'] = ref['actual_text'][2:]
        ref['content_hash'] = digest(ref['actual_text'].encode())
        locations = project_locations(ref,source,bundle)
        self.assertEqual(locations[0]['start'],0)
        self.assertEqual(locations[0]['unit_start'],2)
        self.assertNotEqual(locations[0]['unit_start'],ref['span_start'])
        self.assertEqual(ref['actual_text'],source['units'][1]['text'][locations[0]['unit_start']:locations[0]['unit_end']])

    def test_retrieved_wrong_locations_and_skipped_wrong_identity_refused(self):
        self.raw['context']['retrieved'][0]['source_locations'][0]['start'] = 0
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        sync_wire(self.raw)
        self.rejected('locations differ')
        self.raw,_,_ = sample_wire()
        self.raw['context']['skipped'] = [dict(attachment_id='other',reason='context_budget')]
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        sync_wire(self.raw)
        self.rejected('skipped unselected')

    def test_wrong_fulltext_location_and_ambiguous_unit_rejected(self):
        ref = self.raw['context']['included'][0]
        source = self.raw['source']
        bundle = json.loads(base64.b64decode(self.raw['observations']['source_context_receipts'][0]['body_base64']))['bundle']
        ref['source_locations'][0]['start'] += 1
        with self.assertRaises(InvalidEvidence):
            project_locations(ref,source,bundle)
        ref['source_locations'] = [deepcopy(bundle['locations'][1])]
        source['units'].append(deepcopy(source['units'][1]))
        with self.assertRaises(ContractBlocked):
            project_locations(ref,source,bundle)

    def test_markup_is_blocked_instead_of_inventing_unit_characters(self):
        ref = self.raw['context']['included'][0]
        source = self.raw['source']
        bundle = json.loads(base64.b64decode(self.raw['observations']['source_context_receipts'][0]['body_base64']))['bundle']
        source['units'][1]['text'] = source['units'][1]['text'].replace('采购','**采购**')
        with self.assertRaises(ContractBlocked):
            project_locations(ref,source,bundle)

    def test_no_model_receipt_unknown_not_zero(self):
        self.raw['observations']['model_receipts'] = []
        self.rejected('unknown, not zero')

    def test_receipt_corruption_wrong_run_and_wrong_messages(self):
        self.raw['observations']['model_receipts'][0]['sha256'] = '0'*64
        self.rejected('receipt bytes/hash')
        self.raw,_,_ = sample_wire()
        update_receipt(self.raw,'model_receipts',lambda v:v.update(run_id='other'),index=0)
        self.rejected('run/session mismatch')
        self.raw,_,_ = sample_wire()
        update_receipt(self.raw,'model_receipts',lambda v:v.update(logical_messages_sha256='0'*64),index=0)
        self.rejected('canonical UTF8')

    def test_model_messages_valid_hash_but_different_from_frozen_refused(self):
        def changed(value):
            value['messages'][0]['content'] += ' extra boundary-only content'
            data = canonical_bytes(value['messages'])
            value['logical_messages_sha256'] = digest(data)
            value['logical_messages_bytes_base64'] = base64.b64encode(data).decode()
        update_receipt(self.raw,'model_receipts',changed,index=0)
        self.rejected('differ from actual model-boundary')

    def test_unknown_profile_version_and_blob_duplicate_key_refused(self):
        self.raw['observations']['profile'] = 'guessed-shape'
        self.rejected('wrong observations profile')
        self.raw,_,_ = sample_wire()
        payload = b'{"run_id":"first","run_id":"second"}'
        self.raw['observations']['model_receipts'][0] = dict(sha256=digest(payload),body_base64=base64.b64encode(payload).decode())
        self.rejected('duplicate receipt JSON key')

    def test_model_invocation_must_be_actual_before_call_with_same_model(self):
        for field,value in [('invoked',False),('captured_before_model_call',False),('model',{'name':'wrong'})]:
            with self.subTest(field=field):
                self.raw,_,_ = sample_wire()
                update_receipt(self.raw,'model_receipts',lambda v:v.update({field:value}),index=0)
                self.rejected()

    def test_actual_model_call_budget_rejects_extra_receipt(self):
        self.raw['observations']['model_receipts'] *= 2
        self.rejected('call budget')

    def test_unknown_retrieval_observation_rejected(self):
        self.raw['observations'].pop('retrieval_receipt')
        self.rejected('retrieval_receipt missing')
        for value in (None,False,1):
            self.raw,_,_ = sample_wire()
            update_receipt(self.raw,'retrieval_receipt',lambda v:v.update(kb_retrieval_calls=value))
            self.rejected()

    def test_database_ids_unknown_or_delta_rejected(self):
        for value in (None,['new-document']):
            self.raw,_,_ = sample_wire()
            update_receipt(self.raw,'database_receipt',lambda v:v['after'].update(document_ids=value))
            self.rejected()

    def test_missing_or_failed_review_never_proves_live_pass(self):
        self.raw['observations'].pop('semantic_review_receipt')
        self.rejected('semantic_review_receipt missing')
        self.raw,_,_ = sample_wire()
        update_receipt(self.raw,'semantic_review_receipt',lambda v:v.update(verdict='fail'))
        result = self.normalize()
        self.assertFalse(check_case(result,self.spec,live=True)['live_passed'])

    def test_coverage_from_segments_not_unit_count(self):
        source = self.raw['source']
        bundle = json.loads(base64.b64decode(self.raw['observations']['source_context_receipts'][0]['body_base64']))['bundle']
        source['units'].append(deepcopy(source['units'][0]))
        coverage,rule = coverage_projection(self.raw['attachment'],source,bundle,warnings=[])
        self.assertEqual(coverage['total_units'],2)
        self.assertNotEqual(coverage['total_units'],len(source['units']))
        self.raw['attachment']['coverage']['available_units'] = 1
        with self.assertRaises(InvalidEvidence):
            coverage_projection(self.raw['attachment'],source,bundle,warnings=[])

    def test_missing_manifest_derived_bytes_blocked_before_claim(self):
        self.raw['source']['manifest'] = {'derived':[{'filename':'derived.pdf','sha256':'0'*64}]}
        update_receipt(self.raw,'source_context_receipts',lambda v:v['bundle'].update(manifest=deepcopy(self.raw['source']['manifest'])),index=0)
        sync_wire(self.raw)
        self.rejected('derived artifact actual bytes absent')

    def test_original_etag_and_bytes_bound_to_http(self):
        self.raw['original']['etag'] = '"wrong"'
        self.rejected('ETag')
        self.raw,_,_ = sample_wire()
        self.raw['original']['body_base64'] = base64.b64encode(b'wrong').decode()
        self.rejected('bytes/status/hash')

    def test_missing_retrieved_or_wrong_cited_semantics(self):
        self.raw['context']['retrieved'] = []
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        sync_wire(self.raw)
        self.rejected('never retrieved')
        self.raw,_,_ = sample_wire()
        self.raw['run']['content'] += '[999]'
        sync_wire(self.raw)
        self.rejected('citation numbers')

    def test_a1_resources_are_stored_images_not_manifest_artifacts_and_no_etag(self):
        source = self.raw['source']
        ident = {k:source[k] for k in ('attachment_id','session_id','attempt_id','generation_id','source_hash')}
        from urllib.parse import urlencode
        url = f'/api/v1/sessions/{ident["session_id"]}/attachments/{ident["attachment_id"]}/resources/images/p.png?'+urlencode(dict(version=ident['source_hash'],attempt_id=ident['attempt_id'],generation_id=ident['generation_id']))
        item = dict(name='images/p.png',state='stored',url=url,sha256=digest(b'image'),media_type='image/png')
        source['resources'] = [item,deepcopy(item),dict(name=None,state='external_not_imported',url=None)]
        found = self.adapter.resource_descriptors(source)
        self.assertEqual(len(found),1)
        self.assertIn('no ETag',found[0]['etag_contract'])
        source['resources'][0]['url'] = url.replace(ident['generation_id'],'other')
        with self.assertRaises(InvalidEvidence):
            self.adapter.resource_descriptors(source)

    def test_manifest_derived_receipt_requires_real_bytes_and_hash(self):
        from app.processing.normalization.source_manifest import build_source_manifest
        source = self.raw['source']
        original = base64.b64decode(self.raw['original']['body_base64'])
        derived = b'synthetic derived artifact bytes'
        locators = [unit['locator'] for unit in source['units']]
        manifest = build_source_manifest(original_filename=source['filename'],original_media_type='text/plain',original_data=original,
            adapter_name='synthetic-derived',adapter_version='1',derived={'derived.txt':('text/plain',derived)},
            entries=[dict(locator=loc,target=dict(kind='derived_position',artifact='derived.txt',position=loc,label='派生结构，仅测试')) for loc in locators]).model_dump(mode='json',exclude_none=True)
        source['manifest'] = manifest
        update_receipt(self.raw,'source_context_receipts',lambda v:v['bundle'].update(manifest=deepcopy(manifest)),index=0)
        model = json.loads(base64.b64decode(self.raw['observations']['source_context_receipts'][0]['body_base64']))
        artifact = {k:v for k,v in model.items() if k not in ('bundle','warnings')}
        artifact.update(kind='artifact',name='derived.txt',sha256=digest(derived),body_base64=base64.b64encode(derived).decode())
        self.raw['observations']['artifact_receipts'] = [blob(artifact)]
        sync_wire(self.raw)
        result = self.normalize()
        self.assertEqual(result['resources'][0]['evidence_kind'],'coordinator_readonly_artifact')
        self.assertEqual(base64.b64decode(result['resources'][0]['body_base64']),derived)
        self.assertTrue(check_case(result,self.spec)['checker_passed'])
        artifact['body_base64'] = base64.b64encode(b'corrupt').decode()
        self.raw['observations']['artifact_receipts'] = [blob(artifact)]
        self.rejected('receipt bytes/hash')

    def test_wrong_uploaded_original_hash_even_if_other_wire_consistent(self):
        record = next(r for r in self.raw['http_journal'] if r.get('request_content_type','').startswith('multipart/'))
        body = base64.b64decode(record['request_body_base64'])
        body = body.replace(self.raw['attachment']['filename'].encode(),b'wrong-filename.txt')
        record.update(request_body_base64=base64.b64encode(body).decode(),request_sha256=digest(body))
        self.rejected('uploaded original')

    def test_sse_body_and_terminal_sequence_bound_to_run(self):
        self.raw['events']['sha256'] = '0'*64
        self.rejected('SSE body hash')
        self.raw,_,_ = sample_wire()
        self.raw['run']['last_seq'] += 1
        sync_wire(self.raw)
        self.rejected('terminal event differs')

    def test_ref_candidate_coverage_and_precise_location_cannot_overclaim(self):
        self.raw['context']['retrieved'][0]['coverage']['included_characters'] = 9999
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        sync_wire(self.raw)
        self.rejected('candidate excerpt coverage')
        self.raw,_,_ = sample_wire()
        self.raw['context']['included'][0]['precise_location'] = True
        self.raw['run']['turn_context'] = deepcopy(self.raw['context'])
        self.raw['run']['source_references'] = deepcopy(self.raw['context']['included'])
        sync_wire(self.raw)
        self.rejected('status/precision mismatch')

    def test_real_a1_report_shape_preserved_without_claiming_q2_http(self):
        path = ROOT/'docs/implementation/chat-upload-35/evidence/A1/coordinator-live-r2.json'
        if not path.is_file():
            self.skipTest('Historical HTTP response not migrated; synthetic wire regressions remain active.')
        self.assertEqual(digest(path.read_bytes()),'14ed086be16259f1274ebdce224e0f08b9f3f5cc72420b417abb98fa4b878a96')
        value = read_json(path)
        self.assertIn('no answer-model calls',value['scope'])
        from app.modules.attachments.contracts import AttachmentResponse, AttachmentSource
        snapshot = AttachmentResponse.model_validate(value['attachment']).model_dump(mode='json')
        source = AttachmentSource.model_validate(value['source']).model_dump(mode='json')
        self.assertEqual(snapshot['id'],source['attachment_id'])
        self.assertEqual(self.adapter.resource_descriptors(source),[])
        self.assertNotIn('coverage',value['source'])
        self.assertNotIn('text',value['source'])
        self.assertEqual(source['units'][0]['text'],'A1附件验收：青杉项目交付日为2026年11月18日，预算为62000元。')
        self.assertTrue(snapshot['coverage']['complete'])
        self.assertEqual(value['before'],value['after'])


class ObservationDirectoryTests(unittest.TestCase):
    def test_capabilities_missing_synthetic_wrong_namespace_refuse_preflight(self):
        _,_,runtime = sample_wire()
        with tempfile.TemporaryDirectory() as folder:
            observer = DirectoryObservations(folder)
            with self.assertRaises(ContractBlocked):
                observer.preflight(runtime)
            capability = dict(schema_version=1,profile=PROFILE,provenance='synthetic_observation',
                coordinator_message_id=runtime['coordinator_message_id'],integration_commit=runtime['integration_commit'],
                namespaces=runtime['namespaces'],hooks=list(KINDS))
            path = Path(folder)/'capabilities.json'
            path.write_text(json.dumps(capability))
            with self.assertRaises(InvalidEvidence):
                observer.preflight(runtime)
            capability['provenance'] = 'live_observation'
            path.write_text(json.dumps(capability))
            self.assertEqual(observer.preflight(runtime),capability)
            capability['namespaces'] = {}
            path.write_text(json.dumps(capability))
            with self.assertRaises(InvalidEvidence):
                observer.preflight(runtime)

    def test_machine_readable_schema_documents_exact_receipt_fields(self):
        schema = read_json(QA/'observations.schema.json')
        definitions = schema['$defs']
        self.assertEqual(definitions['capabilities']['properties']['profile']['const'],PROFILE)
        self.assertEqual(set(definitions['capabilities']['properties']['hooks']['items']['enum']),set(KINDS))
        self.assertNotIn('semantic_review_receipt',definitions['run_observations']['required'])
        self.assertIn('logical_messages_bytes_base64',definitions['model_invocation']['required'])
        self.assertIn('bundle',definitions['source_context']['required'])
        self.assertIn('body_base64',definitions['artifact']['required'])

    def test_run_id_path_and_missing_observation_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            observer = DirectoryObservations(folder)
            with self.assertRaises(ValueError):
                observer.load('../escape')
            with self.assertRaises(ContractBlocked):
                observer.load('50000000-0000-0000-0000-000000000001')


if __name__ == '__main__':
    unittest.main()
